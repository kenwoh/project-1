"""Configuration loader from .env file with defaults and validation."""

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv

# Repo root is two levels up from this file
REPO_ROOT = Path(__file__).resolve().parent.parent
ENV_PATH = REPO_ROOT / ".env"


def _load_dotenv() -> None:
    """Load .env from repo root. No-op if file is missing (config uses defaults)."""
    if ENV_PATH.exists():
        load_dotenv(ENV_PATH)
    # Warn but don't crash — first-run before .env copy will hit this
    # and the start.bat handles copying .env.example


_load_dotenv()


def _float_list(raw: str, default: list[float]) -> list[float]:
    """Parse a comma-separated string into a list of floats, or return default."""
    if not raw:
        return default
    try:
        return [float(x.strip()) for x in raw.split(",")]
    except ValueError:
        return default


@dataclass
class Config:
    """Application configuration loaded from .env with defaults.

    All tunable parameters live here so no values are hardcoded in application code.
    """

    # --- IBKR Connection ---
    ibkr_host: str = field(
        default_factory=lambda: os.getenv("IBKR_HOST", "127.0.0.1")
    )
    ibkr_port: int = field(
        default_factory=lambda: int(os.getenv("IBKR_PORT", "4002"))
    )
    ibkr_client_id: int = field(
        default_factory=lambda: int(os.getenv("IBKR_CLIENT_ID", "1"))
    )

    # --- Scheduling ---
    morning_refresh_time: str = field(
        default_factory=lambda: os.getenv("MORNING_REFRESH_TIME", "08:55")
    )
    schedule_run_on_start: bool = field(
        default_factory=lambda: os.getenv("SCHEDULE_RUN_ON_START", "true").lower() == "true"
    )

    # --- Filter Thresholds ---
    market_cap_min: int = field(
        default_factory=lambda: int(os.getenv("MARKET_CAP_MIN", "10000000000"))
    )
    price_min: float = field(
        default_factory=lambda: float(os.getenv("PRICE_MIN", "15"))
    )
    price_max: float = field(
        default_factory=lambda: float(os.getenv("PRICE_MAX", "75"))
    )
    opt_volume_min: int = field(
        default_factory=lambda: int(os.getenv("OPT_VOLUME_MIN", "5000"))
    )
    atm_spread_max: float = field(
        default_factory=lambda: float(os.getenv("ATM_SPREAD_MAX", "0.10"))
    )
    iv_rank_min: int = field(
        default_factory=lambda: int(os.getenv("IV_RANK_MIN", "30"))
    )
    iv_rank_max: int = field(
        default_factory=lambda: int(os.getenv("IV_RANK_MAX", "70"))
    )
    earnings_days_min: int = field(
        default_factory=lambda: int(os.getenv("EARNINGS_DAYS_MIN", "21"))
    )

    # --- Score Weights ---
    score_weights: list[float] = field(
        default_factory=lambda: _float_list(
            os.getenv("SCORE_WEIGHTS", "0.25,0.20,0.20,0.15,0.15,0.05"),
            [0.25, 0.20, 0.20, 0.15, 0.15, 0.05],
        )
    )

    # --- Account Risk Limits ---
    per_position_risk_pct: float = field(
        default_factory=lambda: float(os.getenv("PER_POSITION_RISK_PCT", "0.05"))
    )
    total_deployment_pct: float = field(
        default_factory=lambda: float(os.getenv("TOTAL_DEPLOYMENT_PCT", "0.50"))
    )

    # --- Data Source ---
    fundamental_source: str = field(
        default_factory=lambda: os.getenv("FUNDAMENTAL_SOURCE", "yfinance")
    )

    # --- Server ---
    flask_host: str = field(
        default_factory=lambda: os.getenv("FLASK_HOST", "127.0.0.1")
    )
    flask_port: int = field(
        default_factory=lambda: int(os.getenv("FLASK_PORT", "5000"))
    )
    stale_threshold_minutes: int = field(
        default_factory=lambda: int(os.getenv("STALE_THRESHOLD_MINUTES", "120"))
    )
    flask_debug: bool = field(
        default_factory=lambda: os.getenv("FLASK_DEBUG", "false").lower() == "true"
    )

    # --- Paths ---
    cache_dir: Path = field(
        default_factory=lambda: REPO_ROOT / "cache"
    )
    yfinance_cache_dir: Path = field(
        default_factory=lambda: REPO_ROOT / "cache" / "yfinance"
    )
    state_cache_path: Path = field(
        default_factory=lambda: REPO_ROOT / "last_state.json"
    )

    def validate(self) -> list[str]:
        """Validate required configuration. Returns a list of error messages (empty = valid)."""
        errors: list[str] = []

        if self.ibkr_port <= 0 or self.ibkr_port > 65535:
            errors.append(f"IBKR_PORT must be 1-65535, got {self.ibkr_port}")

        weight_sum = sum(self.score_weights)
        if abs(weight_sum - 1.0) > 0.001:
            errors.append(
                f"SCORE_WEIGHTS must sum to 1.0, got {weight_sum:.3f} "
                f"({self.score_weights})"
            )

        if self.per_position_risk_pct <= 0 or self.per_position_risk_pct > 1:
            errors.append(
                f"PER_POSITION_RISK_PCT must be 0-1, got {self.per_position_risk_pct}"
            )

        if self.total_deployment_pct <= 0 or self.total_deployment_pct > 1:
            errors.append(
                f"TOTAL_DEPLOYMENT_PCT must be 0-1, got {self.total_deployment_pct}"
            )

        if self.price_min >= self.price_max:
            errors.append(
                f"PRICE_MIN ({self.price_min}) must be less than PRICE_MAX ({self.price_max})"
            )

        if self.iv_rank_min >= self.iv_rank_max:
            errors.append(
                f"IV_RANK_MIN ({self.iv_rank_min}) must be less than IV_RANK_MAX ({self.iv_rank_max})"
            )

        if len(self.score_weights) != 6:
            errors.append(
                f"SCORE_WEIGHTS must have exactly 6 values, got {len(self.score_weights)}"
            )

        return errors


# Singleton instance — import this throughout the app
config = Config()
