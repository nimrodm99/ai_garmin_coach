"""Tests for quantitative workout metrics and historical context calculation."""

from pathlib import Path

from garmin_coach.analyzer import build_daily_analysis_payload, build_workout_analysis_payload
from garmin_coach.config import AppConfig
from garmin_coach.db import WorkoutDatabase


def _make_config(tmp_path: Path) -> AppConfig:
    return AppConfig(
        garmin_email="",
        garmin_password="",
        garmin_is_cn=False,
        garmin_token_dir=tmp_path / "tokens",
        db_path=tmp_path / "coach.db",
        reports_dir=tmp_path / "reports",
        gemini_api_key="",
        gemini_model="gemini-3.5-flash-lite",
        report_language="Hebrew",
        daily_send_after_hour=None,
        athlete_goal="Run a sub-45 10K",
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


def test_analysis_computes_cardiac_drift_and_acwr(tmp_path: Path) -> None:
    cfg = _make_config(tmp_path)
    with WorkoutDatabase(cfg.db_path) as db:
        # Prior workouts over last 21 days.
        for idx, day in enumerate(["2026-11-20", "2026-11-27", "2026-12-05", "2026-12-08"], start=1):
            db.upsert_activity(
                summary={
                    "activityId": idx,
                    "activityName": f"Base Run {idx}",
                    "activityType": {"typeKey": "running"},
                    "startTimeLocal": f"{day} 07:00:00",
                    "duration": 1800.0,
                    "distance": 5000.0,
                    "averageHR": 145.0,
                    "maxHR": 165.0,
                    "averageSpeed": 2.78,
                    "activityTrainingLoad": 80.0,
                },
                is_historical=True,
            )

        # Target workout with 12 HR samples showing slight cardiac drift.
        metrics = []
        for i in range(12):
            hr = 140 if i < 6 else 154
            metrics.append([1700000000000 + i * 60000, hr, 3.3])
        db.upsert_activity(
            summary={
                "activityId": 999,
                "activityName": "Long Aerobic Run",
                "activityType": {"typeKey": "running"},
                "startTimeLocal": "2026-12-10 07:00:00",
                "duration": 3600.0,
                "distance": 11880.0,
                "averageHR": 147.0,
                "maxHR": 164.0,
                "averageSpeed": 3.3,
                "activityTrainingLoad": 120.0,
            },
            details={
                "metricDescriptors": [
                    {"metricsIndex": 0, "key": "directTimestamp"},
                    {"metricsIndex": 1, "key": "directHeartRate"},
                    {"metricsIndex": 2, "key": "directSpeed"},
                ],
                "activityDetailMetrics": [{"metrics": m} for m in metrics],
            },
            splits={
                "lapDTOs": [
                    {"lapIndex": 1, "distance": 1000.0, "duration": 300.0, "averageSpeed": 3.33, "averageHR": 140.0},
                    {"lapIndex": 2, "distance": 1000.0, "duration": 305.0, "averageSpeed": 3.28, "averageHR": 154.0},
                ]
            },
        )
        db.upsert_daily_health("2026-12-10", {"restingHeartRate": 50, "minHeartRate": 47, "maxHeartRate": 164})

        target = db.get_activity("999")
        assert target is not None
        payload = build_workout_analysis_payload(db, target, cfg)

    assert payload["workout"]["distance_km"] == 11.88
    assert payload["workout"]["pace_per_km"] == "5:03 /km"
    assert payload["hr_telemetry"]["first_half_avg_hr"] == 140.0
    assert payload["hr_telemetry"]["second_half_avg_hr"] == 154.0
    assert payload["hr_telemetry"]["hr_drift_pct"] == 10.0
    assert payload["hr_telemetry"]["aerobic_decoupling_pct"] == 9.09
    assert payload["daily_health"]["resting_hr"] == 50
    assert payload["history"]["rolling_7d"]["sessions"] == 2
    assert payload["history"]["rolling_28d"]["sessions"] == 4
    assert payload["history"]["acute_to_chronic_ratio"] == 2.0
    assert len(payload["splits"]) == 2


def test_daily_analysis_aggregates_multiple_workouts(tmp_path: Path) -> None:
    cfg = _make_config(tmp_path)
    with WorkoutDatabase(cfg.db_path) as db:
        db.upsert_activity(
            summary={
                "activityId": 10,
                "activityName": "Prior Swim",
                "activityType": {"typeKey": "lap_swimming"},
                "startTimeLocal": "2026-12-01 08:00:00",
                "duration": 1800.0,
                "distance": 1500.0,
                "averageHR": 135.0,
                "activityTrainingLoad": 60.0,
            },
            is_historical=True,
        )
        db.upsert_activity(
            summary={
                "activityId": 21,
                "activityName": "Morning Swim",
                "activityType": {"typeKey": "lap_swimming"},
                "startTimeLocal": "2026-12-04 08:10:00",
                "duration": 1800.0,
                "distance": 1500.0,
                "averageHR": 140.0,
                "maxHR": 162.0,
                "calories": 350.0,
                "activityTrainingLoad": 70.0,
            }
        )
        db.upsert_activity(
            summary={
                "activityId": 22,
                "activityName": "Evening Strength",
                "activityType": {"typeKey": "strength_training"},
                "startTimeLocal": "2026-12-04 18:30:00",
                "duration": 3600.0,
                "distance": 0.0,
                "averageHR": 110.0,
                "maxHR": 148.0,
                "calories": 400.0,
                "activityTrainingLoad": 50.0,
            }
        )
        day_acts = db.get_activities_by_date("2026-12-04")
        payload = build_daily_analysis_payload(db, "2026-12-04", day_acts, cfg)

    ds = payload["daily_summary"]
    assert ds["session_count"] == 2
    assert ds["total_duration"] == "1:30:00"
    assert ds["total_distance_km"] == 1.5
    assert ds["total_calories"] == 750.0
    assert ds["total_training_load"] == 120.0
    assert ds["weighted_avg_hr"] == 120.0
    assert ds["max_hr"] == 162.0
    assert len(payload["sessions"]) == 2
    assert payload["history"]["same_sport_baselines"]["lap_swimming"]["sample_sessions"] == 1
