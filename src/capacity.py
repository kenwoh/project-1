"""Account capacity calculation and position tracking.

Determines whether each candidate fits within account risk limits, flagging
candidates as "fits", "no capacity", or "position exists" for the dashboard.
"""

import logging
from dataclasses import dataclass, field
from typing import Any, Optional

from src.config import config

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------


@dataclass
class CapacityResult:
    """Per-candidate capacity assessment."""
    ticker: str
    label: str  # "fits", "no capacity", "position exists"
    reason: str = ""

    # The "fits" label
    FITS: str = "fits"  # noqa: F841
    NO_CAPACITY: str = "no capacity"  # noqa: F841
    POSITION_EXISTS: str = "position exists"  # noqa: F841


@dataclass
class AccountSnapshot:
    """Snapshot of account state for capacity calculation."""
    net_liquidation_value: float = 0.0
    buying_power: float = 0.0
    excess_liquidity: float = 0.0
    total_cash_value: float = 0.0
    positions: list[dict[str, Any]] = field(default_factory=list)
    deployed_capital: float = 0.0

    @property
    def per_position_limit(self) -> float:
        """Maximum capital allocated to any single position."""
        return self.net_liquidation_value * config.per_position_risk_pct

    @property
    def total_deployment_limit(self) -> float:
        """Maximum total capital deployed across all positions."""
        return self.net_liquidation_value * config.total_deployment_pct

    @property
    def available_capacity(self) -> float:
        """Remaining capacity under the total deployment limit."""
        return max(0.0, self.total_deployment_limit - self.deployed_capital)


# ---------------------------------------------------------------------------
# Calculator
# ---------------------------------------------------------------------------


class CapacityCalculator:
    """Calculates per-candidate capacity against account risk limits."""

    def __init__(self, account_snapshot: Optional[AccountSnapshot] = None) -> None:
        self._account = account_snapshot or AccountSnapshot()
        self._position_tickers: set[str] = set()

        if self._account.positions:
            for pos in self._account.positions:
                ticker = pos.get("ticker", "")
                if ticker:
                    self._position_tickers.add(ticker)

    @classmethod
    def from_ibkr_data(
        cls,
        account_summary: Optional[dict[str, Any]],
        positions: Optional[list[dict[str, Any]]],
    ) -> "CapacityCalculator":
        """Build calculator from raw IBKR account data."""
        if account_summary is None:
            return cls(None)

        nlv = account_summary.get("net_liquidation_value", 0.0)
        positions = positions or []

        # Estimate deployed capital: sum of absolute position market values
        deployed = sum(
            abs(p.get("market_value", 0.0)) for p in positions
        )

        snapshot = AccountSnapshot(
            net_liquidation_value=nlv,
            buying_power=account_summary.get("buying_power", 0.0),
            excess_liquidity=account_summary.get("excess_liquidity", 0.0),
            total_cash_value=account_summary.get("total_cash_value", 0.0),
            positions=list(positions),
            deployed_capital=deployed,
        )

        return cls(snapshot)

    def assess(self, ticker: str, price: float) -> CapacityResult:
        """Assess whether a candidate fits within account risk limits.

        A cash-secured put at the current price requires ~price * 100 in collateral.

        Args:
            ticker: Symbol.
            price: Current stock price.

        Returns:
            CapacityResult with label and reason.
        """
        # Position already exists for this ticker
        if ticker in self._position_tickers:
            return CapacityResult(
                ticker=ticker,
                label=CapacityResult.POSITION_EXISTS,
                reason=f"Existing position for {ticker}",
            )

        # Account unavailable — can't assess
        if self._account.net_liquidation_value <= 0:
            return CapacityResult(
                ticker=ticker,
                label=CapacityResult.FITS,  # Optimistic: assume fits
                reason="Account data unavailable",
            )

        csp_collateral = price * 100  # One CSP contract

        # Per-position limit check
        if csp_collateral > self._account.per_position_limit:
            return CapacityResult(
                ticker=ticker,
                label=CapacityResult.NO_CAPACITY,
                reason=(
                    f"CSP collateral ${csp_collateral:,.0f} exceeds "
                    f"per-position limit ${self._account.per_position_limit:,.0f} "
                    f"({config.per_position_risk_pct:.0%} of NLV)"
                ),
            )

        # Total deployment limit check
        new_total = self._account.deployed_capital + csp_collateral
        if new_total > self._account.total_deployment_limit:
            return CapacityResult(
                ticker=ticker,
                label=CapacityResult.NO_CAPACITY,
                reason=(
                    f"Adding ${csp_collateral:,.0f} → total ${new_total:,.0f} exceeds "
                    f"deployment limit ${self._account.total_deployment_limit:,.0f}"
                ),
            )

        return CapacityResult(
            ticker=ticker,
            label=CapacityResult.FITS,
            reason=f"CSP ${csp_collateral:,.0f} within limits",
        )


# ---------------------------------------------------------------------------
# Position classification (for dashboard display)
# ---------------------------------------------------------------------------


def classify_position(position: dict[str, Any]) -> str:
    """Classify a position for the wheel strategy section.

    Returns one of: 'Short Put', 'Covered Call', 'Shares', 'Other'.
    """
    sec_type = position.get("sec_type", "")
    pos_qty = position.get("position", 0)

    if sec_type == "OPT":
        # Options: negative quantity = short
        if pos_qty < 0:
            # Could be a short put or short call
            # Without contract details, label generically
            return "Short Option"
        return "Long Option"
    elif sec_type == "STK":
        if pos_qty > 0:
            return "Shares"
        return "Short Shares"

    return "Other"
