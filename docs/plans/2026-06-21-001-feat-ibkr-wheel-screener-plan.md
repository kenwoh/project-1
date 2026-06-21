---
title: feat: Add IBKR wheel strategy stock screening dashboard
type: feat
date: 2026-06-21
deepened: 2026-06-21
origin: docs/brainstorms/2026-06-21-ibkr-wheel-screener-requirements.md
---

## Summary

Build a local web dashboard that screens US equities for the options wheel strategy, scores candidates with a weighted composite, and overlays IBKR account data for capacity awareness. The backend reads market data via `ib_async` through IB Gateway and uses a hybrid scanner + local compute pipeline to filter ~6,000 US equities to ~20-25 scored candidates within ~60 seconds. The frontend is a single HTML page with embedded data and client-side sorting, served by Flask with SSE progress on refresh.

## Problem Frame

The wheel strategy requires picking stocks across six quantitative dimensions: liquidity, volatility, technical health, fundamentals, return potential, and event timing. Manual screening is impractical at equity-universe scale. The user has a funded IBKR account and wants a morning dashboard — open it, see scored candidates ranked with supporting data, check which ones fit current buying power, then trade manually in TWS. Existing paid screeners lack wheel-specific composite scoring and IBKR account integration. This system fills that gap as a local v1 with a planned upgrade path to desktop app then SaaS.

## Requirements

Requirements carried from the origin brainstorm doc. R-IDs are stable and match the origin.

### Screening

- R1. The system screens US equities against seven quantitative filters applied in sequence: market cap ≥$10B, stock price $15-$75, avg daily options volume ≥5,000, ATM bid-ask spread ≤$0.10, IV Rank 30-70, price above 50-day SMA, next earnings >21 days out.
- R2. Each passing candidate is assigned a composite score from 0-100, weighted: IV Rank (25%), options liquidity (20%), technical health (20%), fundamental quality (15%), ROIC potential at 0.30 delta (15%), VRP spread (5%).
- R3. The composite score, each component sub-score, and the raw data feeding each score are all visible in the dashboard.
- R4. Candidates are ranked by composite score, highest first. Score ties break by IV Rank, then options liquidity.

### Dashboard

- R5. The dashboard renders as a single HTML page served by the local web server.
- R6. The dashboard lists all passing candidates with: ticker, composite score, component sub-scores, current price, IV Rank, annualized ROIC estimate at 0.30 delta, ATM bid-ask spread, days to earnings, and a capacity indicator (fits / no capacity / position exists).
- R7. A refresh button triggers an on-demand re-screen with live IBKR data. Refresh progress is streamed via SSE.
- R8. A scheduled morning refresh runs on server start and at a configurable time before market open.

### Account Awareness

- R9. The system reads account summary (net liquidation value, buying power, current positions) from IBKR on each refresh.
- R10. Per-position risk limit defaults to 5% of net liquidation value, configurable via environment variable.
- R11. A candidate is flagged "no capacity" when selling a CSP at its current price would exceed the per-position limit or total deployment limit (configurable, default 50% of NLV).
- R12. Existing positions are shown in a separate section with ticker, type (short put / covered call), P&L, and days to expiration.

## Key Technical Decisions

- **ib_async over ibapi or ib_insync.** The original `ib_insync` was archived in March 2024 after the author's passing. `ib_async` is the community-maintained successor with the same API surface and active releases (v2.0.1, June 2025). The official `ibapi` is callback-based and requires manual event-loop management; ib_async wraps it in asyncio with a synchronous-by-default API that suits a request-response dashboard.
- **Hybrid scanner + local compute pipeline.** IBKR's `reqScannerSubscription` can apply four of our seven filters server-side (market cap, price, options volume, raw IV range) via `TagValue` filters. The remaining three (IV Rank, 50-day SMA position, bid-ask spread) require computed data that the scanner does not support. Phase 1 runs 3 scan variants and deduplicates; Phase 2 pulls detailed data only for survivors. This avoids 6,000 per-ticker API calls. The scanner caps results at 50 per scan variant — effective coverage needs empirical validation on first implementation. Phase 1's `impVolatAbove`/`impVolatBelow` filters on current IV, not IV Rank, so some Phase 1 survivors will fail the Phase 2 IV Rank filter. The 60-second target is an aspiration to measure against, not a guaranteed bound; dominant latency is `reqMktData` per survivor in Phase 2.
- **Flask + Jinja2 with embedded JSON + vanilla JS.** The server embeds candidate data as a JSON blob in a `<script>` tag on initial page load. Vanilla JavaScript parses it, builds a sortable HTML table, and handles all interactivity — no framework dependency, no build step. The refresh button uses `fetch('POST', '/refresh')`; SSE streams progress via EventSource. On SSE `"stage": "done"`, the frontend fetches `GET /api/candidates` and rebuilds the table from the response, preserving the current sort column and direction. All interactivity lives in a single self-contained HTML file with inline CSS and JS.
- **`.env` file for all configuration.** Refresh time, score weights, filter thresholds, risk limits, and IBKR connection port are set in a `.env` file with documented defaults. A CLI argument or settings page adds complexity the single-user v1 does not need.
- **Single-mutex concurrency.** A second refresh request while one is running is rejected with HTTP 409 and a toast notification. Scheduled refresh defers 60 seconds if a manual refresh holds the lock. SSE connections receive a per-refresh-run `refresh_id` (UUID); all connected clients see progress for the current refresh. Each client discards messages with a `refresh_id` older than the most recent it has seen.
- **In-memory state with atomic reference swap and JSON file cache.** Candidate data, account summary, and positions live as an atomic `DashboardState` reference. Writes build a new `DashboardState` and swap the reference under `threading.Lock` — readers see a consistent snapshot. On each successful refresh, state serializes to a JSON cache file via write-to-temp-then-rename for atomicity. A custom JSON encoder handles `datetime` and `numpy` float types. On server restart, cached data loads so the dashboard is useful even before the first refresh or if Gateway is disconnected.
- **`yfinance` as secondary data source for fundamentals and earnings.** IBKR's native API does not provide earnings dates without the Wall Street Horizon add-on (~$49/month), and its fundamental data coverage has gaps. `yfinance` fills market cap, sector, earnings dates, and balance sheet data. Reliability limitations (rate limiting, occasional `None` fields, Yahoo ToS gray area) are acceptable for a single-user local dashboard. When yfinance returns no earnings date for a ticker, the ticker fails the earnings filter (conservative — avoids trading through unknown earnings). A config flag (`FUNDAMENTAL_SOURCE`) allows swapping to a paid provider later without pipeline changes. Market cap from IBKR (scanner) and yfinance may disagree; the dashboard shows the IBKR value and flags discrepancies above 20%.
- **`schedule` library for the morning trigger.** At ~10 lines of code with zero configuration, it is the lightest option that satisfies a single daily trigger. APScheduler is overkill for one job; system Task Scheduler is less portable. Flask must run with `debug=False` to prevent the reloader from starting a duplicate scheduler process. On server start after the scheduled time has passed, the refresh fires immediately unless `SCHEDULE_RUN_ON_START=false` in `.env`. Machine sleep during the scheduled time means a missed refresh — mitigated by the start-time catch-up run.

## High-Level Technical Design

### System Architecture

```mermaid
flowchart TB
    subgraph UserMachine["User Machine (Windows)"]
        Browser["Browser<br/>Dashboard HTML"]
        Flask["Flask Server<br/>localhost:5000"]
        Cache["JSON Cache<br/>last_state.json"]
        Config[".env<br/>Configuration"]
    end

    subgraph IBKR["Interactive Brokers"]
        Gateway["IB Gateway / TWS<br/>localhost:4002"]
        Scanner["Scanner Service"]
        MarketData["Market Data"]
        Account["Account Data"]
    end

    subgraph External["External"]
        Yahoo["Yahoo Finance<br/>(yfinance)"]
    end

    Browser <-->|"HTTP + SSE"| Flask
    Flask <-->|"ib_async socket"| Gateway
    Gateway --> Scanner
    Gateway --> MarketData
    Gateway --> Account
    Flask --> Yahoo
    Flask --> Cache
    Flask --> Config
```

### Screening Pipeline (F1, F2)

```mermaid
flowchart TD
    Start["Refresh Triggered<br/>(scheduled or manual)"] --> Mutex{"Mutex<br/>available?"}
    Mutex -->|"no"| Reject["Reject: toast<br/>'Refresh already running'"]
    Mutex -->|"yes"| GW{"Gateway<br/>connected?"}
    
    GW -->|"no"| Stale["Load cache<br/>Show stale warning"]
    GW -->|"yes"| Phase1["Phase 1: IBKR Scanner"]
    
    Phase1 --> Scan1["Scan: HIGH_OPT_VOLUME<br/>+ TagValue filters"]
    Phase1 --> Scan2["Scan: TOP_OPT_IMPLIED_VOL_GAIN<br/>+ TagValue filters"]
    Phase1 --> Scan3["Scan: MOST_ACTIVE<br/>+ TagValue filters"]
    
    Scan1 --> Dedup["Deduplicate<br/>~100-200 tickers"]
    Scan2 --> Dedup
    Scan3 --> Dedup
    
    Dedup --> Phase2["Phase 2: Detailed Data"]
    Phase2 --> Chain["Pull options chain snapshot<br/>(reqMktData, snapshot=True, tick=101)"]
    Chain --> HistData["Pull 60-day OHLCV<br/>(reqHistoricalData)"]
    HistData --> Fund["Pull fundamentals<br/>(reqFundamentalData + yfinance)"]
    
    Fund --> Filters["Apply computed filters:<br/>IV Rank, 50-day SMA,<br/>bid-ask spread, earnings"]
    Filters --> Score["Score survivors<br/>6-component weighted composite"]
    Score --> Account["Read account data<br/>(reqAccountSummary, reqPositions)"]
    Account --> Capacity["Calculate capacity<br/>per candidate"]
    Capacity --> Render["Build new DashboardState<br/>Atomic reference swap<br/>Serialize to JSON cache"]
    Render --> SSE["SSE: 'stage: done'"]
    SSE --> Fetch["Frontend: fetch /api/candidates"]
    Fetch --> Rebuild["Rebuild table from JSON<br/>Preserve sort state"]
```

### Refresh Data Flow (SSE → UI Update)

```mermaid
sequenceDiagram
    participant Browser
    participant Flask
    participant Pipeline

    Browser->>Flask: POST /refresh
    Flask-->>Browser: 202 Accepted
    Browser->>Flask: GET /progress (EventSource)
    
    loop Pipeline Stages
        Pipeline-->>Flask: Stage update
        Flask-->>Browser: SSE: {"stage": "scanning", "count": 150}
    end
    
    Pipeline-->>Flask: Complete with results
    Flask-->>Browser: SSE: {"stage": "done", "candidates": 22}
    Note over Browser: EventSource receives "done"
    Browser->>Flask: GET /api/candidates
    Flask-->>Browser: JSON candidate list
    Note over Browser: Rebuild sortable table,<br/>preserve current sort column/direction
```

### Concurrency Control

```mermaid
stateDiagram-v2
    [*] --> Idle
    Idle --> Running: Refresh triggered
    Running --> Idle: Refresh completes
    Running --> Running: Second refresh? → Reject + toast
    Idle --> Idle: Scheduler fires during manual refresh → defer 60s
```

### Data Freshness States

```mermaid
stateDiagram-v2
    [*] --> NoData: Server starts, no cache
    NoData --> Fresh: First refresh completes
    NoData --> NoData: Gateway down → show setup instructions
    
    Fresh --> Fresh: Refresh completes (normal)
    Fresh --> Stale: Last refresh > 2 hours ago
    Fresh --> Stale: Gateway disconnected
    
    Stale --> Fresh: Refresh completes
    Stale --> Stale: Refresh fails → keep stale data + warning
```

## Output Structure

```
.
├── .env                          # Configuration (copied from .env.example)
├── .env.example                  # Documented defaults
├── .gitignore                    # Python + Windows
├── README.md                     # Setup and usage instructions
├── requirements.txt              # Python dependencies
├── start.bat                     # Windows startup script
├── src/
│   ├── __init__.py
│   ├── config.py                 # .env loader and validation
│   ├── server.py                 # Flask app factory, routes, SSE
│   ├── ibkr_client.py            # ib_async connection, data fetching
│   ├── screener.py               # Filter pipeline, scoring engine
│   ├── capacity.py               # Account reading, position tracking
│   └── templates/
│       └── dashboard.html        # Single-page dashboard
├── tests/
│   ├── __init__.py
│   ├── conftest.py               # Shared fixtures, mock IB data
│   ├── test_config.py
│   ├── test_screener.py
│   ├── test_capacity.py
│   └── test_integration.py       # Requires IBKR paper account
└── docs/
    ├── brainstorms/
    │   └── 2026-06-21-ibkr-wheel-screener-requirements.md
    └── plans/
        └── 2026-06-21-001-feat-ibkr-wheel-screener-plan.md
```

## Implementation Units

### U1. Project scaffolding and configuration

- **Goal:** Establish the Python project structure, dependencies, `.env` configuration, and `.gitignore` so all subsequent units have a foundation.
- **Requirements:** R10 (configurable risk limit), R8 (configurable refresh time)
- **Dependencies:** None
- **Files:**
  - `requirements.txt` (create)
  - `.env.example` (create)
  - `.gitignore` (create)
  - `src/__init__.py` (create)
  - `src/config.py` (create)
- **Approach:** Pin dependencies: `ib_async>=2.0`, `flask>=3.0`, `yfinance>=1.4`, `schedule>=1.2`, `python-dotenv>=1.0`, `pandas>=2.0`. `src/config.py` loads `.env` via `python-dotenv`, validates required keys, and exposes a `Config` dataclass with defaults for all tunable parameters (score weights, filter thresholds, refresh time, risk limits, IBKR port). Missing `.env` on first run triggers a helpful error pointing to `.env.example`.
- **Test scenarios:**
  - Config loads all values from a valid `.env` file
  - Config applies documented defaults when `.env` keys are absent
  - Config raises clear error on missing required keys (IBKR port)
  - Score weights in `.env` sum validation warns if not 100%
- **Verification:** `python -c "from src.config import Config; print(Config())"` prints the loaded configuration.

### U2. IBKR connection and data layer

- **Goal:** Establish connection to IB Gateway via ib_async and provide data-fetching functions for the screening pipeline and account reader.
- **Requirements:** R1 (market data for filters), R9 (account summary, positions)
- **Dependencies:** U1
- **Files:**
  - `src/ibkr_client.py` (create)
  - `src/capacity.py` (create)
  - `tests/conftest.py` (create — shared fixtures)
  - `tests/test_integration.py` (create — IBKR-specific tests)
- **Approach:** `IBKRClient` class wraps `ib_async.IB()` connection lifecycle: `connect(host, port, clientId)`, `disconnect()`, `is_connected()`. Exposes methods:
  - `run_scanner(scan_code, filters)` → list of `ScannerData` results. Runs up to 3 scanner variants with TagValue filters for market cap, price, options volume, and raw IV range.
  - `get_option_chain_snapshot(contracts)` → list of tickers with bid, ask, IV, OI, volume. Uses `reqMktData` with `snapshot=True` and generic tick list `'101'`.
  - `get_historical_ohlcv(contract, duration, bar_size)` → pandas DataFrame. Used for 50-day SMA and 52-week IV high/low computation.
  - `get_fundamentals(contract)` → parsed XML dict from `reqFundamentalData('ReportSnapshot')`.
  - `get_account_summary()` → dict with NLV, buying power, excess liquidity.
  - `get_positions()` → list of position dicts.
  - `get_52w_iv_range(contract)` → low/high IV from 52-week historical IV data.

  Connection errors surface as `IBKRConnectionError` with a clear message (Gateway not running, wrong port, etc.). All data methods return `None` or empty collections on failure rather than raising — the server layer handles the UX.

- **Patterns to follow:** ib_async's async API wrapped in synchronous methods via `ib.run()` for the request-response pattern. Scanner filters use the new-style `TagValue` list per TWS v974+.
- **Test scenarios:**
  - `IBKRClient.connect()` succeeds when Gateway is running on configured port
  - `IBKRClient.connect()` raises `IBKRConnectionError` when Gateway is not running
  - `run_scanner` returns deduplicated ticker list from multiple scan variants
  - `get_option_chain_snapshot` returns bid, ask, IV, OI, volume per contract
  - `get_historical_ohlcv` returns DataFrame with expected columns (date, open, high, low, close, volume)
  - `get_account_summary` returns NLV and buying power as floats
  - Integration: all data methods return valid data against IBKR paper account (gate: Gateway must be running)
- **Verification:** Run the scanner against a live IBKR paper account with all three scan variants. Measure deduplicated unique ticker count — if below 80, add scan variants or relax thresholds. Verify all data methods return non-empty results for a known ticker (AAPL).

### U3. Screening engine

- **Goal:** Implement the two-phase screening pipeline and composite scoring model.
- **Requirements:** R1, R2, R3, R4
- **Dependencies:** U1, U2
- **Files:**
  - `src/screener.py` (create)
  - `tests/test_screener.py` (create)
- **Approach:**
  `Screener` class orchestrates the pipeline:
  1. **Phase 1 — Scanner pre-filter:** Calls `IBKRClient.run_scanner()` with three scan variants, each carrying `TagValue` filters for `usdMarketCapAbove=10000000000`, `priceAbove=15`, `priceBelow=75`, `optVolumeAbove=5000`, `impVolatAbove=30`, `impVolatBelow=70`. Deduplicates across scans.
  2. **Phase 2 — Computed filters:** For each survivor, calls `get_option_chain_snapshot` (for bid-ask spread, options OI/volume, IV), `get_historical_ohlcv` (for 50-day SMA position), `get_fundamentals` + yfinance (for market cap verification, sector, earnings dates), and `get_52w_iv_range` (for IV Rank computation).
  3. **Filter application:** Applies IV Rank 30-70 (computed from 52-week range), 50-day SMA position (price > SMA), ATM bid-ask spread ≤0.10, earnings >21 days.
  4. **Scoring:** `ScoringEngine` computes the 6-component composite. Each component normalizes to 0-100 via min-max scaling across the survivor set.
     - IV Rank sub-score (25%): raw IV Rank value directly (already 0-100)
     - Options liquidity sub-score (20%): composite of volume percentile and spread (tighter = higher)
     - Technical health sub-score (20%): SMA position, trend strength (price/SMA ratio)
     - Fundamental quality sub-score (15%): sector stability weight, balance sheet health flags from yfinance
     - ROIC potential sub-score (15%): annualized premium / capital at 0.30 delta
     - VRP sub-score (5%): ATM front-month IV minus 20-day realized volatility, negative clamped to 0

  `yfinance` calls are cached to disk (`cache/yfinance/`, auto-created via `os.makedirs(..., exist_ok=True)` on first write) with a 24-hour TTL to avoid rate limiting on repeated scans.
  Returns a `ScreenResult` dataclass: `candidates: list[Candidate]` (ranked), `passed_count: int`, `scanned_count: int`, `duration_seconds: float`.

- **Patterns to follow:** Pipeline pattern — each filter is a callable that takes a `Candidate` and returns `bool`. Filters are registered in a list and applied in order. The scoring engine is a separate class for testability.
- **Test scenarios:**
  - Phase 1 scanner mock returns 50 tickers; deduplication handles overlap correctly
  - Candidate with IV Rank 22 is filtered out (below 30)
  - Candidate with price below 50-day SMA is filtered out
  - Candidate with ATM spread 0.15 is filtered out (above 0.10)
  - Candidate with earnings in 10 days is filtered out
  - AMD-like candidate (all filters pass) receives composite score 70-90
  - Two candidates with identical composite score break tie by IV Rank then options liquidity
  - Empty scanner result produces empty candidate list with "no candidates" message
  - yfinance cache hit avoids HTTP call; cache miss fetches and writes
  - VRP negative values are clamped to 0 in sub-score
  - Covers AE1, AE2
- **Verification:** Run `test_screener.py`. All unit tests pass with mocked IBKR client. Pipeline completes in under 300ms for a 100-ticker survivor set with mocked data.

### U4. Web server and API routes

- **Goal:** Create the Flask application with routes for the dashboard, refresh trigger, SSE progress, and static data serving.
- **Requirements:** R5, R7, R8, R9
- **Dependencies:** U1, U2, U3
- **Files:**
  - `src/server.py` (create)
- **Approach:**
  Flask app factory in `src/server.py`. Routes:
  - `GET /` — renders `dashboard.html` template with embedded JSON from the shared state dict (or cached data if no live data yet).
  - `POST /refresh` — triggers a full pipeline run (U2 + U3) in a background thread wrapped in try/finally. Returns `202 Accepted` if the refresh starts, `409 Conflict` if a refresh is already running. The background thread pushes SSE progress messages to a queue. On pipeline failure, the thread pushes `{"stage": "error", "message": "..."}` and releases the mutex in the finally block.
  - `GET /progress` — SSE endpoint. Client connects with `EventSource`. Server pushes progress events: `{"stage": "scanning", "count": 150}`, `{"stage": "scoring", "count": 40}`, `{"stage": "done", "candidates": 22}`.
  - `GET /api/candidates` — returns the current candidate JSON for client-side re-fetch without full page reload.

  Shared state: `DashboardState` dataclass with `candidates`, `account_summary`, `positions`, `last_refresh`, `is_stale`, `gateway_connected`. Thread-safe via `threading.Lock`. On each successful refresh, serializes to `last_state.json` cache file.

  Stale data logic: `is_stale = True` when last refresh was >2 hours ago OR Gateway is disconnected. Dashboard template reads this flag to show/hide the stale warning banner.

  Error states: Gateway disconnected → load cache, show warning. Account unreadable → show candidates without capacity indicators, warn. Scanner returns empty → show "No candidates passed filters" with a suggestion to adjust thresholds.

- **Patterns to follow:** Flask app factory pattern. SSE via `Response` with `text/event-stream` mimetype and a generator. Background thread for pipeline execution to avoid blocking the request.
- **Test scenarios:**
  - `GET /` returns 200 with dashboard HTML when cache exists
  - `GET /` returns 200 with empty state when no cache and Gateway down
  - `POST /refresh` returns 202 and starts background thread
  - `POST /refresh` returns 409 when refresh already running
  - SSE `/progress` streams stage updates through pipeline stages
  - `GET /api/candidates` returns current candidate JSON
  - Gateway reconnects: stale flag clears on next successful refresh
  - Covers AE4
- **Verification:** Start server with `python -m src.server`. Browser at `localhost:5000` shows dashboard with cached data (or empty state). Gateway disconnect/reconnect produces expected stale/refresh behavior.

### U5. HTML dashboard

- **Goal:** Build the single-page dashboard with embedded JSON data, client-side sorting, score visualization, capacity indicators, and refresh controls.
- **Requirements:** R3, R4, R5, R6, R7, R11, R12
- **Dependencies:** U4
- **Files:**
  - `src/templates/dashboard.html` (create)
- **Approach:**
  Single self-contained HTML file with inline CSS and JavaScript. No external CDN dependencies.

  Sections:
  - **Header:** Dashboard title, last refresh timestamp, Gateway connection status dot (green/red), stale-data warning banner (amber, conditionally shown).
  - **Account summary bar:** NLV, buying power, deployed capital, available capacity — rendered from embedded `account_summary` JSON.
  - **Candidate table:** Sortable columns — Ticker, Price, Score (color-coded: green ≥80, amber 60-79, red <60), IV Rank, ROIC%, Bid-Ask Spread, Days to Earnings, Capacity. Sort indicators in `<thead>` on click. Default sort by Score descending.
  - **Positions section:** Existing positions table — Ticker, Type (Short Put / Covered Call), Strike, Expiration, P&L, DTE.
  - **Refresh controls:** Refresh button with vanilla JS `fetch('POST', '/refresh')` and SSE-driven progress bar (stage name + count). Button disabled during refresh, re-enabled on SSE "done" or "error".
  - **Sub-score detail row:** Clicking a candidate row expands an inline row showing the 6 component sub-scores with mini bar charts (CSS width percentage).

  CSS: Dark theme appropriate for a trading dashboard, responsive enough for desktop use. Capacity indicators: green pill "fits", red pill "no capacity", blue pill "position exists".

  JavaScript: ~150-200 lines of vanilla JS. Parses `#dashboard-data` JSON, builds table rows via `createElement` (XSS-safe), handles column sort with direction toggle, handles row expand/collapse for sub-scores (accordion — only one row expanded at a time), handles SSE connection lifecycle including error and superseded events. On SSE `"stage": "superseded"`, closes current EventSource and resets to idle. On `"stage": "error"`, re-enables refresh button and shows error banner with the failure message. On first load with no data, shows setup instructions with Gateway connection steps and a Retry button. Positions section shows "No active wheel positions" when the array is empty. Account summary bar shows "—" placeholders when data is unavailable.

- **Patterns to follow:** Progressive enhancement — HTML loads with server-rendered initial state from Jinja2; JS enhances with sort, expand, and refresh controls. No framework. Single self-contained file.
- **Test scenarios:**
  - Dashboard renders candidate rows from embedded JSON with correct score color coding
  - Column sort toggles ascending/descending and updates sort indicators
  - Sub-score row expands on click and shows 6 components with mini bars
  - Capacity indicator shows correct pill for "fits", "no capacity", "position exists"
  - Stale-data warning banner appears when `is_stale: true`
  - Gateway disconnected shows red status dot and warning
  - Refresh button disables during refresh, re-enables on SSE "done"
  - Progress bar shows stage name and count during refresh
  - Covers AE1, AE3
- **Verification:** Open `http://localhost:5000` in Chrome and Firefox. Table sorts correctly. Row expand shows sub-scores. Refresh button triggers pipeline and progress displays. Capacity pills match account data.

### U6. Scheduling and refresh orchestration

- **Goal:** Implement the morning scheduled refresh, on-demand refresh, concurrency control, and stale-data management.
- **Requirements:** R7, R8
- **Dependencies:** U3, U4
- **Files:**
  - `src/server.py` (modify — add scheduler integration)
- **Approach:**
  The `schedule` library runs in a daemon thread alongside Flask. On server start, it reads `MORNING_REFRESH_TIME` from config and registers a daily job. The job function calls the same pipeline as `POST /refresh` but suppresses toast notifications (no browser to show them).

  Concurrency control via a module-level `threading.Lock`:
  - `POST /refresh` acquires lock; if unavailable, returns 409.
  - Scheduled refresh attempts lock acquisition; if unavailable (manual refresh running), logs and reschedules for 60 seconds later. Maximum 3 retry attempts; after exhausting retries, logs a warning and skips the scheduled refresh for that morning.
  - SSE connections receive a `refresh_id` (UUID). When the pipeline completes, it checks whether the SSE connection's `refresh_id` matches the completed refresh — if a newer refresh superseded it, the old SSE stream gets a `{"stage": "superseded"}` message.

  Stale-data threshold: `STALE_THRESHOLD_MINUTES` from config (default 120). On `/` request, compare `last_refresh` timestamp. Also set stale on Gateway disconnect.

- **Patterns to follow:** Daemon thread for scheduler — Flask's dev server runs single-threaded by default, but the scheduler thread is independent. Production would use `waitress` or `gunicorn` with a single worker.
- **Test scenarios:**
  - Manual refresh while another is running returns 409
  - Scheduled refresh defers when manual refresh holds the lock
  - Scheduled refresh runs successfully when lock is free
  - SSE stale connections receive "superseded" on new refresh
  - Stale flag sets when last refresh exceeds threshold
- **Verification:** Set `MORNING_REFRESH_TIME` to 1 minute in the future. Start server. Verify scheduler fires and pipeline runs. Click refresh during pipeline — verify 409. Verify SSE progress on manual refresh.

### U7. Startup script and README

- **Goal:** Provide a one-click Windows startup experience and clear setup documentation.
- **Requirements:** None (operational)
- **Dependencies:** U1-U6
- **Files:**
  - `start.bat` (create)
  - `README.md` (modify — replace stub)
- **Approach:**
  `start.bat`:
  1. Checks for `.env` file; if missing, copies `.env.example` and prompts user to edit it
  2. Checks for Python; if missing, directs to python.org
  3. Checks for `venv/`; if missing, creates it
  4. Activates venv, installs `requirements.txt`
  5. Prints "Starting dashboard server..." and runs `python -m src.server`
  6. Opens `http://localhost:5000` in default browser

  `README.md` covers:
  - What the dashboard does (one paragraph)
  - Prerequisites (Python 3.11+, IBKR account, IB Gateway installed and configured)
  - Setup steps (numbered list: clone, copy .env, edit .env, start Gateway, run start.bat)
  - Configuration reference (all .env keys with defaults and descriptions)
  - Usage (open dashboard, click refresh, understand the scores)
  - Troubleshooting (Gateway not connected, stale data, no candidates, yfinance rate limiting)
- **Test scenarios:**
  - `start.bat` copies `.env.example` when `.env` is missing
  - `start.bat` detects missing Python and prints helpful message
  - README setup instructions work when followed step-by-step on a clean Windows machine
- **Verification:** `Test expectation: none — operational artifact.` Verify manually: follow README steps on a machine with IB Gateway.

### U8. Testing

- **Goal:** Ensure the screening engine, scoring model, capacity calculator, and configuration have comprehensive unit test coverage. Provide integration test scaffolding for IBKR-dependent paths.
- **Requirements:** All R1-R12 (coverage)
- **Dependencies:** U1, U2, U3 (tests exercise these)
- **Files:**
  - `tests/__init__.py` (create)
  - `tests/conftest.py` (modify — add additional fixtures and mock helpers)
  - `tests/test_config.py` (create)
  - `tests/test_screener.py` (modify — add capacity-related edge case scenarios)
  - `tests/test_capacity.py` (create)
  - `tests/test_integration.py` (modify — add account-specific integration scenarios)
- **Approach:**
  Unit tests (`test_screener.py`, `test_capacity.py`, `test_config.py`) use pytest with mocked IBKR client. Conftest provides fixture factories for realistic `Candidate` objects and mock scanner/option chain/historical data.

  Integration tests (`test_integration.py`) require IB Gateway connected to a paper account. They test real connection, real scanner results, real account data. Marked with `@pytest.mark.integration` and skipped if `IBKR_INTEGRATION_TESTS=1` is not set.

  Use `pytest-cov` for coverage reporting. Target: ≥90% line coverage on `screener.py`, `capacity.py`, `config.py`. `ibkr_client.py` and `server.py` are integration-heavy and target ≥60%.

  `conftest.py` fixtures:
  - `mock_ib_client` — `unittest.mock.MagicMock` with configured return values for all `IBKRClient` methods
  - `sample_candidates` — list of 5 `Candidate` dataclass instances representing a realistic screening result
  - `sample_account` — dict matching `get_account_summary()` return shape
  - `sample_positions` — list of position dicts including short puts and covered calls

- **Patterns to follow:** Arrange-Act-Assert. Mock at the `IBKRClient` boundary — the screening engine and scoring model are tested against predictable data, not a live connection. One test class per module.
- **Test scenarios:**
  - (Additional to scenarios listed in U1-U3, which cover the detailed cases)
  - `test_capacity.py`:
    - Candidate within per-position and total deployment limits shows "fits"
    - Candidate exceeding per-position limit shows "no capacity"
    - Total deployed capital + new position exceeds total deployment limit → "no capacity"
    - Existing position for same ticker shows "position exists"
    - Covers AE3
- **Verification:** `pytest tests/ -v` passes all unit tests. `pytest tests/ -v -m "not integration"` passes without Gateway. `IBKR_INTEGRATION_TESTS=1 pytest tests/test_integration.py -v` passes with Gateway.

## Scope Boundaries

Carried from the origin document:

### Deferred for later

- Trade execution and position management (auto-rolling, profit-taking orders)
- Packaged desktop app distribution (Electron/Tauri wrapper, installer, license key system)
- SaaS multi-tenant hosting with user authentication and per-user Gateway management
- Mobile-responsive layout or dedicated mobile app

### Outside this product's identity

- Trade recommendation or advice — the dashboard scores and presents data; trade decisions remain with the user
- Backtesting or strategy simulation — the system evaluates current candidates, not historical performance
- Multi-broker support — IBKR only

### Deferred to follow-up work

- Earnings filter "or expiration windows before earnings" clause — requires a strike/expiration selection model not in v1 scope
- IBKR margin-based CSP collateral calculation via `reqWhatIfOrder` — conservative estimate suffices for v1
- Dashboard settings page for live weight/threshold tuning — `.env` editing covers v1
- Automated IB Gateway reconnection or `ibeam` integration for headless Gateway auth

## Risks & Dependencies

- **IB Gateway daily restart.** IB Gateway disconnects every 24 hours and requires 2FA re-authentication on restart. The dashboard handles this gracefully (shows cached data + disconnected warning), but the user must restart Gateway daily. The `ibeam` project can automate Gateway auth but is deferred.
- **Scanner result cap.** IBKR scanner returns at most 50 results per scan variant. Running 3 variants and deduplicating covers ~100-150 unique tickers, but a stock meeting all filter criteria could be missed if it doesn't rank in the top 50 of any scan variant. Tuning scan codes and adding more variants mitigates this.
- **yfinance rate limiting.** Yahoo Finance aggressively rate-limits requests. The 24-hour cache and 200-500ms delays between ticker requests mitigate this, but a full cache miss on a 200-ticker survivor set could take 1-2 minutes for yfinance alone. If this proves problematic, the alternative `yahooquery` library or a paid provider (Finnhub, Polygon.io) replaces it.
- **Options data requires `reqMktData` streaming path.** `reqTickers()` snapshot does not return options OI, volume, or bid-ask — must use `reqMktData` with `snapshot=True` and generic tick `'101'`, even in snapshot mode. This is a per-contract call and is the dominant latency source in Phase 2.
- **Single-point-of-failure on IB Gateway.** The entire system depends on one local process. Gateway crashes or machine sleep breaks the pipeline.
- **Python on Windows.** Some packages in the scientific Python ecosystem (pandas, numpy) can have Windows-specific installation issues. `requirements.txt` should pin known-good versions. The `start.bat` setup path with venv isolates the environment.

## Acceptance Examples

Carried from the origin document:

- AE1. All filters pass — AMD has market cap $180B, price $62, options volume 485K/day, ATM spread $0.03, IV Rank 52, price above 50-day SMA, earnings 45 days out → appears in ranked list with composite score 70-90 and "fits" capacity indicator.
- AE2. Failed on IV Rank — KO has IV Rank 22 (below the 30 floor) → excluded from candidate list regardless of passing all other filters.
- AE3. Account at capacity — Account NLV $25,000 with 3 existing wheel positions consuming $12,000 in CSP collateral. Per-position limit $1,250 (5%). A $55 candidate's CSP would require $5,500 collateral → shows "no capacity" because $5,500 + $12,000 = $17,500 exceeds the configurable total deployment limit.
- AE4. Gateway disconnected — IB Gateway is not running or the connection dropped → dashboard displays last-known data with a visible stale-data warning, the timestamp of the last successful pull, and a "Gateway: Disconnected" status indicator.

## Sources / Research

- Origin requirements: `docs/brainstorms/2026-06-21-ibkr-wheel-screener-requirements.md`
- ib_async (active fork of ib_insync): `github.com/ib-api-reloaded/ib_async` — v2.0.1, June 2025
- IBKR TWS API ScannerSubscription: `interactivebrokers.github.io/tws-api/market_scanners.html` — TagValue filter system (TWS v974+)
- Options data retrieval via reqMktData snapshot: `ib_insync` issue #259 confirms reqTickers() does not return OI/volume
- yfinance: `github.com/ranaroussi/yfinance` — v1.4.1, May 2026
- Wheel strategy screening criteria: TradeAlgo, MarketXLS, ApexVol, Barchart, Quantcha guides (June 2026)
