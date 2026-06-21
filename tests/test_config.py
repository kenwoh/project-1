"""Tests for configuration loading and validation."""

import os
from unittest.mock import patch

import pytest

from src.config import Config, _float_list


class TestConfigDefaults:
    """Config should apply documented defaults when .env keys are absent."""

    def test_defaults_load(self):
        with patch.dict(os.environ, {}, clear=True):
            cfg = Config()
            assert cfg.ibkr_port == 4002
            assert cfg.ibkr_host == "127.0.0.1"
            assert cfg.price_min == 15.0
            assert cfg.price_max == 75.0
            assert cfg.iv_rank_min == 30
            assert cfg.iv_rank_max == 70
            assert cfg.stale_threshold_minutes == 120

    def test_default_score_weights(self):
        with patch.dict(os.environ, {}, clear=True):
            cfg = Config()
            assert len(cfg.score_weights) == 6
            assert abs(sum(cfg.score_weights) - 1.0) < 0.001

    def test_default_risk_limits(self):
        with patch.dict(os.environ, {}, clear=True):
            cfg = Config()
            assert cfg.per_position_risk_pct == 0.05
            assert cfg.total_deployment_pct == 0.50


class TestConfigFromEnv:
    """Config should read values from environment variables."""

    def test_env_overrides(self):
        env = {
            "IBKR_PORT": "7497",
            "PRICE_MIN": "20",
            "PRICE_MAX": "100",
            "IV_RANK_MIN": "25",
            "IV_RANK_MAX": "80",
            "EARNINGS_DAYS_MIN": "14",
        }
        with patch.dict(os.environ, env, clear=True):
            cfg = Config()
            assert cfg.ibkr_port == 7497
            assert cfg.price_min == 20.0
            assert cfg.price_max == 100.0
            assert cfg.iv_rank_min == 25
            assert cfg.iv_rank_max == 80
            assert cfg.earnings_days_min == 14

    def test_score_weights_from_env(self):
        with patch.dict(os.environ, {"SCORE_WEIGHTS": "0.30,0.20,0.15,0.15,0.10,0.10"}, clear=True):
            cfg = Config()
            assert cfg.score_weights == [0.30, 0.20, 0.15, 0.15, 0.10, 0.10]
            assert abs(sum(cfg.score_weights) - 1.0) < 0.001


class TestConfigValidation:
    """Config.validate() should catch invalid values."""

    def test_valid_config_passes(self):
        cfg = Config()
        errors = cfg.validate()
        assert len(errors) == 0

    def test_invalid_port(self):
        with patch.dict(os.environ, {"IBKR_PORT": "99999"}, clear=True):
            cfg = Config()
            errors = cfg.validate()
            assert any("IBKR_PORT" in e for e in errors)

    def test_price_inversion(self):
        with patch.dict(os.environ, {"PRICE_MIN": "80", "PRICE_MAX": "50"}, clear=True):
            cfg = Config()
            errors = cfg.validate()
            assert any("PRICE_MIN" in e for e in errors)

    def test_iv_rank_inversion(self):
        with patch.dict(os.environ, {"IV_RANK_MIN": "60", "IV_RANK_MAX": "40"}, clear=True):
            cfg = Config()
            errors = cfg.validate()
            assert any("IV_RANK_MIN" in e for e in errors)

    def test_bad_weight_count(self):
        with patch.dict(os.environ, {"SCORE_WEIGHTS": "0.50,0.50"}, clear=True):
            cfg = Config()
            errors = cfg.validate()
            assert any("exactly 6" in e for e in errors)

    def test_weights_dont_sum_to_one(self):
        with patch.dict(os.environ, {"SCORE_WEIGHTS": "0.10,0.10,0.10,0.10,0.10,0.10"}, clear=True):
            cfg = Config()
            errors = cfg.validate()
            assert any("sum" in e for e in errors)

    def test_bad_risk_pct(self):
        with patch.dict(os.environ, {"PER_POSITION_RISK_PCT": "2.0"}, clear=True):
            cfg = Config()
            errors = cfg.validate()
            assert any("PER_POSITION_RISK_PCT" in e for e in errors)


class TestFloatListHelper:
    """_float_list parser edge cases."""

    def test_valid_parse(self):
        assert _float_list("0.25,0.25,0.50", [1.0]) == [0.25, 0.25, 0.50]

    def test_empty_returns_default(self):
        assert _float_list("", [1.0, 2.0]) == [1.0, 2.0]

    def test_garbage_returns_default(self):
        assert _float_list("abc,def", [1.0]) == [1.0]
