import csv
import io
import re
import secrets
import sqlite3
import string
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

import qrcode
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, field_validator

from app.database import get_connection, init_db
from app.rate_limit import RateLimiter

BASE62_CHARS = string.ascii_letters + string.digits
ALIAS_PATTERN = re.compile(r"^[a-zA-Z0-9_-]{3,32}$")
RESERVED_CODES = {"api", "docs", "redoc", "openapi.json", "static", "health", "favicon.ico"}
EXPIRY_DELTAS: dict[str, timedelta | None] = {
    "never": None,
    "1h": timedelta(hours=1),
    "24h": timedelta(hours=24),
    "7d": timedelta(days=7),
    "30d": timedelta(days=30),
}
STATIC_DIR = Path(__file__).resolve().parent.parent / "static"

rate_limiter = RateLimiter(max_requests=30, window_seconds=60)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    init_db()
    yield


app = FastAPI(
    title="SnapLink API",
    description="Clean URL Shortener & Click Analytics backend built with FastAPI and SQLite.",
    version="1.0.0",
    lifespan=lifespan,
)

app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


class CreateLinkRequest(BaseModel):
    target_url: str
    custom_alias: str | None = None
    expires_in: Literal["never", "1h", "24h", "7d", "30d"] = "never"

    @field_validator("target_url")
    @classmethod
    def validate_http_url(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Please enter a URL.")
        if len(cleaned) > 2048:
            raise ValueError("URL is too long (max 2048 characters).")
        parsed = urlparse(cleaned)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("URL must start with http:// or https:// and include a valid domain.")
        return cleaned

    @field_validator("custom_alias")
    @classmethod
    def validate_alias(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            return None
        if not ALIAS_PATTERN.match(cleaned):
            raise ValueError("Alias must be 3–32 characters (letters, numbers, '-' or '_').")
        if cleaned.lower() in RESERVED_CODES:
            raise ValueError(f"'{cleaned}' is a reserved name. Pick another alias.")
        return cleaned


class LinkSummary(BaseModel):
    id: int
    code: str
    short_url: str
    target_url: str
    created_at: str
    expires_at: str | None
    is_expired: bool
    click_count: int


class OverviewStats(BaseModel):
    total_links: int
    active_links: int
    total_clicks: int
    top_link_code: str | None
    top_link_clicks: int


class LabelCount(BaseModel):
    label: str
    count: int


class LinkStatsResponse(BaseModel):
    code: str
    short_url: str
    target_url: str
    created_at: str
    expires_at: str | None
    is_expired: bool
    total_clicks: int
    active_days: int
    top_referrer: str | None
    daily_clicks: list[LabelCount]
    devices: list[LabelCount]
    referrers: list[LabelCount]


def generate_code(length: int = 6) -> str:
    return "".join(secrets.choice(BASE62_CHARS) for _ in range(length))


def parse_utc(iso_str: str) -> datetime:
    dt = datetime.fromisoformat(iso_str)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt


def is_link_expired(expires_at: str | None) -> bool:
    if expires_at is None:
        return False
    return datetime.now(UTC) >= parse_utc(expires_at)


def parse_referrer(raw_referrer: str | None) -> str:
    if not raw_referrer:
        return "Direct"
    parsed = urlparse(raw_referrer)
    host = parsed.netloc.strip().lower()
    return host if host else "Direct"


def parse_device_type(user_agent: str | None) -> str:
    if not user_agent:
        return "Desktop"
    ua = user_agent.lower()
    if "ipad" in ua or "tablet" in ua:
        return "Tablet"
    if "mobi" in ua or "android" in ua or "iphone" in ua:
        return "Mobile"
    return "Desktop"


def sanitize_csv_cell(value: str) -> str:
    if value and value[0] in {"=", "+", "-", "@", "\t", "\r"}:
        return f"'{value}"
    return value


def build_short_url(request: Request, code: str) -> str:
    base = str(request.base_url).rstrip("/")
    return f"{base}/{code}"


def get_client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


@app.get("/")
def home() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/health")
def health_check() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/api/links", response_model=LinkSummary, status_code=201)
def create_link(payload: CreateLinkRequest, request: Request) -> LinkSummary:
    if not rate_limiter.allow(get_client_ip(request)):
        raise HTTPException(
            status_code=429,
            detail="Rate limit reached (30 links per minute). Please wait a moment.",
        )

    now = datetime.now(UTC)
    created_at = now.isoformat()
    delta = EXPIRY_DELTAS[payload.expires_in]
    expires_at = (now + delta).isoformat() if delta is not None else None

    with get_connection() as conn:
        if payload.custom_alias is not None:
            try:
                cursor = conn.execute(
                    """
                    INSERT INTO links (code, target_url, created_at, expires_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (payload.custom_alias, payload.target_url, created_at, expires_at),
                )
                conn.commit()
            except sqlite3.IntegrityError as exc:
                raise HTTPException(
                    status_code=409,
                    detail=f"Alias '{payload.custom_alias}' is already taken. Try another one.",
                ) from exc
            link_id = cursor.lastrowid
            assert link_id is not None
            code = payload.custom_alias
        else:
            code = ""
            link_id = None
            for _ in range(8):
                candidate = generate_code()
                try:
                    cursor = conn.execute(
                        """
                        INSERT INTO links (code, target_url, created_at, expires_at)
                        VALUES (?, ?, ?, ?)
                        """,
                        (candidate, payload.target_url, created_at, expires_at),
                    )
                    conn.commit()
                    code = candidate
                    link_id = cursor.lastrowid
                    break
                except sqlite3.IntegrityError:
                    continue
            if link_id is None:
                raise HTTPException(
                    status_code=500, detail="Could not generate a unique short code."
                )

    return LinkSummary(
        id=link_id,
        code=code,
        short_url=build_short_url(request, code),
        target_url=payload.target_url,
        created_at=created_at,
        expires_at=expires_at,
        is_expired=False,
        click_count=0,
    )


@app.get("/api/overview", response_model=OverviewStats)
def get_overview() -> OverviewStats:
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT l.code, l.expires_at, COUNT(c.id) AS click_count
            FROM links l
            LEFT JOIN clicks c ON c.link_id = l.id
            GROUP BY l.id
            ORDER BY click_count DESC, l.id DESC
            """
        ).fetchall()

    total_links = len(rows)
    active_links = sum(1 for row in rows if not is_link_expired(row["expires_at"]))
    total_clicks = sum(int(row["click_count"]) for row in rows)
    top_code: str | None = None
    top_clicks = 0
    if rows and int(rows[0]["click_count"]) > 0:
        top_code = str(rows[0]["code"])
        top_clicks = int(rows[0]["click_count"])

    return OverviewStats(
        total_links=total_links,
        active_links=active_links,
        total_clicks=total_clicks,
        top_link_code=top_code,
        top_link_clicks=top_clicks,
    )


@app.get("/api/links", response_model=list[LinkSummary])
def list_links(request: Request, search: str = "") -> list[LinkSummary]:
    term = search.strip().lower()
    with get_connection() as conn:
        if term:
            like = f"%{term}%"
            rows = conn.execute(
                """
                SELECT l.id, l.code, l.target_url, l.created_at, l.expires_at,
                       COUNT(c.id) AS click_count
                FROM links l
                LEFT JOIN clicks c ON c.link_id = l.id
                WHERE LOWER(l.code) LIKE ? OR LOWER(l.target_url) LIKE ?
                GROUP BY l.id
                ORDER BY l.id DESC
                """,
                (like, like),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT l.id, l.code, l.target_url, l.created_at, l.expires_at,
                       COUNT(c.id) AS click_count
                FROM links l
                LEFT JOIN clicks c ON c.link_id = l.id
                GROUP BY l.id
                ORDER BY l.id DESC
                """
            ).fetchall()

    return [
        LinkSummary(
            id=int(row["id"]),
            code=str(row["code"]),
            short_url=build_short_url(request, str(row["code"])),
            target_url=str(row["target_url"]),
            created_at=str(row["created_at"]),
            expires_at=str(row["expires_at"]) if row["expires_at"] is not None else None,
            is_expired=is_link_expired(row["expires_at"]),
            click_count=int(row["click_count"]),
        )
        for row in rows
    ]


@app.get("/api/links/{code}/stats", response_model=LinkStatsResponse)
def get_link_stats(code: str, request: Request) -> LinkStatsResponse:
    with get_connection() as conn:
        link = conn.execute(
            "SELECT id, code, target_url, created_at, expires_at FROM links WHERE code = ?",
            (code,),
        ).fetchone()
        if link is None:
            raise HTTPException(status_code=404, detail="Short link not found.")

        link_id = int(link["id"])
        total_row = conn.execute(
            "SELECT COUNT(*) AS total FROM clicks WHERE link_id = ?", (link_id,)
        ).fetchone()
        daily_rows = conn.execute(
            """
            SELECT SUBSTR(clicked_at, 1, 10) AS day, COUNT(*) AS cnt
            FROM clicks
            WHERE link_id = ?
            GROUP BY day
            ORDER BY day ASC
            """,
            (link_id,),
        ).fetchall()
        device_rows = conn.execute(
            """
            SELECT device_type, COUNT(*) AS cnt
            FROM clicks
            WHERE link_id = ?
            GROUP BY device_type
            ORDER BY cnt DESC
            """,
            (link_id,),
        ).fetchall()
        referrer_rows = conn.execute(
            """
            SELECT referrer, COUNT(*) AS cnt
            FROM clicks
            WHERE link_id = ?
            GROUP BY referrer
            ORDER BY cnt DESC
            LIMIT 6
            """,
            (link_id,),
        ).fetchall()

    daily_clicks = [LabelCount(label=str(r["day"]), count=int(r["cnt"])) for r in daily_rows]
    devices = [LabelCount(label=str(r["device_type"]), count=int(r["cnt"])) for r in device_rows]
    referrers = [LabelCount(label=str(r["referrer"]), count=int(r["cnt"])) for r in referrer_rows]

    return LinkStatsResponse(
        code=str(link["code"]),
        short_url=build_short_url(request, str(link["code"])),
        target_url=str(link["target_url"]),
        created_at=str(link["created_at"]),
        expires_at=str(link["expires_at"]) if link["expires_at"] is not None else None,
        is_expired=is_link_expired(link["expires_at"]),
        total_clicks=int(total_row["total"]),
        active_days=len(daily_clicks),
        top_referrer=referrers[0].label if referrers else None,
        daily_clicks=daily_clicks,
        devices=devices,
        referrers=referrers,
    )


@app.get("/api/links/{code}/export")
def export_clicks_csv(code: str) -> StreamingResponse:
    with get_connection() as conn:
        link = conn.execute("SELECT id FROM links WHERE code = ?", (code,)).fetchone()
        if link is None:
            raise HTTPException(status_code=404, detail="Short link not found.")
        rows = conn.execute(
            """
            SELECT clicked_at, referrer, device_type
            FROM clicks
            WHERE link_id = ?
            ORDER BY id DESC
            """,
            (int(link["id"]),),
        ).fetchall()

    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["clicked_at", "referrer", "device_type"])
    for row in rows:
        writer.writerow(
            [
                sanitize_csv_cell(str(row["clicked_at"])),
                sanitize_csv_cell(str(row["referrer"])),
                sanitize_csv_cell(str(row["device_type"])),
            ]
        )

    buffer.seek(0)
    safe_code = re.sub(r"[^a-zA-Z0-9_-]", "", code)
    headers = {"Content-Disposition": f'attachment; filename="snaplink-{safe_code}-clicks.csv"'}
    return StreamingResponse(iter([buffer.getvalue()]), media_type="text/csv", headers=headers)


@app.get("/api/links/{code}/qr")
def get_qr_code(code: str, request: Request) -> Response:
    with get_connection() as conn:
        link = conn.execute("SELECT id FROM links WHERE code = ?", (code,)).fetchone()
    if link is None:
        raise HTTPException(status_code=404, detail="Short link not found.")

    short_url = build_short_url(request, code)
    qr = qrcode.QRCode(version=1, box_size=8, border=2)
    qr.add_data(short_url)
    qr.make(fit=True)
    img = qr.make_image(fill_color="#18181B", back_color="#FFFFFF")

    output = io.BytesIO()
    img.save(output, format="PNG")
    return Response(content=output.getvalue(), media_type="image/png")


@app.delete("/api/links/{code}")
def delete_link(code: str) -> dict[str, str]:
    with get_connection() as conn:
        cursor = conn.execute("DELETE FROM links WHERE code = ?", (code,))
        conn.commit()
    if cursor.rowcount == 0:
        raise HTTPException(status_code=404, detail="Short link not found.")
    return {"deleted": code}


@app.get("/{code}")
def redirect_to_target(code: str, request: Request) -> RedirectResponse:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT id, target_url, expires_at FROM links WHERE code = ?", (code,)
        ).fetchone()

        if row is None:
            raise HTTPException(status_code=404, detail="Short link not found.")

        if is_link_expired(row["expires_at"]):
            raise HTTPException(status_code=410, detail="This short link has expired.")

        conn.execute(
            """
            INSERT INTO clicks (link_id, clicked_at, referrer, device_type)
            VALUES (?, ?, ?, ?)
            """,
            (
                int(row["id"]),
                datetime.now(UTC).isoformat(),
                parse_referrer(request.headers.get("referer")),
                parse_device_type(request.headers.get("user-agent")),
            ),
        )
        conn.commit()

    return RedirectResponse(url=str(row["target_url"]), status_code=302)
