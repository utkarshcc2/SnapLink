from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.database import get_connection, init_db
from app.main import app, rate_limiter


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    db_file = tmp_path / "test_snaplink.db"
    monkeypatch.setenv("SNAPLINK_DB_PATH", str(db_file))
    rate_limiter.reset()
    init_db()
    with TestClient(app) as test_client:
        yield test_client


def test_home_and_health(client: TestClient) -> None:
    home = client.get("/")
    assert home.status_code == 200
    assert "SnapLink" in home.text

    health = client.get("/health")
    assert health.status_code == 200
    assert health.json() == {"status": "ok"}


def test_create_and_redirect_tracks_clicks(client: TestClient) -> None:
    create = client.post("/api/links", json={"target_url": "https://github.com/utkarshcc2"})
    assert create.status_code == 201
    data = create.json()
    code = data["code"]
    assert len(code) == 6
    assert data["click_count"] == 0
    assert data["is_expired"] is False

    # First click (mobile + referrer)
    r1 = client.get(
        f"/{code}",
        headers={
            "referer": "https://www.linkedin.com/in/utkarsh",
            "user-agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) Mobile",
        },
        follow_redirects=False,
    )
    assert r1.status_code == 302
    assert r1.headers["location"] == "https://github.com/utkarshcc2"

    # Second click (desktop direct)
    r2 = client.get(
        f"/{code}",
        headers={"user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
        follow_redirects=False,
    )
    assert r2.status_code == 302

    stats = client.get(f"/api/links/{code}/stats")
    assert stats.status_code == 200
    body = stats.json()
    assert body["total_clicks"] == 2
    assert body["active_days"] == 1
    devices = {item["label"]: item["count"] for item in body["devices"]}
    assert devices == {"Mobile": 1, "Desktop": 1}
    refs = {item["label"]: item["count"] for item in body["referrers"]}
    assert refs == {"www.linkedin.com": 1, "Direct": 1}


def test_custom_alias_duplicate_and_reserved(client: TestClient) -> None:
    ok = client.post(
        "/api/links",
        json={"target_url": "https://example.com", "custom_alias": "my-cv", "expires_in": "7d"},
    )
    assert ok.status_code == 201
    assert ok.json()["code"] == "my-cv"
    assert ok.json()["expires_at"] is not None

    dup = client.post(
        "/api/links",
        json={"target_url": "https://example.org", "custom_alias": "my-cv"},
    )
    assert dup.status_code == 409

    reserved = client.post(
        "/api/links",
        json={"target_url": "https://example.org", "custom_alias": "docs"},
    )
    assert reserved.status_code == 422

    bad_chars = client.post(
        "/api/links",
        json={"target_url": "https://example.org", "custom_alias": "a b!"},
    )
    assert bad_chars.status_code == 422


@pytest.mark.parametrize(
    "bad_url",
    ["", "ftp://example.com", "javascript:alert(1)", "not-a-url", "https://"],
)
def test_invalid_urls_rejected(client: TestClient, bad_url: str) -> None:
    res = client.post("/api/links", json={"target_url": bad_url})
    assert res.status_code == 422


def test_expired_link_returns_410(client: TestClient) -> None:
    create = client.post(
        "/api/links",
        json={"target_url": "https://example.com", "custom_alias": "old-link", "expires_in": "1h"},
    )
    assert create.status_code == 201

    past = (datetime.now(UTC) - timedelta(minutes=5)).isoformat()
    with get_connection() as conn:
        conn.execute("UPDATE links SET expires_at = ? WHERE code = ?", (past, "old-link"))
        conn.commit()

    redir = client.get("/old-link", follow_redirects=False)
    assert redir.status_code == 410

    overview = client.get("/api/overview").json()
    assert overview["total_links"] == 1
    assert overview["active_links"] == 0


def test_list_search_overview_and_delete_cascade(client: TestClient) -> None:
    client.post(
        "/api/links",
        json={"target_url": "https://github.com/utkarshcc2", "custom_alias": "gh-main"},
    )
    client.post(
        "/api/links",
        json={"target_url": "https://example.com/docs", "custom_alias": "ex-docs"},
    )
    client.get("/gh-main", follow_redirects=False)

    filtered = client.get("/api/links?search=github")
    assert filtered.status_code == 200
    assert [row["code"] for row in filtered.json()] == ["gh-main"]

    overview = client.get("/api/overview").json()
    assert overview["total_links"] == 2
    assert overview["total_clicks"] == 1
    assert overview["top_link_code"] == "gh-main"
    assert overview["top_link_clicks"] == 1

    deleted = client.delete("/api/links/gh-main")
    assert deleted.status_code == 200
    assert client.get("/gh-main", follow_redirects=False).status_code == 404
    assert client.delete("/api/links/gh-main").status_code == 404

    with get_connection() as conn:
        leftover = conn.execute("SELECT COUNT(*) FROM clicks").fetchone()[0]
    assert leftover == 0


def test_qr_and_csv_export_with_sanitization(client: TestClient) -> None:
    client.post(
        "/api/links",
        json={"target_url": "https://example.com", "custom_alias": "qr-test"},
    )
    client.get(
        "/qr-test",
        headers={"referer": "https://news.ycombinator.com/item?id=1"},
        follow_redirects=False,
    )

    qr = client.get("/api/links/qr-test/qr")
    assert qr.status_code == 200
    assert qr.headers["content-type"] == "image/png"
    assert qr.content.startswith(b"\x89PNG")

    csv_resp = client.get("/api/links/qr-test/export")
    assert csv_resp.status_code == 200
    assert "text/csv" in csv_resp.headers["content-type"]
    lines = csv_resp.text.strip().splitlines()
    assert lines[0] == "clicked_at,referrer,device_type"
    assert "news.ycombinator.com" in lines[1]

    assert client.get("/api/links/missing/qr").status_code == 404
    assert client.get("/api/links/missing/export").status_code == 404
    assert client.get("/api/links/missing/stats").status_code == 404


def test_rate_limiter_returns_429(client: TestClient) -> None:
    rate_limiter.max_requests = 3
    try:
        for i in range(3):
            res = client.post("/api/links", json={"target_url": f"https://example.com/{i}"})
            assert res.status_code == 201
        blocked = client.post("/api/links", json={"target_url": "https://example.com/overflow"})
        assert blocked.status_code == 429
    finally:
        rate_limiter.max_requests = 30
