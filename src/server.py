"""Flask application factory, routes, SSE, scheduler, and concurrency control."""

import json
import logging
import os
import queue
import threading
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from flask import Flask, Response, jsonify, render_template, request

from src.capacity import AccountSnapshot, CapacityCalculator
from src.config import config
from src.ibkr_client import IBKRClient, IBKRConnectionError
from src.screener import Candidate, ScreenResult, Screener

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Dashboard state
# ---------------------------------------------------------------------------


class CustomEncoder(json.JSONEncoder):
    """JSON encoder that handles datetime, numpy types, and Path objects."""

    def default(self, obj: Any) -> Any:
        try:
            import numpy as np

            if isinstance(obj, np.floating):
                return float(obj)
            if isinstance(obj, np.integer):
                return int(obj)
            if isinstance(obj, np.bool_):
                return bool(obj)
            if isinstance(obj, np.ndarray):
                return obj.tolist()
        except ImportError:
            pass

        if isinstance(obj, datetime):
            return obj.isoformat()
        if isinstance(obj, Path):
            return str(obj)

        return super().default(obj)


@dataclass
class DashboardState:
    """Shared application state, swapped atomically under lock."""
    candidates: list[dict[str, Any]] = field(default_factory=list)
    account_summary: Optional[dict[str, Any]] = None
    positions: list[dict[str, Any]] = field(default_factory=list)
    last_refresh: Optional[datetime] = None
    is_stale: bool = True
    gateway_connected: bool = False
    refresh_error: Optional[str] = None


class StateManager:
    """Thread-safe state manager with atomic reference swap and JSON persistence."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._state = DashboardState()
        self._load_cache()

    def read(self) -> DashboardState:
        """Return a consistent snapshot of the current state."""
        return self._state

    def write(self, new_state: DashboardState) -> None:
        """Atomically swap in a new state and persist to disk."""
        with self._lock:
            self._state = new_state
        self._persist(new_state)

    def _load_cache(self) -> None:
        """Load cached state from last_state.json if available."""
        cache_path = config.state_cache_path
        if not cache_path.exists():
            logger.info("No state cache found — starting fresh")
            return

        try:
            with open(cache_path) as f:
                data = json.load(f)

            state = DashboardState(
                candidates=data.get("candidates", []),
                account_summary=data.get("account_summary"),
                positions=data.get("positions", []),
                last_refresh=_parse_datetime(data.get("last_refresh")),
                is_stale=True,
                gateway_connected=False,
            )

            with self._lock:
                self._state = state

            logger.info(
                "Loaded cached state: %d candidates, last refresh %s",
                len(state.candidates),
                state.last_refresh,
            )

        except (json.JSONDecodeError, OSError) as e:
            logger.warning("Failed to load state cache: %s", e)

    def _persist(self, state: DashboardState) -> None:
        """Persist state to disk via write-to-temp-then-rename."""
        try:
            data = {
                "candidates": state.candidates,
                "account_summary": state.account_summary,
                "positions": state.positions,
                "last_refresh": state.last_refresh.isoformat() if state.last_refresh else None,
            }

            cache_path = config.state_cache_path
            tmp_path = cache_path.with_suffix(".json.tmp")

            with open(tmp_path, "w") as f:
                json.dump(data, f, cls=CustomEncoder, indent=2)

            tmp_path.replace(cache_path)

        except OSError as e:
            logger.error("Failed to persist state: %s", e)


# ---------------------------------------------------------------------------
# SSE Manager
# ---------------------------------------------------------------------------


class SSEManager:
    """Manages SSE client queues for progress streaming."""

    def __init__(self) -> None:
        self._clients: list[queue.Queue] = []
        self._lock = threading.Lock()
        self._current_refresh_id: Optional[str] = None

    def register(self) -> queue.Queue:
        """Register a new SSE client. Returns its message queue."""
        q: queue.Queue[dict[str, Any]] = queue.Queue()
        with self._lock:
            self._clients.append(q)
        return q

    def unregister(self, q: queue.Queue) -> None:
        """Remove a client queue."""
        with self._lock:
            if q in self._clients:
                self._clients.remove(q)

    def broadcast(self, data: dict[str, Any]) -> None:
        """Push a message to all connected SSE clients."""
        with self._lock:
            dead: list[queue.Queue] = []
            for q in self._clients:
                try:
                    q.put_nowait(data)
                except queue.Full:
                    dead.append(q)
            for q in dead:
                self._clients.remove(q)

    def start_refresh(self) -> str:
        """Begin a new refresh run. Returns the refresh_id."""
        rid = str(uuid.uuid4())
        self._current_refresh_id = rid
        return rid

    @property
    def current_refresh_id(self) -> Optional[str]:
        return self._current_refresh_id


# ---------------------------------------------------------------------------
# Refresh orchestration
# ---------------------------------------------------------------------------


class RefreshOrchestrator:
    """Manages the refresh pipeline with concurrency control."""

    def __init__(
        self,
        ibkr_client: IBKRClient,
        state_manager: StateManager,
        sse_manager: SSEManager,
    ) -> None:
        self._ib = ibkr_client
        self._state = state_manager
        self._sse = sse_manager
        self._lock = threading.Lock()
        self._running = False

    def is_running(self) -> bool:
        return self._running

    def run(self, is_scheduled: bool = False) -> str:
        """Execute a full refresh. Returns the refresh_id.

        Args:
            is_scheduled: Whether this is the automated morning refresh.

        Returns:
            refresh_id if started, empty string if refused.
        """
        if not self._lock.acquire(blocking=False):
            if is_scheduled:
                logger.warning(
                    "Scheduled refresh skipped — manual refresh in progress"
                )
            return ""

        self._running = True
        rid = self._sse.start_refresh()

        thread = threading.Thread(
            target=self._run_pipeline,
            args=(rid,),
            daemon=True,
        )
        thread.start()
        return rid

    def _run_pipeline(self, refresh_id: str) -> None:
        """Execute the pipeline in a background thread."""
        try:
            # Gateway check
            if not self._ib.is_connected():
                self._sse.broadcast(
                    {
                        "stage": "error",
                        "message": "IB Gateway not connected. Start Gateway and try again.",
                    }
                )
                state = self._state.read()
                state.gateway_connected = False
                state.is_stale = True
                state.refresh_error = "Gateway not connected"
                self._state.write(state)
                return

            # Connect if needed
            if not self._ib.is_connected():
                self._ib.connect()

            # Progress callback
            def progress(stage: str, count: int) -> None:
                data = {"stage": stage, "count": count, "refresh_id": refresh_id}
                if self._sse.current_refresh_id != refresh_id:
                    data["stage"] = "superseded"
                self._sse.broadcast(data)

            # Pipeline
            screener = Screener(self._ib)

            # Account data
            account_summary = self._ib.get_account_summary()
            positions = self._ib.get_positions()
            capacity_calc = CapacityCalculator.from_ibkr_data(account_summary, positions)

            # Screen
            progress("scanning", 0)
            result = screener.run(capacity_calc=capacity_calc, progress_callback=progress)

            # Build new state
            candidates_json = [_candidate_to_dict(c) for c in result.candidates]

            state = DashboardState(
                candidates=candidates_json,
                account_summary=account_summary,
                positions=positions or [],
                last_refresh=datetime.now(timezone.utc),
                is_stale=False,
                gateway_connected=True,
                refresh_error=None,
            )
            self._state.write(state)

            # Done
            self._sse.broadcast(
                {
                    "stage": "done",
                    "candidates": len(result.candidates),
                    "refresh_id": refresh_id,
                }
            )
            logger.info("Refresh complete: %d candidates", len(result.candidates))

        except Exception as e:
            logger.exception("Refresh pipeline failed")
            self._sse.broadcast(
                {
                    "stage": "error",
                    "message": f"Refresh failed: {e}",
                    "refresh_id": refresh_id,
                }
            )

            # Preserve existing state but mark error
            state = self._state.read()
            state.refresh_error = str(e)
            self._state.write(state)

        finally:
            self._running = False
            self._lock.release()


# ---------------------------------------------------------------------------
# App factory
# ---------------------------------------------------------------------------


def create_app() -> Flask:
    """Create and configure the Flask application."""
    app = Flask(__name__, template_folder="templates")
    app.json_encoder = CustomEncoder

    # Validate config
    errors = config.validate()
    if errors:
        logger.warning("Config validation warnings: %s", errors)

    # Initialize components
    ib_client = IBKRClient()
    state_mgr = StateManager()
    sse_mgr = SSEManager()
    orchestrator = RefreshOrchestrator(ib_client, state_mgr, sse_mgr)

    # Try initial connection
    ib_client.connect()

    # Store on app for route access
    app.config["ib_client"] = ib_client
    app.config["state_mgr"] = state_mgr
    app.config["sse_mgr"] = sse_mgr
    app.config["orchestrator"] = orchestrator

    # -- Routes --------------------------------------------------------------

    @app.route("/")
    def index():
        """Render the dashboard."""
        state = state_mgr.read()

        # Check staleness
        is_stale = state.is_stale
        if state.last_refresh and not is_stale:
            age = (datetime.now(timezone.utc) - state.last_refresh).total_seconds() / 60
            if age > config.stale_threshold_minutes:
                is_stale = True

        gw_connected = ib_client.is_connected()

        return render_template(
            "dashboard.html",
            candidates=state.candidates,
            account_summary=state.account_summary,
            positions=state.positions,
            last_refresh=state.last_refresh.isoformat() if state.last_refresh else None,
            is_stale=is_stale or not gw_connected,
            gateway_connected=gw_connected,
            refresh_error=state.refresh_error,
        )

    @app.route("/api/candidates")
    def api_candidates():
        """Return current candidates as JSON for client-side refresh."""
        state = state_mgr.read()
        return jsonify(
            {
                "candidates": state.candidates,
                "account_summary": state.account_summary,
                "positions": state.positions,
                "last_refresh": state.last_refresh.isoformat() if state.last_refresh else None,
                "is_stale": state.is_stale,
                "gateway_connected": ib_client.is_connected(),
            }
        )

    @app.route("/refresh", methods=["POST"])
    def refresh():
        """Trigger an on-demand refresh."""
        if orchestrator.is_running():
            return jsonify({"error": "Refresh already running"}), 409

        rid = orchestrator.run(is_scheduled=False)
        if rid:
            return jsonify({"refresh_id": rid, "status": "started"}), 202
        else:
            return jsonify({"error": "Could not start refresh"}), 500

    @app.route("/progress")
    def progress():
        """SSE endpoint for refresh progress streaming."""
        q = sse_mgr.register()

        def generate():
            try:
                while True:
                    try:
                        msg = q.get(timeout=30)
                        yield f"data: {json.dumps(msg)}\n\n"
                        if msg.get("stage") in ("done", "error", "superseded"):
                            break
                    except queue.Empty:
                        yield f"data: {json.dumps({'stage': 'heartbeat'})}\n\n"
            except GeneratorExit:
                pass
            finally:
                sse_mgr.unregister(q)

        return Response(
            generate(),
            mimetype="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    return app


# ---------------------------------------------------------------------------
# Scheduler
# ---------------------------------------------------------------------------


def start_scheduler(orchestrator: RefreshOrchestrator) -> None:
    """Start the morning refresh scheduler in a daemon thread."""
    import schedule

    def scheduled_job() -> None:
        logger.info("Scheduled refresh triggered")
        retries = 0
        max_retries = 3
        while retries < max_retries:
            rid = orchestrator.run(is_scheduled=True)
            if rid:
                logger.info("Scheduled refresh started (rid=%s)", rid)
                return
            retries += 1
            logger.warning(
                "Scheduled refresh deferred (attempt %d/%d)", retries, max_retries
            )
            import time
            time.sleep(60)
        logger.error("Scheduled refresh failed after %d attempts", max_retries)

    schedule.every().day.at(config.morning_refresh_time).do(scheduled_job)

    # Run on start if configured
    if config.schedule_run_on_start:
        logger.info("Running initial refresh on startup")
        orchestrator.run(is_scheduled=True)

    # Daemon loop
    def run_loop() -> None:
        import time as _time
        while True:
            schedule.run_pending()
            _time.sleep(1)

    thread = threading.Thread(target=run_loop, daemon=True, name="scheduler")
    thread.start()
    logger.info("Scheduler started — daily refresh at %s", config.morning_refresh_time)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _candidate_to_dict(c: Candidate) -> dict[str, Any]:
    """Convert a Candidate to a JSON-serializable dict for the dashboard."""
    return {
        "ticker": c.ticker,
        "display_name": c.display_name,
        "price": c.price,
        "iv_rank": c.iv_rank,
        "atm_spread": c.atm_spread,
        "opt_volume": c.opt_volume,
        "sma_50": c.sma_50,
        "price_to_sma": c.price_to_sma,
        "days_to_earnings": c.days_to_earnings,
        "sector": c.sector,
        "market_cap": c.market_cap,
        "roic_annualized": c.roic_annualized,
        "vrp": c.vrp,
        "composite_score": c.composite_score,
        "sub_scores": {
            "iv_rank": c.sub_scores.iv_rank,
            "options_liquidity": c.sub_scores.options_liquidity,
            "technical_health": c.sub_scores.technical_health,
            "fundamental_quality": c.sub_scores.fundamental_quality,
            "roic_potential": c.sub_scores.roic_potential,
            "vrp_spread": c.sub_scores.vrp_spread,
        },
        "capacity": {
            "label": c.capacity.label,
            "reason": c.capacity.reason,
        } if c.capacity else None,
    }


def _parse_datetime(s: Optional[str]) -> Optional[datetime]:
    """Parse an ISO datetime string, returning None on failure."""
    if not s:
        return None
    try:
        return datetime.fromisoformat(s)
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def main() -> None:
    """Start the Flask development server (no debug — scheduler needs single process)."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )

    app = create_app()

    # Start scheduler
    orchestrator = app.config["orchestrator"]
    start_scheduler(orchestrator)

    logger.info(
        "Starting IBKR Wheel Screener at http://%s:%s",
        config.flask_host,
        config.flask_port,
    )

    app.run(
        host=config.flask_host,
        port=config.flask_port,
        debug=False,
        threaded=True,
    )


if __name__ == "__main__":
    main()
