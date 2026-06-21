"""Shared pytest fixtures for IBKR Wheel Screener."""

from dataclasses import dataclass
from unittest.mock import MagicMock

import pytest


# ---------------------------------------------------------------------------
# Sample data
# ---------------------------------------------------------------------------

@pytest.fixture
def sample_candidates() -> list["Candidate"]:
    """Return 5 realistic Candidate instances for testing."""
    from src.screener import Candidate, SubScores

    return [
        Candidate(
            ticker="AMD",
            display_name="AMD",
            price=62.0,
            iv_rank=52.0,
            atm_spread=0.03,
            opt_volume=485000,
            sma_50=58.0,
            price_to_sma=1.07,
            days_to_earnings=45,
            sector="Technology",
            market_cap=180000000000,
            roic_annualized=18.5,
            vrp=5.2,
            composite_score=82.3,
            sub_scores=SubScores(
                iv_rank=52.0,
                options_liquidity=88.0,
                technical_health=75.0,
                fundamental_quality=85.0,
                roic_potential=80.0,
                vrp_spread=65.0,
            ),
        ),
        Candidate(
            ticker="INTC",
            display_name="INTC",
            price=42.0,
            iv_rank=45.0,
            atm_spread=0.05,
            opt_volume=320000,
            sma_50=44.0,
            price_to_sma=0.95,
            days_to_earnings=35,
            sector="Technology",
            market_cap=150000000000,
            roic_annualized=15.2,
            vrp=3.8,
            composite_score=71.5,
            sub_scores=SubScores(
                iv_rank=45.0,
                options_liquidity=72.0,
                technical_health=55.0,
                fundamental_quality=80.0,
                roic_potential=68.0,
                vrp_spread=52.0,
            ),
        ),
        Candidate(
            ticker="F",
            display_name="FORD",
            price=25.0,
            iv_rank=38.0,
            atm_spread=0.02,
            opt_volume=210000,
            sma_50=23.0,
            price_to_sma=1.09,
            days_to_earnings=50,
            sector="Consumer Cyclical",
            market_cap=100000000000,
            roic_annualized=12.0,
            vrp=2.1,
            composite_score=65.0,
            sub_scores=SubScores(
                iv_rank=38.0,
                options_liquidity=78.0,
                technical_health=82.0,
                fundamental_quality=55.0,
                roic_potential=55.0,
                vrp_spread=30.0,
            ),
        ),
        Candidate(
            ticker="CSCO",
            display_name="CISCO",
            price=48.0,
            iv_rank=35.0,
            atm_spread=0.04,
            opt_volume=180000,
            sma_50=47.0,
            price_to_sma=1.02,
            days_to_earnings=60,
            sector="Technology",
            market_cap=200000000000,
            roic_annualized=10.8,
            vrp=1.5,
            composite_score=58.0,
            sub_scores=SubScores(
                iv_rank=35.0,
                options_liquidity=65.0,
                technical_health=60.0,
                fundamental_quality=82.0,
                roic_potential=45.0,
                vrp_spread=25.0,
            ),
        ),
        Candidate(
            ticker="KO",
            display_name="COCA-COLA",
            price=60.0,
            iv_rank=22.0,
            atm_spread=0.06,
            opt_volume=95000,
            sma_50=61.0,
            price_to_sma=0.98,
            days_to_earnings=15,
            sector="Consumer Defensive",
            market_cap=260000000000,
            roic_annualized=8.0,
            vrp=0.5,
            composite_score=42.0,
            sub_scores=SubScores(
                iv_rank=22.0,
                options_liquidity=40.0,
                technical_health=38.0,
                fundamental_quality=78.0,
                roic_potential=30.0,
                vrp_spread=10.0,
            ),
        ),
    ]


@pytest.fixture
def sample_account_summary() -> dict:
    """Return a realistic account summary dict."""
    return {
        "net_liquidation_value": 50000.0,
        "buying_power": 100000.0,
        "excess_liquidity": 45000.0,
        "total_cash_value": 25000.0,
        "currency": "USD",
    }


@pytest.fixture
def sample_positions() -> list[dict]:
    """Return realistic positions including wheel positions."""
    return [
        {
            "ticker": "AAPL",
            "sec_type": "STK",
            "position": 100,
            "market_price": 185.0,
            "market_value": 18500.0,
            "average_cost": 178.0,
            "unrealized_pnl": 700.0,
            "realized_pnl": 0.0,
            "contract_id": 12345,
        },
        {
            "ticker": "MSFT",
            "sec_type": "OPT",
            "position": -2,
            "market_price": 3.50,
            "market_value": -700.0,
            "average_cost": 4.20,
            "unrealized_pnl": 140.0,
            "realized_pnl": 0.0,
            "contract_id": 67890,
        },
    ]


# ---------------------------------------------------------------------------
# Mock IBKR Client
# ---------------------------------------------------------------------------

@pytest.fixture
def mock_ib_client() -> MagicMock:
    """Return a mocked IBKRClient with configured return values."""
    mock = MagicMock()
    mock.is_connected.return_value = True
    mock.connection_error_message.return_value = None
    mock.connect.return_value = True

    # Scanner results
    from src.ibkr_client import ScannerData

    mock.run_all_scanners.return_value = [
        ScannerData(ticker="AMD", display_name="AMD", contract_id=1, price=62.0, opt_volume=485000, market_cap=180e9),
        ScannerData(ticker="INTC", display_name="INTC", contract_id=2, price=42.0, opt_volume=320000, market_cap=150e9),
        ScannerData(ticker="F", display_name="FORD", contract_id=3, price=25.0, opt_volume=210000, market_cap=100e9),
        ScannerData(ticker="CSCO", display_name="CISCO", contract_id=4, price=48.0, opt_volume=180000, market_cap=200e9),
        ScannerData(ticker="KO", display_name="COCA-COLA", contract_id=5, price=60.0, opt_volume=95000, market_cap=260e9),
    ]

    # Option chain snapshot
    from src.ibkr_client import OptionChainSnapshot

    def mock_chain(tickers):
        snapshots = []
        data = {
            "AMD": OptionChainSnapshot(ticker="AMD", underlying_price=62.0, atm_iv=30.0),
            "INTC": OptionChainSnapshot(ticker="INTC", underlying_price=42.0, atm_iv=28.0),
            "F": OptionChainSnapshot(ticker="F", underlying_price=25.0, atm_iv=32.0),
            "CSCO": OptionChainSnapshot(ticker="CSCO", underlying_price=48.0, atm_iv=24.0),
            "KO": OptionChainSnapshot(ticker="KO", underlying_price=60.0, atm_iv=18.0),
        }
        for t in tickers:
            if t in data:
                snapshots.append(data[t])
        return snapshots

    mock.get_option_chain_snapshot.side_effect = mock_chain

    # Historical data
    import pandas as pd
    import numpy as np
    from datetime import datetime, timedelta

    def mock_ohlcv(ticker, duration="60 D", bar_size="1 day"):
        dates = [datetime.now() - timedelta(days=i) for i in range(60, 0, -1)]
        price = {"AMD": 62, "INTC": 42, "F": 25, "CSCO": 48, "KO": 60}.get(ticker, 50)
        rng = np.random.default_rng(hash(ticker) % 100000)
        closes = price + rng.normal(0, price * 0.02, 60).cumsum() * 0.1
        closes[-1] = price  # Anchor last close to current price
        return pd.DataFrame({
            "date": dates,
            "open": closes * 0.99,
            "high": closes * 1.01,
            "low": closes * 0.98,
            "close": closes,
            "volume": [1000000] * 60,
        })
    mock.get_historical_ohlcv.side_effect = mock_ohlcv

    # IV range
    def mock_iv_range(ticker):
        return {
            "AMD": (20.0, 50.0),
            "INTC": (18.0, 48.0),
            "F": (20.0, 55.0),
            "CSCO": (18.0, 40.0),
            "KO": (14.0, 30.0),
        }.get(ticker, (15.0, 40.0))
    mock.get_52w_iv_range.side_effect = mock_iv_range

    # Account
    mock.get_account_summary.return_value = {
        "net_liquidation_value": 50000.0,
        "buying_power": 100000.0,
        "excess_liquidity": 45000.0,
        "total_cash_value": 25000.0,
        "currency": "USD",
    }

    mock.get_positions.return_value = [
        {
            "ticker": "AAPL",
            "sec_type": "STK",
            "position": 100,
            "market_price": 185.0,
            "market_value": 18500.0,
            "average_cost": 178.0,
            "unrealized_pnl": 700.0,
            "realized_pnl": 0.0,
            "contract_id": 12345,
        },
    ]

    return mock
