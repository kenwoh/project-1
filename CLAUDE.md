# CLAUDE.md

This file provides guidance to Claude Code when working in this repository.

## Project Overview

IBKR Wheel Screener — a local web dashboard that screens US equities for the options wheel strategy (cash-secured puts → covered calls). Connects to Interactive Brokers via IB Gateway, scores candidates with a weighted composite, and overlays account data for capacity awareness.

## Tech Stack

- **Backend:** Python 3.11+, Flask 3.x, ib_async 2.x (community fork of ib_insync)
- **Frontend:** Single-page HTML with vanilla JS, Jinja2 templates, SSE for progress
- **Data:** yfinance 1.x for fundamentals/earnings fallback, pandas 2.x
- **Scheduling:** schedule library (daemon thread)
- **Testing:** pytest with pytest-cov, unittest.mock for IBKR client boundary

## Project Structure

```
.env.example     — Documented configuration defaults
src/config.py    — .env loader, Config dataclass, validation
src/ibkr_client.py — IB Gateway connection, scanner, market data, account data
src/screener.py  — Two-phase screening pipeline, 6-component scoring engine
src/capacity.py  — Account reading, position tracking, capacity calculation
src/server.py    — Flask app factory, routes, SSE, scheduler, concurrency
src/templates/dashboard.html — Single-page dashboard (CSS + vanilla JS inline)
tests/conftest.py — Shared fixtures, mock IB client, sample data
tests/test_*.py  — Unit tests (mocked) + integration tests (requires paper account)
```

## Conventions

- **Python:** Type hints on all function signatures. Google-style docstrings. `black` formatting, 100 char line limit.
- **Imports:** stdlib first, then third-party, then local. `import pandas as pd`, `import ib_async as ib`.
- **Dataclasses** for data structures (Candidate, DashboardState, ScreenResult, Config).
- **Error handling:** Data methods return `None`/empty on failure rather than raising. Server layer handles UX.
- **Thread safety:** `threading.Lock` around DashboardState. Atomic reference swap for updates. Write-to-temp-then-rename for JSON cache.
- **Naming:** `snake_case` for Python, `camelCase` for JavaScript.
- **Testing:** Arrange-Act-Assert. Mock at IBKRClient boundary. Integration tests marked `@pytest.mark.integration`.

## Key Constraints

- IB Gateway must be running locally (default port 4002 for Gateway, 7497 for TWS)
- Scanner caps at 50 results per scan variant — run 3 variants and deduplicate
- `reqMktData` with `snapshot=True` and generic tick `'101'` for options data (reqTickers doesn't return OI/volume)
- yfinance has rate limits — 24-hour disk cache, 200-500ms delays between requests
- No trade execution — dashboard presents data; user trades manually in TWS
- Flask must run with `debug=False` to prevent scheduler duplication

## Configuration

All tunable parameters live in `.env`. Copy `.env.example` to `.env` and edit. Key settings:
- `IBKR_HOST`, `IBKR_PORT`, `IBKR_CLIENT_ID` — Gateway connection
- `MORNING_REFRESH_TIME` — e.g., `"08:55"` (24h format, local time)
- `PER_POSITION_RISK_PCT` — default 5% of NLV
- `TOTAL_DEPLOYMENT_PCT` — default 50% of NLV
- `SCORE_WEIGHTS` — comma-separated six values summing to 1.0
- `FUNDAMENTAL_SOURCE` — `"yfinance"` (default) or future providers

## Origin Documents

- Requirements: `docs/brainstorms/2026-06-21-ibkr-wheel-screener-requirements.md`
- Plan: `docs/plans/2026-06-21-001-feat-ibkr-wheel-screener-plan.md`
