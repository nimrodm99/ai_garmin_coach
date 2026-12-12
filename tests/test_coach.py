"""Tests for Gemini coaching retry logic and rule-based fallback."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from google.genai import errors as genai_errors

from garmin_coach import coach
from garmin_coach.config import AppConfig


def _config_with_key(tmp_path: Path, *, language: str = "English") -> AppConfig:
    return AppConfig(
        garmin_email="",
        garmin_password="",
        garmin_is_cn=False,
        garmin_token_dir=tmp_path / "tokens",
        db_path=tmp_path / "coach.db",
        reports_dir=tmp_path / "reports",
        gemini_api_key="AIzaFakeKeyForTest",
        gemini_model="gemini-3.5-flash-lite",
        report_language=language,
        daily_send_after_hour=None,
        athlete_goal="Build endurance",
        athlete_max_hr=190,
        athlete_resting_hr=52,
        smtp_host="",
        smtp_port=587,
        smtp_use_tls=True,
        smtp_username="",
        smtp_password="",
        email_from="",
        email_to="",
    )


def _sample_payload() -> dict:
    return {
        "workout": {
            "name": "Easy Run",
            "type": "running",
            "duration": "40:00",
            "distance_km": 7.5,
            "pace_per_km": "5:20 /km",
            "average_hr": 145.0,
            "max_hr": 162.0,
            "pct_max_hr": 76.3,
        },
        "hr_telemetry": {
            "hr_drift_pct": 2.1,
            "first_half_avg_hr": 143.0,
            "second_half_avg_hr": 146.0,
            "aerobic_decoupling_pct": 1.8,
            "estimated_hr_zone_pct": {"Z2": 60.0, "Z3": 40.0},
        },
        "garmin_hr_zones": [],
        "history": {
            "rolling_7d": {"sessions": 3, "duration_hours": 2.5, "distance_km": 24.0},
            "acute_to_chronic_ratio": 1.05,
            "same_sport_baseline": {
                "activity_type": "running",
                "sample_sessions": 5,
                "avg_hr": 148.0,
                "avg_pace_per_km": "5:25 /km",
            },
        },
    }


def test_retries_transient_503_and_succeeds(monkeypatch, tmp_path: Path) -> None:
    cfg = _config_with_key(tmp_path)
    fake_client = MagicMock()
    fake_client.models.generate_content.side_effect = [
        genai_errors.ServerError(503, {"error": {"code": 503, "message": "High demand"}}),
        SimpleNamespace(text="## Session Verdict\nGreat aerobic run!"),
    ]
    monkeypatch.setattr(coach.genai, "Client", lambda api_key: fake_client)

    text, model = coach.generate_coaching_insights(
        _sample_payload(), cfg, max_attempts=3, retry_delays=(0.0,)
    )
    assert model == "gemini-3.5-flash-lite"
    assert "Great aerobic run!" in text
    assert fake_client.models.generate_content.call_count == 2


def test_falls_back_gracefully_after_persistent_503(monkeypatch, tmp_path: Path) -> None:
    cfg = _config_with_key(tmp_path)
    fake_client = MagicMock()
    fake_client.models.generate_content.side_effect = genai_errors.ServerError(
        503, {"error": {"code": 503, "message": "Unavailable"}}
    )
    monkeypatch.setattr(coach.genai, "Client", lambda api_key: fake_client)

    text, model = coach.generate_coaching_insights(
        _sample_payload(), cfg, max_attempts=2, retry_delays=(0.0,)
    )
    assert model == "rule-based-fallback"
    assert "HTTP 503" in text
    assert "steady aerobic control" in text
    assert "balanced training progression" in text


def test_raises_on_non_transient_402(monkeypatch, tmp_path: Path) -> None:
    cfg = _config_with_key(tmp_path)
    fake_client = MagicMock()
    fake_client.models.generate_content.side_effect = genai_errors.ClientError(
        402, {"error": {"code": 402, "message": "Prepayment depleted"}}
    )
    monkeypatch.setattr(coach.genai, "Client", lambda api_key: fake_client)

    with pytest.raises(genai_errors.ClientError):
        coach.generate_coaching_insights(
            _sample_payload(), cfg, max_attempts=3, retry_delays=(0.0,)
        )


def test_hebrew_fallback_for_daily_multi_workout(tmp_path: Path) -> None:
    cfg = _config_with_key(tmp_path, language="Hebrew")
    daily_payload = {
        "daily_summary": {
            "date": "2026-12-11",
            "session_count": 2,
            "total_duration": "1:15:00",
            "total_distance_km": 3.2,
            "total_training_load": 115.0,
            "weighted_avg_hr": 136.0,
            "max_hr": 168.0,
        },
        "sessions": [
            {"workout": {"name": "Pool Swim", "type": "lap_swimming", "duration": "45:00", "distance_km": 2.0, "average_hr": 134.0, "max_hr": 158.0}, "hr_telemetry": {}},
            {"workout": {"name": "Jump Rope", "type": "jump_rope", "duration": "30:00", "average_hr": 139.0, "max_hr": 168.0}, "hr_telemetry": {}},
        ],
        "history": {
            "rolling_7d": {"sessions": 4, "duration_hours": 3.5, "distance_km": 12.0},
            "acute_to_chronic_ratio": 1.02,
        },
    }
    text, model = coach.generate_coaching_insights(daily_payload, cfg, use_ai=False)
    assert model == "rule-based-fallback"
    assert "## סיכום האימון היומי" in text
    assert "2 אימונים" in text
    assert "Pool Swim" in text
    assert "Jump Rope" in text
