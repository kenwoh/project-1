"""Tests for capacity calculation and position classification."""

import pytest

from src.capacity import (
    AccountSnapshot,
    CapacityCalculator,
    CapacityResult,
    classify_position,
)


class TestCapacityCalculator:
    """CapacityCalculator should correctly flag candidates against limits."""

    @pytest.fixture
    def calc(self) -> CapacityCalculator:
        """Calculator with $50k NLV, $10k deployed, no positions."""
        snapshot = AccountSnapshot(
            net_liquidation_value=50000.0,
            buying_power=100000.0,
            excess_liquidity=45000.0,
            deployed_capital=10000.0,
        )
        return CapacityCalculator(snapshot)

    @pytest.fixture
    def calc_with_positions(self) -> CapacityCalculator:
        """Calculator with an existing AAPL position."""
        snapshot = AccountSnapshot(
            net_liquidation_value=50000.0,
            buying_power=100000.0,
            positions=[
                {"ticker": "AAPL", "sec_type": "STK", "market_value": 18500.0},
            ],
            deployed_capital=18500.0,
        )
        return CapacityCalculator(snapshot)

    def test_fits(self, calc):
        """Candidate within all limits should show 'fits'."""
        # $22 stock × 100 = $2,200 CSP, within $2,500 per-position and $25k total
        result = calc.assess("F", 22.0)
        assert result.label == CapacityResult.FITS

    def test_no_capacity_per_position_limit(self):
        """Candidate exceeding per-position limit should show 'no capacity'."""
        # With 5% per-position limit on $50k = $2,500, a $60 stock needs $6,000
        snapshot = AccountSnapshot(
            net_liquidation_value=50000.0,
            deployed_capital=0,
        )
        calc = CapacityCalculator(snapshot)
        result = calc.assess("BIG", 60.0)  # $6,000 > $2,500
        assert result.label == CapacityResult.NO_CAPACITY

    def test_no_capacity_total_deployment(self, calc):
        """Candidate pushing total over limit should show 'no capacity'."""
        # Already $20k deployed, $50k * 50% = $25k limit
        # $62 stock * 100 = $6,200 → $20k + $6.2k = $26.2k > $25k
        result = calc.assess("AMD", 62.0)  # $6,200
        assert result.label == CapacityResult.NO_CAPACITY

    def test_position_exists(self, calc_with_positions):
        """Existing position for ticker should show 'position exists'."""
        result = calc_with_positions.assess("AAPL", 185.0)
        assert result.label == CapacityResult.POSITION_EXISTS

    def test_from_ibkr_data(self, sample_account_summary, sample_positions):
        """Factory method should build calculator from IBKR data."""
        calc = CapacityCalculator.from_ibkr_data(sample_account_summary, sample_positions)
        result = calc.assess("AMD", 62.0)
        assert result is not None
        # AAPL already exists
        aapl = calc.assess("AAPL", 185.0)
        assert aapl.label == CapacityResult.POSITION_EXISTS

    def test_from_ibkr_data_none(self):
        """None account data should produce graceful calculator."""
        calc = CapacityCalculator.from_ibkr_data(None, None)
        result = calc.assess("AMD", 62.0)
        # Should default to "fits" when account unavailable
        assert result.label == CapacityResult.FITS

    def test_available_capacity(self):
        """Available capacity should reflect limits."""
        snapshot = AccountSnapshot(
            net_liquidation_value=100000.0,
            deployed_capital=30000.0,
        )
        # 50% of 100k = 50k total, 30k deployed → 20k available
        assert snapshot.available_capacity == 20000.0

    def test_per_position_limit_default(self):
        """Per-position limit should be 5% of NLV."""
        snapshot = AccountSnapshot(net_liquidation_value=100000.0)
        assert snapshot.per_position_limit == 5000.0

    def test_total_deployment_limit_default(self):
        """Total deployment limit should be 50% of NLV."""
        snapshot = AccountSnapshot(net_liquidation_value=100000.0)
        assert snapshot.total_deployment_limit == 50000.0


class TestPositionClassification:
    """Position type classification for dashboard display."""

    def test_stock_long(self):
        pos = {"sec_type": "STK", "position": 100}
        assert classify_position(pos) == "Shares"

    def test_option_short(self):
        pos = {"sec_type": "OPT", "position": -2}
        assert classify_position(pos) == "Short Option"

    def test_option_long(self):
        pos = {"sec_type": "OPT", "position": 5}
        assert classify_position(pos) == "Long Option"

    def test_other(self):
        pos = {"sec_type": "FUT", "position": 1}
        assert classify_position(pos) == "Other"
