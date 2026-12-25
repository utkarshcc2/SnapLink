# SnapLink — URL Shortener & Click Analytics

[![Live Demo](https://img.shields.io/badge/Live%20Demo-Render-2563EB?style=flat-square)](https://snaplink-2qde.onrender.com/)
[![GitHub CI](https://img.shields.io/badge/CI-GitHub%20Actions-047857?style=flat-square)](https://github.com/utkarshcc2/SnapLink/actions)
[![License: MIT](https://img.shields.io/badge/License-MIT-D97706?style=flat-square)](LICENSE)

**Live Demo:** https://snaplink-2qde.onrender.com/ *(Render Free Tier — ~30–50s wake after idle)*

A clean, fast URL shortener built with **FastAPI**, **SQLite**, **Chart.js**, and **Docker**. Supports custom aliases, link expiration, sliding-window rate limiting, QR code generation, CSV click exports, and real-time click analytics.

## Screenshots

### Dashboard — Shorten Links, Expiry & Click Counts
![SnapLink Dashboard](docs/screenshots/dashboard.png)

### Click Analytics — Daily Chart, Devices & Top Referrers
![SnapLink Click Analytics](docs/screenshots/analytics.png)

## Features

- **Base62 Short Codes:** Generates collision-safe 6-character codes (`secrets.choice`) with `sqlite3.IntegrityError` retry handling.
- **Custom Aliases & Expiry:** Optional aliases (`3–32` chars, reserved route protection) and expiry presets (`1h`, `24h`, `7d`, `30d`, `never`).
- **302 Redirect & Analytics:** Uses HTTP `302` so every visit is tracked in SQLite (`clicked_at`, `referrer`, `device_type`) with `410 Gone` for expired links.
- **Interactive Analytics Modal:** Daily clicks bar chart, device doughnut chart (Chart.js), top referrers breakdown, and safe CSV export.
- **QR Code Generator:** Server-side PNG QR generation via `/api/links/{code}/qr`.
- **Safety & Quality:** URL scheme validation, in-memory sliding-window rate limiter (`429`), foreign key cascade deletes, DB indexes, `pytest`, `mypy --strict`, and `ruff`.

## Architecture

```mermaid
flowchart LR
    A["Browser UI<br/>HTML / CSS / JS + Chart.js"] -->|"REST JSON / short code"| B["FastAPI Backend<br/>Validation · Rate Limit · QR"]
    B -->|"SQLite + Indexes"| C[("snaplink.db<br/>links and clicks tables")]
    B -->|"HTTP 302 Redirect"| D["Destination URL"]
```

## API Endpoints

| Method | Endpoint | Purpose | Status |
|---|---|---|---|
| `GET` | `/` | Serve web dashboard | `200` |
| `GET` | `/health` | Health check | `200` |
| `POST` | `/api/links` | Create a short link (optional alias & expiry) | `201` / `409` / `422` / `429` |
| `GET` | `/api/overview` | Aggregate KPI metrics | `200` |
| `GET` | `/api/links` | List & search all links with click counts | `200` |
| `GET` | `/api/links/{code}/stats` | Daily clicks, devices, and referrers | `200` / `404` |
| `GET` | `/api/links/{code}/export` | Download click logs as CSV | `200` / `404` |
| `GET` | `/api/links/{code}/qr` | Generate PNG QR code | `200` / `404` |
| `DELETE` | `/api/links/{code}` | Delete link and cascade clicks | `200` / `404` |
| `GET` | `/{code}` | Log click and redirect | `302` / `404` / `410` |

## Run Locally

```bash
pip install -r requirements.txt
uvicorn app.main:app --reload
```

Open `http://127.0.0.1:8000` (interactive API docs at `http://127.0.0.1:8000/docs`).

## Checks

```bash
ruff check .
mypy app tests
pytest -v
```

## License

MIT
