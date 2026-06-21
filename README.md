# IBKR Wheel Screener

A local web dashboard that screens US equities for the options wheel strategy. Connects to Interactive Brokers via IB Gateway, applies quantitative filters, scores candidates with a weighted composite, and overlays account data for capacity awareness.

## What It Does

- Screens ~6,000 US equities through 7 quantitative filters (market cap, price, options volume, spread, IV Rank, technical position, earnings timing)
- Scores surviving candidates with a 6-component composite (IV Rank, liquidity, technical health, fundamentals, ROIC potential, VRP spread)
- Displays ranked results with sub-scores and raw data in a sortable dashboard
- Reads your IBKR account data to flag which candidates fit your buying power
- Refreshes automatically each morning and on demand

## Prerequisites

- **Python 3.11+** — [python.org](https://www.python.org/)
- **Interactive Brokers account** with US equity and options Level 1 market data subscriptions
- **IB Gateway** (or TWS) installed and configured:
  - API connections enabled on port 4002 (Gateway) or 7497 (TWS)
  - "Allow connections from localhost only" checked
  - "Read-Only API" is sufficient (no trade execution happens)

## Setup

1. **Clone or download** this repository.

2. **Copy and edit configuration:**
   ```bash
   copy .env.example .env
   notepad .env
   ```
   Set at minimum `IBKR_PORT` to match your Gateway/TWS API port.

3. **Start IB Gateway** and log in (2FA if required). Confirm API connections are enabled.

4. **Run the launcher:**
   ```bash
   start.bat
   ```
   This creates a virtual environment, installs dependencies, and starts the server.

5. **Open** `http://localhost:5000` in your browser (the launcher opens it automatically).

## Configuration Reference

All settings are in `.env`. See `.env.example` for full defaults and descriptions.

| Key | Default | Description |
|-----|---------|-------------|
| `IBKR_HOST` | `127.0.0.1` | IB Gateway/TWS host |
| `IBKR_PORT` | `4002` | API port (4002=Gateway, 7497=TWS) |
| `IBKR_CLIENT_ID` | `1` | Unique client ID for API connection |
| `MORNING_REFRESH_TIME` | `08:55` | Daily scheduled refresh (24h, local) |
| `SCHEDULE_RUN_ON_START` | `true` | Run refresh immediately on server start |
| `PER_POSITION_RISK_PCT` | `0.05` | Per-position risk (fraction of NLV) |
| `TOTAL_DEPLOYMENT_PCT` | `0.50` | Max total deployment (fraction of NLV) |
| `SCORE_WEIGHTS` | `0.25,0.20,0.20,0.15,0.15,0.05` | Six component weights (must sum to 1.0) |
| `FUNDAMENTAL_SOURCE` | `yfinance` | Data source for fundamentals/earnings |
| `STALE_THRESHOLD_MINUTES` | `120` | Minutes before data is marked stale |

## Usage

1. **View candidates:** Open the dashboard. The table shows ranked candidates with scores, IV Rank, ROIC estimates, and capacity indicators.
2. **Inspect a candidate:** Click any row to expand the 6 component sub-scores with mini bar charts.
3. **Refresh:** Click "Refresh" to pull live data. Progress streams via the progress bar.
4. **Sort:** Click any column header to sort. Default sort is by composite score descending.
5. **Check capacity:** Each row shows a capacity pill — green "fits", red "no capacity", blue "position exists".
6. **Review positions:** The bottom section shows your active wheel positions with P&L and DTE.

## Troubleshooting

### "Gateway: Disconnected" status
- Confirm IB Gateway is running and logged in
- Check API Settings in Gateway: port matches `IBKR_PORT`, "Enable ActiveX and Socket Clients" is checked
- TWS users: ensure port is 7497 (not 4002)

### Stale data warning
- Data is over 2 hours old. Click "Refresh" to pull fresh data.
- If Gateway is disconnected, the last-known data is shown with a warning.

### "No candidates passed filters"
- Market conditions may be quiet. Try lowering `IV_RANK_MIN` or `OPT_VOLUME_MIN` in `.env`.
- Scanner may return fewer than 50 tickers. Check that market data subscriptions are active.

### yfinance rate limiting
- On first run, pulling fundamentals data for many tickers can trigger Yahoo rate limits.
- Data is cached for 24 hours in `cache/yfinance/`. Subsequent runs are fast.
- If persistent, consider switching `FUNDAMENTAL_SOURCE` to a paid provider.

### Python/package issues on Windows
- Ensure Python 3.11+ is installed and in PATH
- Delete `venv/` and re-run `python -m venv venv` then `pip install -r requirements.txt`
- If pandas/numpy fail, install [Microsoft Visual C++ Redistributable](https://aka.ms/vs/17/release/vc_redist.x64.exe)

## Architecture

- **Backend:** Flask 3.x with ib_async 2.x (community fork of ib_insync)
- **Frontend:** Single HTML page with embedded JSON, vanilla JS, no framework
- **Data:** IBKR for market data + yfinance for fundamentals/earnings fallback
- **Progress:** Server-Sent Events (SSE) streams pipeline stages to the browser
- **Cache:** JSON file cache (`last_state.json`) for resilience between Gateway restarts

## License

Private use. Not licensed for redistribution.
