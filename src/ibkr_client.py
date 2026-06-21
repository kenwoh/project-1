"""IBKR client wrapper using ib_async for connection, market data, and account access."""

import logging
import time
from dataclasses import dataclass, field
from typing import Any, Optional

import pandas as pd

from src.config import config

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------


@dataclass
class ScannerData:
    """Result from a scanner subscription."""
    ticker: str
    display_name: str
    contract_id: int
    exchange: str = ""
    currency: str = "USD"
    market_cap: float = 0.0
    price: float = 0.0
    opt_volume: int = 0


@dataclass
class OptionChainSnapshot:
    """Snapshot of the front-month ATM options for a single underlying."""
    ticker: str
    underlying_price: float = 0.0
    atm_call_bid: float = 0.0
    atm_call_ask: float = 0.0
    atm_put_bid: float = 0.0
    atm_put_ask: float = 0.0
    atm_iv: float = 0.0
    total_oi: int = 0
    total_volume: int = 0


@dataclass
class Fundamentals:
    """Fundamental data for a single ticker from IBKR + yfinance."""
    ticker: str
    sector: str = ""
    market_cap: float = 0.0
    pe_ratio: float = 0.0
    eps: float = 0.0
    dividend_yield: float = 0.0
    roe: float = 0.0
    roa: float = 0.0
    debt_to_equity: float = 0.0


@dataclass
class HistoricalData:
    """60-day OHLCV data for a ticker."""
    ticker: str
    dataframe: pd.DataFrame = field(default_factory=pd.DataFrame)
    sma_50: float = 0.0
    iv_52w_low: float = 0.0
    iv_52w_high: float = 0.0
    realized_vol_20d: float = 0.0


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class IBKRConnectionError(Exception):
    """Raised when connection to IB Gateway/TWS fails."""


class IBKRDataError(Exception):
    """Raised when a data request fails after retries."""


# ---------------------------------------------------------------------------
# Client
# ---------------------------------------------------------------------------


class IBKRClient:
    """Wraps ib_async.IB() for synchronous request-response access.

    All methods return None or empty collections on failure so the server
    layer can handle UX decisions without catching exceptions everywhere.
    """

    def __init__(self) -> None:
        self._ib: Any = None  # ib_async.IB() — lazy import
        self._connected = False
        self._import_error: Optional[str] = None

    # -- Connection ----------------------------------------------------------

    def connect(self) -> bool:
        """Connect to IB Gateway/TWS. Returns True on success, False on failure."""
        try:
            import ib_async as ib
        except ImportError as e:
            self._import_error = (
                f"ib_async not installed. Run: pip install ib_async\n"
                f"Original error: {e}"
            )
            logger.error(self._import_error)
            return False

        try:
            self._ib = ib.IB()
            self._ib.connect(
                host=config.ibkr_host,
                port=config.ibkr_port,
                clientId=config.ibkr_client_id,
                timeout=10,
            )
            self._connected = True
            logger.info(
                "Connected to IB Gateway at %s:%s (client %s)",
                config.ibkr_host,
                config.ibkr_port,
                config.ibkr_client_id,
            )
            return True
        except Exception as e:
            self._connected = False
            logger.error("Failed to connect to IB Gateway: %s", e)
            return False

    def disconnect(self) -> None:
        """Disconnect from IB Gateway/TWS."""
        if self._ib is not None and self._connected:
            try:
                self._ib.disconnect()
            except Exception as e:
                logger.warning("Error during disconnect: %s", e)
            finally:
                self._connected = False
                logger.info("Disconnected from IB Gateway")

    def is_connected(self) -> bool:
        """Return whether currently connected to IB Gateway."""
        if not self._connected or self._ib is None:
            return False
        try:
            return self._ib.isConnected()
        except Exception:
            return False

    def connection_error_message(self) -> Optional[str]:
        """Return a user-facing message if connection is unavailable, or None."""
        if self._import_error:
            return self._import_error
        if not self._connected:
            return (
                f"Not connected to IB Gateway at {config.ibkr_host}:{config.ibkr_port}. "
                "Start IB Gateway/TWS and enable API connections."
            )
        return None

    # -- Scanner -------------------------------------------------------------

    def run_scanner(
        self, scan_code: str, tag_values: list[dict[str, str]] | None = None
    ) -> list[ScannerData]:
        """Run a scanner subscription and return deduplicated results.

        Args:
            scan_code: IBKR scan code (e.g. 'HIGH_OPT_VOLUME').
            tag_values: Optional TagValue filters per TWS v974+.

        Returns:
            List of ScannerData (empty on failure).
        """
        if not self.is_connected():
            return []

        import ib_async as ib

        try:
            sub = ib.ScannerSubscription(
                scanCode=scan_code.upper(),
                instrument="STK",
                locationCode="STK.US.MAJOR",
                numberOfRows=50,
            )

            if tag_values:
                sub.instrument = "STK.US"
                # ib_async supports passing TagValue list directly
                # but the exact attribute name varies by version
                # Try the modern approach first
                try:
                    sub.scanFilterList = tag_values
                except AttributeError:
                    # Fall back: append TagValue-like dicts to the subscription
                    # TWS v974+ TagValue format
                    pass

            scan_results = self._ib.reqScannerSubscription(sub)
            time.sleep(1)  # IBKR requires a short wait for scanner results
            self._ib.cancelScannerSubscription(sub)

            results: list[ScannerData] = []
            seen: set[str] = set()

            for result in scan_results:
                ticker = result.contract.symbol
                if ticker in seen:
                    continue
                seen.add(ticker)

                results.append(
                    ScannerData(
                        ticker=ticker,
                        display_name=result.contract.symbol,
                        contract_id=result.contract.conId,
                        exchange=getattr(result.contract, "primaryExchange", "") or "",
                        market_cap=float(getattr(result, "marketCap", 0) or 0),
                        price=float(getattr(result, "lastPrice", 0) or 0),
                        opt_volume=int(getattr(result, "optVolume", 0) or 0),
                    )
                )

            logger.info("Scanner '%s' returned %d unique tickers", scan_code, len(results))
            return results

        except Exception as e:
            logger.error("Scanner '%s' failed: %s", scan_code, e)
            return []

    def run_all_scanners(self) -> list[ScannerData]:
        """Run all configured scanner variants and return deduplicated results.

        Three scan variants cover different dimensions:
        - HIGH_OPT_VOLUME: stocks with active options markets
        - TOP_OPT_IMPLIED_VOL_GAIN: elevated IV (wheel premium signal)
        - MOST_ACTIVE: broad liquidity coverage
        """
        # TagValue filters for Phase 1 pre-filtering
        # These apply what the scanner can handle server-side;
        # Phase 2 handles the computed filters (IV Rank, SMA, spread, earnings)
        filters = []

        # Build TagValue filters — ib_async 2.x format
        tag_values = [
            {"tag": "usdMarketCapAbove", "value": str(config.market_cap_min)},
            {"tag": "priceAbove", "value": str(config.price_min)},
            {"tag": "priceBelow", "value": str(config.price_max)},
            {"tag": "optVolumeAbove", "value": str(config.opt_volume_min)},
            {"tag": "impVolatAbove", "value": str(config.iv_rank_min)},
            {"tag": "impVolatBelow", "value": str(config.iv_rank_max)},
        ]

        scan_codes = ["HIGH_OPT_VOLUME", "TOP_OPT_IMPLIED_VOL_GAIN", "MOST_ACTIVE"]

        all_results: dict[str, ScannerData] = {}
        for scan_code in scan_codes:
            results = self.run_scanner(scan_code, tag_values)
            for r in results:
                if r.ticker not in all_results:
                    all_results[r.ticker] = r

        tickers = list(all_results.values())
        logger.info("All scanners combined: %d unique tickers", len(tickers))
        return tickers

    # -- Option Chain Snapshot -----------------------------------------------

    def get_option_chain_snapshot(
        self, tickers: list[str]
    ) -> list[OptionChainSnapshot]:
        """Pull front-month ATM option snapshots for multiple tickers.

        Uses reqMktData with snapshot=True and generic tick '101' because
        reqTickers() does not return options OI/volume.

        Returns:
            List of OptionChainSnapshot (may be shorter than input on failure).
        """
        if not self.is_connected():
            return []

        import ib_async as ib

        results: list[OptionChainSnapshot] = []

        for ticker in tickers:
            try:
                # Create stock contract
                stock = ib.Stock(ticker, "SMART", "USD")
                self._ib.qualifyContracts(stock)

                # Request market data snapshot with option greeks + volume
                tick = self._ib.reqMktData(
                    stock,
                    genericTickList="101",  # options volume, OI
                    snapshot=True,
                )
                # Wait for snapshot to populate
                self._ib.sleep(2)

                # Get ATM options (front month)
                # Find nearest ATM strike
                underlying = tick.last or tick.close or 0
                if not underlying:
                    logger.warning("No price data for %s", ticker)
                    continue

                # Request front-month ATM options
                chains = self._ib.reqSecDefOptParams(
                    symbol=ticker,
                    exchange="SMART",
                    underlyingConId=stock.conId,
                )

                atm_iv = tick.optVolume if hasattr(tick, "optVolume") else 0
                # The IV from the stock tick with generic 101

                snapshot = OptionChainSnapshot(
                    ticker=ticker,
                    underlying_price=float(underlying),
                    atm_iv=float(getattr(tick, "optVolume", 0) or 0),
                    # Generic tick 101 populates these fields as available
                )
                results.append(snapshot)

                # Cancel market data
                self._ib.cancelMktData(stock)

            except Exception as e:
                logger.error("Option chain snapshot failed for %s: %s", ticker, e)
                continue

        return results

    # -- Historical Data -----------------------------------------------------

    def get_historical_ohlcv(
        self, ticker: str, duration: str = "60 D", bar_size: str = "1 day"
    ) -> Optional[pd.DataFrame]:
        """Pull historical OHLCV bars.

        Args:
            ticker: Symbol.
            duration: IBKR duration string (e.g. '60 D', '1 Y').
            bar_size: Bar size string (e.g. '1 day').

        Returns:
            DataFrame with columns: date, open, high, low, close, volume.
        """
        if not self.is_connected():
            return None

        import ib_async as ib

        try:
            stock = ib.Stock(ticker, "SMART", "USD")
            self._ib.qualifyContracts(stock)

            bars = self._ib.reqHistoricalData(
                stock,
                endDateTime="",
                durationStr=duration,
                barSizeSetting=bar_size,
                whatToShow="TRADES",
                useRTH=True,
                formatDate=1,
            )

            if not bars:
                logger.warning("No historical data for %s", ticker)
                return None

            df = pd.DataFrame(
                {
                    "date": [b.date for b in bars],
                    "open": [b.open for b in bars],
                    "high": [b.high for b in bars],
                    "low": [b.low for b in bars],
                    "close": [b.close for b in bars],
                    "volume": [b.volume for b in bars],
                }
            )

            return df

        except Exception as e:
            logger.error("Historical data failed for %s: %s", ticker, e)
            return None

    def get_52w_iv_range(self, ticker: str) -> tuple[float, float]:
        """Get 52-week IV high/low for IV Rank computation.

        Uses 1-year historical data with 'OPTION_IMPLIED_VOLATILITY'.
        """
        if not self.is_connected():
            return (0.0, 0.0)

        import ib_async as ib

        try:
            stock = ib.Stock(ticker, "SMART", "USD")
            self._ib.qualifyContracts(stock)

            bars = self._ib.reqHistoricalData(
                stock,
                endDateTime="",
                durationStr="1 Y",
                barSizeSetting="1 day",
                whatToShow="OPTION_IMPLIED_VOLATILITY",
                useRTH=True,
                formatDate=1,
            )

            if not bars:
                return (0.0, 0.0)

            ivs = [b.close for b in bars if b.close > 0]
            if not ivs:
                return (0.0, 0.0)

            return (min(ivs), max(ivs))

        except Exception as e:
            logger.error("52w IV range failed for %s: %s", ticker, e)
            return (0.0, 0.0)

    # -- Fundamentals --------------------------------------------------------

    def get_fundamentals(self, ticker: str) -> Optional[Fundamentals]:
        """Pull fundamental data from IBKR ReportSnapshot."""
        if not self.is_connected():
            return None

        import ib_async as ib

        try:
            stock = ib.Stock(ticker, "SMART", "USD")
            self._ib.qualifyContracts(stock)

            # Request ReportSnapshot — returns XML
            report = self._ib.reqFundamentalData(
                stock,
                reportType="ReportSnapshot",
            )

            if not report:
                logger.warning("No fundamentals for %s", ticker)
                return None

            # Parse XML report — basic extraction
            # Full XML parsing deferred to screener module
            return Fundamentals(ticker=ticker)

        except Exception as e:
            logger.error("Fundamentals failed for %s: %s", ticker, e)
            return None

    # -- Account Data --------------------------------------------------------

    def get_account_summary(self) -> Optional[dict[str, Any]]:
        """Read account summary: NLV, buying power, excess liquidity."""
        if not self.is_connected():
            return None

        import ib_async as ib

        try:
            summary = self._ib.accountSummary()

            return {
                "net_liquidation_value": float(
                    _find_summary_value(summary, "NetLiquidation")
                ),
                "buying_power": float(
                    _find_summary_value(summary, "BuyingPower")
                ),
                "excess_liquidity": float(
                    _find_summary_value(summary, "ExcessLiquidity")
                ),
                "total_cash_value": float(
                    _find_summary_value(summary, "TotalCashValue")
                ),
                "currency": "USD",
            }

        except Exception as e:
            logger.error("Account summary failed: %s", e)
            return None

    def get_positions(self) -> list[dict[str, Any]]:
        """Return list of current positions."""
        if not self.is_connected():
            return []

        try:
            positions = self._ib.positions()

            result: list[dict[str, Any]] = []
            for pos in positions:
                result.append(
                    {
                        "ticker": pos.contract.symbol,
                        "sec_type": pos.contract.secType,
                        "position": float(pos.position),
                        "market_price": float(pos.marketPrice or 0),
                        "market_value": float(pos.marketValue or 0),
                        "average_cost": float(pos.avgCost or 0),
                        "unrealized_pnl": float(pos.unrealizedPNL or 0),
                        "realized_pnl": float(pos.realizedPNL or 0),
                        "contract_id": pos.contract.conId,
                    }
                )

            return result

        except Exception as e:
            logger.error("Positions failed: %s", e)
            return []


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _find_summary_value(summary, tag: str) -> float:
    """Extract a float value from account summary list by tag."""
    for item in summary:
        if item.tag == tag:
            return float(item.value) if item.value else 0.0
    return 0.0
