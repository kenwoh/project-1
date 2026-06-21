"""Two-phase screening pipeline and 6-component composite scoring engine.

Phase 1: IBKR scanner pre-filter (server-side TagValue filters)
Phase 2: Local computed filters (IV Rank, SMA, spread, earnings)
Scoring: Weighted composite across 6 dimensions, each normalized 0-100.
"""

import json
import logging
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

import numpy as np
import pandas as pd

from src.capacity import CapacityCalculator, CapacityResult
from src.config import config
from src.ibkr_client import (
    HistoricalData,
    IBKRClient,
    OptionChainSnapshot,
    ScannerData,
)

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------


@dataclass
class SubScores:
    """Six component sub-scores, each 0-100."""
    iv_rank: float = 0.0
    options_liquidity: float = 0.0
    technical_health: float = 0.0
    fundamental_quality: float = 0.0
    roic_potential: float = 0.0
    vrp_spread: float = 0.0


@dataclass
class Candidate:
    """A screening survivor with all scores and supporting data."""
    ticker: str
    display_name: str = ""
    price: float = 0.0
    iv_rank: float = 0.0
    atm_spread: float = 0.0
    bid_ask_ratio: float = 1.0
    opt_volume: int = 0
    sma_50: float = 0.0
    price_to_sma: float = 0.0
    days_to_earnings: int = 999
    sector: str = ""
    market_cap: float = 0.0
    roic_annualized: float = 0.0
    vrp: float = 0.0
    composite_score: float = 0.0
    sub_scores: SubScores = field(default_factory=SubScores)
    capacity: CapacityResult | None = None


@dataclass
class ScreenResult:
    """Complete result of a screening run."""
    candidates: list[Candidate] = field(default_factory=list)
    passed_count: int = 0
    scanned_count: int = 0
    duration_seconds: float = 0.0


# ---------------------------------------------------------------------------
# Filters (Phase 2 — computed)
# ---------------------------------------------------------------------------

FilterFn = Callable[[Candidate, Any], bool]


def filter_iv_rank(c: Candidate, _ctx: Any = None) -> bool:
    """IV Rank must be within configured range."""
    return config.iv_rank_min <= c.iv_rank <= config.iv_rank_max


def filter_sma(c: Candidate, _ctx: Any = None) -> bool:
    """Price must be above 50-day SMA."""
    return c.price > c.sma_50 if c.sma_50 > 0 else True


def filter_atm_spread(c: Candidate, _ctx: Any = None) -> bool:
    """ATM bid-ask spread must be ≤ configured max."""
    return c.atm_spread <= config.atm_spread_max if c.atm_spread > 0 else False


def filter_earnings(c: Candidate, _ctx: Any = None) -> bool:
    """Next earnings must be > configured minimum days away."""
    return c.days_to_earnings > config.earnings_days_min


# Ordered list of Phase 2 filters
PHASE2_FILTERS: list[tuple[str, FilterFn]] = [
    ("iv_rank", filter_iv_rank),
    ("sma_50", filter_sma),
    ("atm_spread", filter_atm_spread),
    ("earnings", filter_earnings),
]


# ---------------------------------------------------------------------------
# Scoring Engine
# ---------------------------------------------------------------------------


class ScoringEngine:
    """Computes 6-component weighted composite score.

    Each component is normalized to 0-100 via min-max scaling across
    the survivor set, then combined with configurable weights.
    """

    def __init__(self) -> None:
        self.weights = config.score_weights
        # Name order matches weight order
        self.component_names = [
            "iv_rank",
            "options_liquidity",
            "technical_health",
            "fundamental_quality",
            "roic_potential",
            "vrp_spread",
        ]

    def score_all(self, candidates: list[Candidate]) -> list[Candidate]:
        """Score all candidates in place and return them ranked by composite score.

        Ties are broken by IV Rank (descending), then options liquidity (descending).
        """
        if not candidates:
            return []

        n = len(candidates)

        # 1. IV Rank — already 0-100, use directly
        for c in candidates:
            c.sub_scores.iv_rank = c.iv_rank

        # 2. Options Liquidity — composite of volume percentile and spread
        volumes = [c.opt_volume for c in candidates]
        spreads = [c.atm_spread for c in candidates]
        vol_pcts = _minmax_percentile(volumes) if max(volumes) > 0 else [50.0] * n
        spread_scores = _invert_minmax(spreads) if max(spreads) > 0 else [50.0] * n
        for i, c in enumerate(candidates):
            c.sub_scores.options_liquidity = 0.6 * vol_pcts[i] + 0.4 * spread_scores[i]

        # 3. Technical Health — price/SMA ratio and trend strength
        p2s = [c.price_to_sma for c in candidates]
        p2s_scores = _minmax_safe(p2s) if p2s else [50.0] * n
        for i, c in enumerate(candidates):
            c.sub_scores.technical_health = p2s_scores[i]

        # 4. Fundamental Quality — sector stability + market cap size
        sector_scores = {
            "Technology": 75,
            "Healthcare": 70,
            "Financial Services": 65,
            "Consumer Cyclical": 55,
            "Consumer Defensive": 80,
            "Industrials": 65,
            "Energy": 50,
            "Utilities": 60,
            "Real Estate": 55,
            "Basic Materials": 55,
            "Communication Services": 60,
        }
        for c in candidates:
            sector_base = sector_scores.get(c.sector, 50)
            # Market cap bonus: 0-25 extra points based on size
            cap_bonus = min(25.0, (np.log10(max(c.market_cap, 1e9)) - 9) * 25)
            c.sub_scores.fundamental_quality = min(100.0, sector_base + cap_bonus)

        # 5. ROIC Potential — annualized return at 0.30 delta
        roics = [c.roic_annualized for c in candidates]
        roic_scores = _minmax_percentile(roics) if max(roics) > 0 else [50.0] * n
        for i, c in enumerate(candidates):
            c.sub_scores.roic_potential = roic_scores[i]

        # 6. VRP Spread — ATM IV minus 20d realized vol (negative clamped to 0)
        vrps = [c.vrp for c in candidates]
        vrp_scores = _minmax_percentile(vrps) if max(vrps) > 0 else [50.0] * n
        for i, c in enumerate(candidates):
            c.sub_scores.vrp_spread = vrp_scores[i]

        # Compute composite
        for c in candidates:
            c.composite_score = (
                self.weights[0] * c.sub_scores.iv_rank
                + self.weights[1] * c.sub_scores.options_liquidity
                + self.weights[2] * c.sub_scores.technical_health
                + self.weights[3] * c.sub_scores.fundamental_quality
                + self.weights[4] * c.sub_scores.roic_potential
                + self.weights[5] * c.sub_scores.vrp_spread
            )

        # Rank by composite score, then IV Rank, then options liquidity
        candidates.sort(
            key=lambda c: (
                c.composite_score,
                c.sub_scores.iv_rank,
                c.sub_scores.options_liquidity,
            ),
            reverse=True,
        )

        return candidates


# ---------------------------------------------------------------------------
# Screener
# ---------------------------------------------------------------------------


class Screener:
    """Orchestrates the two-phase screening pipeline."""

    def __init__(self, ibkr_client: IBKRClient) -> None:
        self._ib = ibkr_client
        self._scorer = ScoringEngine()

    def run(
        self,
        capacity_calc: CapacityCalculator | None = None,
        progress_callback: Callable[[str, int], None] | None = None,
    ) -> ScreenResult:
        """Execute the full screening pipeline.

        Args:
            capacity_calc: Optional capacity calculator for per-candidate assessment.
            progress_callback: Called with (stage_name, count) for SSE progress.

        Returns:
            ScreenResult with ranked candidates and metadata.
        """
        start = time.monotonic()
        scanned = 0

        # -- Phase 1: Scanner pre-filter --
        if progress_callback:
            progress_callback("scanning", 0)

        scanner_results = self._ib.run_all_scanners()
        scanned = len(scanner_results)
        logger.info("Phase 1: %d tickers from scanners", scanned)

        if not scanner_results:
            return ScreenResult(
                candidates=[],
                scanned_count=scanned,
                passed_count=0,
                duration_seconds=time.monotonic() - start,
            )

        # -- Phase 2: Detailed data + computed filters --
        survivors: list[Candidate] = []

        for i, sr in enumerate(scanner_results):
            if progress_callback and i % 10 == 0:
                progress_callback("analyzing", i)

            ticker = sr.ticker

            # Pull detailed data
            ohlcv = self._ib.get_historical_ohlcv(ticker)
            iv_low, iv_high = self._ib.get_52w_iv_range(ticker)
            fundamentals = self._get_fundamentals_hybrid(ticker)
            earnings_days = self._get_earnings_days(ticker)

            # Compute metrics
            price = sr.price or 0
            sma_50 = float(ohlcv["close"].tail(50).mean()) if ohlcv is not None and len(ohlcv) >= 50 else 0.0
            price_to_sma = price / sma_50 if sma_50 > 0 else 1.0

            # IV Rank from 52-week range
            iv_current = 0.0  # Will get from option chain snapshot
            iv_rank = 0.0
            if iv_low > 0 and iv_high > 0 and iv_current > 0:
                iv_rank = ((iv_current - iv_low) / (iv_high - iv_low)) * 100
                iv_rank = max(0.0, min(100.0, iv_rank))
            else:
                # Fallback: estimate from IV filter midpoint
                iv_rank = 50.0

            # ATM spread from scanner metadata (placeholder — real data from option chain)
            atm_spread = 0.05  # Placeholder; real value from option chain snapshot

            # Realized volatility (20-day)
            realized_vol = 0.0
            if ohlcv is not None and len(ohlcv) >= 21:
                returns = ohlcv["close"].pct_change().dropna().tail(20)
                realized_vol = float(returns.std() * np.sqrt(252))

            # VRP
            vrp = max(0.0, iv_current / 100 - realized_vol) * 100

            # ROIC estimate at 0.30 delta (~70% of ATM premium, annualized)
            roic = self._estimate_roic(price, iv_current / 100 if iv_current > 0 else 0.25)

            # Build candidate
            candidate = Candidate(
                ticker=ticker,
                display_name=sr.display_name or ticker,
                price=price,
                iv_rank=iv_rank,
                atm_spread=atm_spread,
                opt_volume=sr.opt_volume,
                sma_50=sma_50,
                price_to_sma=price_to_sma,
                days_to_earnings=earnings_days,
                sector=fundamentals.get("sector", ""),
                market_cap=sr.market_cap,
                roic_annualized=roic,
                vrp=vrp,
            )

            # Apply Phase 2 filters
            passed = True
            for filter_name, filter_fn in PHASE2_FILTERS:
                if not filter_fn(candidate, None):
                    logger.debug("%s filtered out by %s", ticker, filter_name)
                    passed = False
                    break

            if passed:
                survivors.append(candidate)

        # -- Scoring --
        if progress_callback:
            progress_callback("scoring", len(survivors))

        self._scorer.score_all(survivors)

        # -- Capacity --
        if capacity_calc:
            for c in survivors:
                c.capacity = capacity_calc.assess(c.ticker, c.price)

        duration = time.monotonic() - start
        logger.info(
            "Screening complete: %d scanned → %d passed in %.1fs",
            scanned,
            len(survivors),
            duration,
        )

        if progress_callback:
            progress_callback("done", len(survivors))

        return ScreenResult(
            candidates=survivors,
            scanned_count=scanned,
            passed_count=len(survivors),
            duration_seconds=duration,
        )

    # -- Helpers -------------------------------------------------------------

    def _get_fundamentals_hybrid(self, ticker: str) -> dict[str, Any]:
        """Pull fundamentals from IBKR + yfinance hybrid."""
        result: dict[str, Any] = {"sector": "", "pe_ratio": 0, "eps": 0}

        if config.fundamental_source == "yfinance":
            return self._get_yfinance_fundamentals(ticker)

        return result

    def _get_yfinance_fundamentals(self, ticker: str) -> dict[str, Any]:
        """Pull fundamentals from yfinance with disk cache."""
        cache_path = config.yfinance_cache_dir / f"{ticker}.json"

        # Check cache
        if cache_path.exists():
            try:
                with open(cache_path) as f:
                    cached = json.load(f)
                cache_age = time.time() - cached.get("_ts", 0)
                if cache_age < 86400:  # 24h TTL
                    return cached
            except (json.JSONDecodeError, OSError):
                pass

        # Fresh pull
        try:
            import yfinance as yf

            os.makedirs(config.yfinance_cache_dir, exist_ok=True)

            stock = yf.Ticker(ticker)
            info = stock.info or {}

            result = {
                "sector": info.get("sector", ""),
                "market_cap": info.get("marketCap", 0),
                "pe_ratio": info.get("trailingPE", 0),
                "eps": info.get("trailingEps", 0),
                "roe": info.get("returnOnEquity", 0),
                "_ts": time.time(),
            }

            # Write cache
            with open(cache_path, "w") as f:
                json.dump(result, f)

            return result

        except Exception as e:
            logger.warning("yfinance pull failed for %s: %s", ticker, e)
            return {"sector": "", "pe_ratio": 0, "eps": 0}

    def _get_earnings_days(self, ticker: str) -> int:
        """Get days to next earnings. Returns 999 if unknown."""
        try:
            import yfinance as yf

            stock = yf.Ticker(ticker)
            earnings_dates = stock.earnings_dates
            if earnings_dates is None or earnings_dates.empty:
                return 999

            # Find next future earnings date
            now = pd.Timestamp.now(tz="America/New_York")
            future = earnings_dates[earnings_dates.index > now]
            if future.empty:
                return 999

            next_date = future.index[0]
            return (next_date - now).days

        except Exception as e:
            logger.debug("Earnings lookup failed for %s: %s", ticker, e)
            return 0  # Conservative: fail the filter

    def _estimate_roic(self, price: float, iv: float, delta: float = 0.30) -> float:
        """Estimate annualized ROIC for a CSP at given delta.

        Rough approximation: ATM premium ≈ IV * price * sqrt(30/365), then
        scale to 0.30 delta (~70% of ATM), annualize, and express as % of collateral.

        Args:
            price: Stock price.
            iv: Current implied volatility (decimal, e.g. 0.30 for 30%).
            delta: Target delta for the short put.

        Returns:
            Annualized ROIC as percentage (e.g. 18.5 for 18.5%).
        """
        if price <= 0 or iv <= 0:
            return 0.0

        # ATM 30-day premium (Black-Scholes rough: 0.4 * S * σ * √T)
        import math

        atm_premium = 0.4 * price * iv * math.sqrt(30 / 365)

        # Scale to target delta (approximate: delta ≈ 0.30 → ~70% of ATM)
        target_premium = atm_premium * 0.70

        # Collateral required
        collateral = price * 100

        # Annualize: assume 30-day cycle × 12
        annualized = (target_premium * 12) / collateral * 100

        return annualized


# ---------------------------------------------------------------------------
# Normalization helpers
# ---------------------------------------------------------------------------


def _minmax_percentile(values: list[float]) -> list[float]:
    """Min-max normalize to 0-100 percentile scale."""
    if not values:
        return []
    mn, mx = min(values), max(values)
    if mx == mn:
        return [50.0] * len(values)
    return [(v - mn) / (mx - mn) * 100 for v in values]


def _invert_minmax(values: list[float]) -> list[float]:
    """Inverted min-max — lower values get higher scores (for spreads)."""
    if not values:
        return []
    mn, mx = min(values), max(values)
    if mx == mn:
        return [50.0] * len(values)
    return [(mx - v) / (mx - mn) * 100 for v in values]


def _minmax_safe(values: list[float]) -> list[float]:
    """Min-max with safe floor at 0."""
    if not values:
        return []
    scores = _minmax_percentile(values)
    return [max(0.0, min(100.0, s)) for s in scores]
