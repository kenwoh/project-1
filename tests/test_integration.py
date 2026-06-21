"""Integration tests requiring IB Gateway connection to a paper account.

Run with: IBKR_INTEGRATION_TESTS=1 pytest tests/test_integration.py -v
Skip with:  pytest tests/ -m "not integration" (default)
"""

import os

import pytest


# Skip all integration tests unless explicitly enabled
pytestmark = pytest.mark.integration

_skip_reason = (
    "IBKR Integration tests require: "
    "1) IB Gateway running on configured port, "
    "2) Paper account logged in, "
    "3) IBKR_INTEGRATION_TESTS=1 environment variable set"
)


def _integration_enabled() -> bool:
    """Check if integration tests should run."""
    return os.getenv("IBKR_INTEGRATION_TESTS") == "1"


def _require_gateway(func):
    """Decorator: skip if integration not enabled."""
    return pytest.mark.skipif(
        not _integration_enabled(),
        reason=_skip_reason,
    )(func)


# ---------------------------------------------------------------------------
# Connection tests
# ---------------------------------------------------------------------------


class TestIBKRConnection:
    """Verify connection to IB Gateway."""

    @_require_gateway
    def test_connect_and_disconnect(self):
        """Should connect to Gateway and report connected status."""
        from src.ibkr_client import IBKRClient

        client = IBKRClient()
        connected = client.connect()
        assert connected is True
        assert client.is_connected() is True
        client.disconnect()
        assert client.is_connected() is False

    @_require_gateway
    def test_connection_error_message(self):
        """Should return None error when connected."""
        from src.ibkr_client import IBKRClient

        client = IBKRClient()
        client.connect()
        assert client.connection_error_message() is None
        client.disconnect()


# ---------------------------------------------------------------------------
# Scanner tests
# ---------------------------------------------------------------------------


class TestScanner:
    """Verify scanner subscriptions return real data."""

    @_require_gateway
    def test_single_scan(self):
        """Should return results for HIGH_OPT_VOLUME scan."""
        from src.ibkr_client import IBKRClient

        client = IBKRClient()
        client.connect()
        results = client.run_scanner("HIGH_OPT_VOLUME")
        assert isinstance(results, list)
        if results:
            r = results[0]
            assert r.ticker
            assert r.price > 0
        client.disconnect()

    @_require_gateway
    def test_all_scanners(self):
        """Combined scan should deduplicate across variants."""
        from src.ibkr_client import IBKRClient

        client = IBKRClient()
        client.connect()
        results = client.run_all_scanners()
        assert isinstance(results, list)
        # Verify no duplicates
        tickers = [r.ticker for r in results]
        assert len(tickers) == len(set(tickers))
        client.disconnect()


# ---------------------------------------------------------------------------
# Account data tests
# ---------------------------------------------------------------------------


class TestAccountData:
    """Verify account data retrieval."""

    @_require_gateway
    def test_account_summary(self):
        """Should return NLV and buying power."""
        from src.ibkr_client import IBKRClient

        client = IBKRClient()
        client.connect()
        summary = client.get_account_summary()
        assert summary is not None
        assert "net_liquidation_value" in summary
        assert summary["net_liquidation_value"] > 0
        assert "buying_power" in summary
        client.disconnect()

    @_require_gateway
    def test_positions(self):
        """Should return positions list (possibly empty)."""
        from src.ibkr_client import IBKRClient

        client = IBKRClient()
        client.connect()
        positions = client.get_positions()
        assert isinstance(positions, list)
        for pos in positions:
            assert "ticker" in pos
            assert "market_value" in pos
        client.disconnect()


# ---------------------------------------------------------------------------
# Historical data tests
# ---------------------------------------------------------------------------


class TestHistoricalData:
    """Verify historical data retrieval."""

    @_require_gateway
    def test_ohlcv(self):
        """Should return OHLCV DataFrame for a known ticker."""
        from src.ibkr_client import IBKRClient

        client = IBKRClient()
        client.connect()
        df = client.get_historical_ohlcv("AAPL", duration="30 D")
        assert df is not None
        assert len(df) > 0
        assert "close" in df.columns
        client.disconnect()

    @_require_gateway
    def test_52w_iv_range(self):
        """Should return IV high/low for a known ticker."""
        from src.ibkr_client import IBKRClient

        client = IBKRClient()
        client.connect()
        low, high = client.get_52w_iv_range("AAPL")
        if low > 0 and high > 0:
            assert high >= low
        client.disconnect()
