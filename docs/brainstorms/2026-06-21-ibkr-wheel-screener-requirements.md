---
date: 2026-06-21
topic: ibkr-wheel-screener
---

## Summary

A local web dashboard that connects to IBKR via IB Gateway, screens US equities through quantitative filters, and presents scored wheel-strategy candidates ranked by a weighted composite. It refreshes on a morning schedule and on demand, and reads account data to flag which candidates fit current buying power and position limits.

## Problem Frame

The wheel strategy — selling cash-secured puts and, if assigned, covered calls — is capital-intensive and stock-sensitive. Picking the wrong underlying can destroy months of premium in a single move. Picking well means filtering ~6,000 US equities down to 20–25 names across dimensions of liquidity, volatility, technical health, and fundamental quality, then calculating return potential at specific strikes. Doing this manually each morning is impractical. Existing screeners (Finviz, Barchart, TradeAlgo) either lack wheel-specific scoring, don't integrate IBKR account data for capacity checks, or sit behind monthly subscriptions.

This system exists to make the morning screening decision fast and quantitative: open the dashboard, see the ranked list with scores and supporting data, and know which candidates fit the account.

## Key Decisions

- **Composite score over single-metric ranking.** A weighted 6-component score combines IV Rank, options liquidity, technical health, fundamental quality, ROIC potential, and VRP spread — each normalized to 0–100 — so the ranking reflects the full picture rather than optimizing one dimension.
- **IB Gateway as the bridge, not direct API.** IBKR requires TWS or IB Gateway running locally as a connection bridge. The server connects to Gateway's socket; the user launches Gateway before using the dashboard.
- **Local web server over static HTML report.** A persistent server handles scheduled morning refresh and on-demand button-click refresh with live IBKR pulls. No command line needed day-to-day beyond starting the server and Gateway.
- **Local-only v1 with SaaS upgrade path.** The initial system is single-user, localhost-only. The screening engine and data model are decoupled enough that a future SaaS version can reuse the core pipeline with per-user Gateway instances or a licensed IBKR data feed.
- **Account-aware but trade-execution-free.** The dashboard shows buying power remaining and per-position risk budget, but does not place or manage trades.

## Requirements

### Screening

- R1. The system screens all US equities available through IBKR market data against the following quantitative filters in sequence:

  | Filter | Criterion |
  |--------|-----------|
  | Market cap | ≥ $10 billion |
  | Stock price | $15–$75 |
  | Avg daily options volume | ≥ 5,000 contracts |
  | ATM bid-ask spread | ≤ $0.10 |
  | IV Rank (1-year) | 30–70 |
  | Price vs 50-day SMA | Price above 50-day MA |
  | Days to next earnings | > 21 days, or expiration windows available before earnings |

- R2. Each passing candidate is assigned a composite score from 0–100, weighted as follows: IV Rank (25%), options liquidity (20%), technical health (20%), fundamental quality (15%), ROIC potential at 0.30 delta (15%), VRP spread (5%).
- R3. The composite score, each component sub-score, and the raw data feeding each score are all visible in the dashboard for every candidate.
- R4. Candidates are ranked by composite score, highest first.

### Dashboard

- R5. The dashboard renders as a single HTML page served by the local web server.
- R6. The dashboard lists all passing candidates with: ticker, composite score, component sub-scores, current price, IV Rank, annualized ROIC estimate at 0.30 delta, ATM bid-ask spread, days to earnings, and a capacity indicator (fits / no capacity / position exists).
- R7. A refresh button triggers an on-demand re-screen with live IBKR data.
- R8. A scheduled morning refresh runs automatically on server start and at a configurable time before market open.

### Account Awareness

- R9. The system reads account summary (net liquidation value, buying power, current positions) from IBKR on each refresh.
- R10. Per-position risk limit defaults to 5% of net liquidation value, configurable.
- R11. A candidate is flagged "no capacity" when selling a CSP at its current price would exceed the per-position limit or remaining buying power.
- R12. Existing wheel positions (short puts, assigned shares with covered calls) are shown in a separate section with current P&L and days to expiration.

## Key Flows

- F1. Morning screening
  - **Trigger:** Server scheduler fires at configured pre-market time.
  - **Steps:** Server connects to IB Gateway → pulls market data for the equity universe → applies screening filters → scores passing candidates → reads account data → renders updated dashboard HTML. If Gateway is not connected, the dashboard shows last-known data with a stale-data warning and connection status.
  - **Covers:** R1, R2, R8, R9

- F2. On-demand refresh
  - **Trigger:** User clicks refresh button in dashboard, or loads the dashboard while server is running.
  - **Steps:** Same pipeline as F1. During the pull, the dashboard shows a loading state with progress (e.g., "Screening 1,200 candidates… → Scoring 40… → Done").
  - **Covers:** R7

- F3. Candidate assessment
  - **Trigger:** User opens the dashboard.
  - **Steps:** Scan the ranked list top-to-bottom → check composite score and component sub-scores for the top candidates → note the capacity indicator → if "fits," the candidate is actionable (user opens TWS to trade manually). If the top candidate doesn't feel right, look at the sub-scores to understand why it ranked high and decide whether to skip.
  - **Covers:** R3, R4, R5, R6, R11

## Acceptance Examples

- AE1. All filters pass
  - **Covers:** R1, R2, R6
  - **Given:** AMD has market cap $180B, price $62, options volume 485K/day, ATM spread $0.03, IV Rank 52, price above 50-day SMA, earnings 45 days out.
  - **When:** The screen runs.
  - **Then:** AMD appears in the ranked list with a composite score between 70–90 and "fits" capacity indicator (assuming sufficient buying power).

- AE2. Failed on IV Rank
  - **Covers:** R1
  - **Given:** KO has IV Rank 22 (below the 30 floor).
  - **When:** The screen runs.
  - **Then:** KO is excluded from the candidate list regardless of passing all other filters.

- AE3. Account at capacity
  - **Covers:** R11, R12
  - **Given:** Account NLV is $25,000 with 3 existing wheel positions consuming $12,000 in CSP collateral. Per-position limit is $1,250 (5%).
  - **When:** The screen runs and a $55 candidate's CSP would require $5,500 in collateral.
  - **Then:** That candidate shows "no capacity" because $5,500 + $12,000 = $17,500, which against $25,000 NLV may exceed the configurable total deployment limit.

- AE4. Gateway disconnected
  - **Covers:** F1
  - **Given:** IB Gateway is not running or the connection dropped.
  - **When:** The morning refresh fires or the user clicks refresh.
  - **Then:** The dashboard displays last-known data with a visible stale-data warning, the timestamp of the last successful pull, and a "Gateway: Disconnected" status indicator.

## Success Criteria

- The user can open the dashboard and see a ranked, scored candidate list within 60 seconds of starting the server (assuming Gateway is connected and market data is available).
- Every candidate in the list has survived all 7 quantitative filters — no manual overrides are needed for the list to be actionable.
- The composite score meaningfully separates candidates: the top-ranked candidate should be a defensible choice on inspection of its sub-scores and raw data.
- Account capacity indicators are accurate against IBKR's reported buying power and position list on each refresh.

## Scope Boundaries

### Deferred for later

- Trade execution and position management (auto-rolling, profit-taking orders).
- Packaged desktop app distribution (Electron/Tauri wrapper, installer, license key system).
- SaaS multi-tenant hosting with user authentication and per-user Gateway management.
- Mobile-responsive layout or dedicated mobile app.

### Outside this product's identity

- Trade recommendation or advice — the dashboard scores and presents data; trade decisions remain with the user.
- Backtesting or strategy simulation — the system evaluates current candidates, not historical performance.
- Multi-broker support — IBKR only.

## Dependencies / Assumptions

- IBKR account with US equity and options Level 1 market data subscriptions.
- IB Gateway (or TWS) must be running locally with API connections enabled on the configured port.
- The 8 screening criteria and 6 score weights are the initial set; the user accepts that tuning weights over time is expected and the system should make weights configurable (not hardcoded).
- Fundamental quality scoring relies on IBKR's fundamentals API for balance sheet and earnings data. If IBKR's fundamentals coverage has gaps, a secondary data source (Yahoo Finance) may supply the missing fields.
- The system runs on Windows as the primary platform.
- The HTML dashboard is viewed in a desktop browser on the same machine running the server — no network exposure or authentication is in scope.

## Sources / Research

- Web research on wheel strategy screening criteria: TradeAlgo, MarketXLS, ApexVol, Barchart, Quantcha, and Option Samurai guides (June 2026).
- IBKR API documentation: TWS API and Client Portal API both require a locally running Gateway/TWS instance as a bridge.
