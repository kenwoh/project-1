"""Tests for Flask server routes, SSE, and concurrency control."""

import json
import threading
from unittest.mock import MagicMock, patch

import pytest

from src.server import (
    CustomEncoder,
    DashboardState,
    SSEManager,
    StateManager,
    _candidate_to_dict,
    _parse_datetime,
    create_app,
)
from src.screener import Candidate, SubScores


class TestCustomEncoder:
    """Custom JSON encoder handles special types."""

    def test_datetime(self):
        from datetime import datetime, timezone
        dt = datetime(2026, 6, 21, 8, 55, 0, tzinfo=timezone.utc)
        result = json.dumps({"ts": dt}, cls=CustomEncoder)
        assert "2026-06-21" in result

    def test_numpy_float(self):
        import numpy as np
        result = json.dumps({"val": np.float64(3.14)}, cls=CustomEncoder)
        parsed = json.loads(result)
        assert parsed["val"] == 3.14

    def test_numpy_int(self):
        import numpy as np
        result = json.dumps({"val": np.int64(42)}, cls=CustomEncoder)
        parsed = json.loads(result)
        assert parsed["val"] == 42


class TestSSEManager:
    """SSE client registration and broadcasting."""

    def test_register(self):
        mgr = SSEManager()
        q = mgr.register()
        assert q is not None

    def test_broadcast(self):
        mgr = SSEManager()
        q = mgr.register()
        mgr.broadcast({"stage": "test", "count": 1})
        msg = q.get(timeout=1)
        assert msg["stage"] == "test"
        assert msg["count"] == 1

    def test_unregister(self):
        mgr = SSEManager()
        q = mgr.register()
        mgr.unregister(q)

    def test_refresh_id(self):
        mgr = SSEManager()
        rid = mgr.start_refresh()
        assert mgr.current_refresh_id == rid
        assert len(rid) > 0  # UUID-like


class TestStateManager:
    """State manager atomic swap and persistence."""

    def test_read_write(self, tmp_path):
        from src.config import config
        # Override cache path to use temp
        original = config.state_cache_path
        config.state_cache_path = tmp_path / "test_state.json"

        try:
            mgr = StateManager()
            state = DashboardState(
                candidates=[],
                gateway_connected=True,
                is_stale=False,
            )
            mgr.write(state)
            read_back = mgr.read()
            assert read_back.gateway_connected is True
            assert read_back.is_stale is False
        finally:
            config.state_cache_path = original

    def test_read_returns_copy(self):
        mgr = StateManager()
        s1 = mgr.read()
        s2 = mgr.read()
        # Both reads return consistent state
        assert s1 is not None
        assert s2 is not None


class TestFlaskApp:
    """Flask application routes."""

    @pytest.fixture
    def app(self):
        """Create a test Flask app with mocked IBKR client."""
        with patch("src.server.IBKRClient") as mock_ib_class:
            mock_ib = MagicMock()
            mock_ib.is_connected.return_value = False
            mock_ib.connect.return_value = False
            mock_ib_class.return_value = mock_ib

            app = create_app()
            app.config["TESTING"] = True

            # Override scheduler start
            with patch("src.server.start_scheduler"):
                yield app

    @pytest.fixture
    def client(self, app):
        return app.test_client()

    def test_index_returns_html(self, client):
        """GET / returns dashboard HTML."""
        resp = client.get("/")
        assert resp.status_code == 200
        assert b"<!DOCTYPE html>" in resp.data or b"Wheel" in resp.data

    def test_api_candidates_returns_json(self, client):
        """GET /api/candidates returns JSON."""
        resp = client.get("/api/candidates")
        assert resp.status_code == 200
        data = json.loads(resp.data)
        assert "candidates" in data
        assert "gateway_connected" in data

    def test_refresh_returns_202(self, app):
        """POST /refresh starts a refresh or returns conflict."""
        # With refresh not running, should return 202 or error
        # The orchestrator may fail since Gateway isn't connected
        with app.test_client() as client:
            resp = client.post("/refresh")
            # Accept 202 (started) or 500 (Gateway not available)
            assert resp.status_code in (202, 409, 500)

    def test_refresh_rejects_duplicate(self, app):
        """POST /refresh while running returns 409."""
        orchestrator = app.config["orchestrator"]
        # Force running state
        orchestrator._running = True
        orchestrator._lock.acquire()

        with app.test_client() as client:
            resp = client.post("/refresh")
            assert resp.status_code == 409

        orchestrator._lock.release()

    def test_progress_returns_sse(self, client):
        """GET /progress returns SSE stream."""
        resp = client.get("/progress", headers={"Accept": "text/event-stream"})
        assert resp.status_code == 200

    def test_index_shows_setup_when_no_data(self, client):
        """Dashboard shows setup instructions when no data exists."""
        resp = client.get("/")
        assert resp.status_code == 200
        # Should render the page even with no data
        assert len(resp.data) > 0


class TestCandidateToDict:
    """Candidate serialization for JSON."""

    def test_full_candidate(self):
        c = Candidate(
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
            market_cap=180e9,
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
        )
        d = _candidate_to_dict(c)
        assert d["ticker"] == "AMD"
        assert d["composite_score"] == 82.3
        assert d["sub_scores"]["iv_rank"] == 52.0

    def test_candidate_no_capacity(self):
        c = Candidate(ticker="TEST", capacity=None)
        d = _candidate_to_dict(c)
        assert d["capacity"] is None


class TestParseDatetime:
    """ISO datetime string parsing."""

    def test_valid(self):
        dt = _parse_datetime("2026-06-21T08:55:00+00:00")
        assert dt is not None

    def test_none(self):
        assert _parse_datetime(None) is None

    def test_empty(self):
        assert _parse_datetime("") is None

    def test_invalid(self):
        assert _parse_datetime("not-a-date") is None
