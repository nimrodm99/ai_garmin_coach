"""Tests for CLI daily/backfill flows, Gemini coaching fallback, and email formatting."""

from pathlib import Path
from unittest.mock import MagicMock

from garmin_coach import cli
from garmin_coach.config import AppConfig
from garmin_coach.db import WorkoutDatabase
from garmin_coach.garmin_client import ExtractedActivity
from garmin_coach.notifier import build_email_bodies


def _write_env(tmp_path: Path) -> Path:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "\n".join(
            [
                "GARMIN_EMAIL=runner@example.com",
                "GARMIN_PASSWORD=secret",
                f"GARMIN_TOKEN_DIR={tmp_path / 'tokens'}",
                f"GARMIN_DB_PATH={tmp_path / 'coach.db'}",
                f"REPORTS_DIR={tmp_path / 'reports'}",
                "GEMINI_API_KEY=",
                "SMTP_HOST=smtp.example.com",
                "SMTP_PORT=587",
                "SMTP_USERNAME=coach@example.com",
                "SMTP_PASSWORD=apppass",
                "EMAIL_FROM=coach@example.com",
                "EMAIL_TO=runner@example.com",
            ]
        ),
        encoding="utf-8",
    )
    return env_file


def test_build_email_bodies_escapes_and_renders_html() -> None:
    payload = {
        "workout": {
            "name": "Threshold <Intervals>",
            "type": "running",
            "start_time_local": "2026-12-10 18:00:00",
            "duration": "45:00",
            "distance_km": 9.5,
            "pace_per_km": "4:44 /km",
            "average_hr": 162.0,
            "max_hr": 181.0,
            "training_load": 145.0,
        }
    }
    subject, plain, html_body = build_email_bodies(
        payload,
        "## Session Verdict\nStrong effort with **controlled** drift.\n- Keep easy days easy",
        language="English",
    )
    assert "[Garmin Coach]" in subject
    assert 'dir="ltr"' in html_body
    assert "Threshold &lt;Intervals&gt;" in html_body
    assert "<strong>controlled</strong>" in html_body
    assert "<li" in html_body
    assert "Threshold <Intervals>" in plain


def test_build_email_bodies_hebrew_rtl_daily_summary() -> None:
    payload = {
        "daily_summary": {
            "date": "2026-12-11",
            "session_count": 2,
            "session_names": ["Pool Swim", "Jump Rope"],
            "sport_types": ["lap_swimming", "jump_rope"],
            "total_duration": "1:05:00",
            "total_distance_km": 2.0,
            "weighted_avg_hr": 135.0,
            "max_hr": 168.0,
            "total_training_load": 110.0,
        },
        "sessions": [],
    }
    subject, plain, html_body = build_email_bodies(
        payload,
        "## סיכום האימון היומי\nעבודה מצוינת היום.",
        language="Hebrew",
    )
    assert "סיכום 2 אימונים" in subject
    assert 'dir="rtl" lang="he"' in html_body
    assert "סיכום האימון היומי" in html_body
    assert "עבודה מצוינת היום." in plain


def test_daily_cli_ingests_new_workout_and_sends_email(monkeypatch, tmp_path: Path) -> None:
    env_file = _write_env(tmp_path)

    fake_extractor = MagicMock()
    fake_extractor.list_recent_activities.return_value = [
        {"activityId": 5001, "startTimeLocal": "2026-12-10 07:00:00", "activityName": "Old Run"},
        {"activityId": 5002, "startTimeLocal": "2026-12-11 07:00:00", "activityName": "New Run"},
    ]

    def _fetch(stub, **kwargs):
        aid = str(stub["activityId"])
        return ExtractedActivity(
            activity_id=aid,
            activity_date=stub["startTimeLocal"][:10],
            summary={
                "activityId": stub["activityId"],
                "activityName": stub["activityName"],
                "activityType": {"typeKey": "running"},
                "startTimeLocal": stub["startTimeLocal"],
                "duration": 1800.0,
                "distance": 6000.0,
                "averageHR": 148.0,
                "maxHR": 166.0,
                "averageSpeed": 3.33,
            },
            details={
                "metricDescriptors": [
                    {"metricsIndex": 0, "key": "directTimestamp"},
                    {"metricsIndex": 1, "key": "directHeartRate"},
                ],
                "activityDetailMetrics": [
                    {"metrics": [1700000000000, 145]},
                    {"metrics": [1700000060000, 151]},
                ],
            },
            splits=None,
            hr_zones=None,
            weather=None,
            exercise_sets=None,
            daily_hr={"restingHeartRate": 52},
        )

    fake_extractor.fetch_full_activity.side_effect = _fetch
    monkeypatch.setattr(cli.GarminExtractor, "from_config", classmethod(lambda cls, cfg: fake_extractor))

    sent_calls = []
    monkeypatch.setattr(
        cli,
        "send_email_report",
        lambda cfg, payload, md: sent_calls.append((payload["daily_summary"]["activity_ids"], md)),
    )

    rc = cli.main(["--env-file", str(env_file), "daily"])
    assert rc == 0
    # Empty initial DB should archive 5001 as historical and coach+email only 5002's day.
    assert len(sent_calls) == 1
    assert sent_calls[0][0] == ["5002"]
    assert "## סיכום האימון היומי" in sent_calls[0][1]

    cfg = AppConfig.from_env(env_file)
    with WorkoutDatabase(cfg.db_path) as db:
        assert db.count_activities() == 2
        assert db.get_activity("5001").is_historical is True
        assert db.get_activity("5002").is_historical is False
        assert db.has_daily_email_sent("2026-12-11") is True
        assert db.has_daily_email_sent("2026-12-10") is False

    # Running daily again with a SECOND workout on 2026-12-11 stores it in DB,
    # but does NOT send a duplicate email for 2026-12-11.
    fake_extractor.list_recent_activities.return_value = [
        {"activityId": 5003, "startTimeLocal": "2026-12-11 18:00:00", "activityName": "Evening Swim"},
        {"activityId": 5002, "startTimeLocal": "2026-12-11 07:00:00", "activityName": "New Run"},
        {"activityId": 5001, "startTimeLocal": "2026-12-10 07:00:00", "activityName": "Old Run"},
    ]
    rc2 = cli.main(["--env-file", str(env_file), "daily"])
    assert rc2 == 0
    assert len(sent_calls) == 1
    with WorkoutDatabase(cfg.db_path) as db:
        assert db.count_activities() == 3


def test_daily_aggregates_multiple_same_day_workouts_and_respects_send_after_hour(
    monkeypatch, tmp_path: Path
) -> None:
    env_file = _write_env(tmp_path)
    cfg = AppConfig.from_env(env_file)
    with WorkoutDatabase(cfg.db_path) as db:
        db.upsert_activity(
            summary={
                "activityId": 6000,
                "activityName": "Baseline",
                "activityType": {"typeKey": "running"},
                "startTimeLocal": "2026-12-01 07:00:00",
            },
            is_historical=True,
        )

    fake_extractor = MagicMock()
    today_str = cli.datetime.now().strftime("%Y-%m-%d")
    fake_extractor.list_recent_activities.return_value = [
        {"activityId": 6001, "startTimeLocal": f"{today_str} 07:00:00", "activityName": "Morning Swim"},
        {"activityId": 6002, "startTimeLocal": f"{today_str} 17:00:00", "activityName": "Afternoon Rope"},
    ]
    fake_extractor.fetch_full_activity.side_effect = lambda stub, **kw: ExtractedActivity(
        activity_id=str(stub["activityId"]),
        activity_date=today_str,
        summary={
            "activityId": stub["activityId"],
            "activityName": stub["activityName"],
            "activityType": {"typeKey": "lap_swimming"},
            "startTimeLocal": stub["startTimeLocal"],
            "duration": 1800.0,
            "distance": 1500.0,
            "averageHR": 135.0,
            "maxHR": 155.0,
        },
        details=None,
        splits=None,
        hr_zones=None,
        weather=None,
        exercise_sets=None,
        daily_hr=None,
    )
    monkeypatch.setattr(cli.GarminExtractor, "from_config", classmethod(lambda cls, c: fake_extractor))

    sent_calls = []
    monkeypatch.setattr(
        cli,
        "send_email_report",
        lambda c, payload, md: sent_calls.append(payload["daily_summary"]["activity_ids"]),
    )

    # Defer until hour 25 (impossible today) -> stores both workouts without sending yet.
    rc1 = cli.main(["--env-file", str(env_file), "daily", "--send-after-hour", "25"])
    assert rc1 == 0
    assert len(sent_calls) == 0
    with WorkoutDatabase(cfg.db_path) as db:
        assert db.count_activities() == 3
        assert db.has_daily_email_sent(today_str) is False

    # Now run with --send-after-hour 0 -> sends ONE aggregated email with both workouts.
    rc2 = cli.main(["--env-file", str(env_file), "daily", "--send-after-hour", "0"])
    assert rc2 == 0
    assert len(sent_calls) == 1
    assert sent_calls[0] == ["6001", "6002"]


def test_backfill_skips_existing_activities(monkeypatch, tmp_path: Path) -> None:
    env_file = _write_env(tmp_path)
    cfg = AppConfig.from_env(env_file)
    with WorkoutDatabase(cfg.db_path) as db:
        db.upsert_activity(
            summary={
                "activityId": 100,
                "activityName": "Existing",
                "activityType": {"typeKey": "cycling"},
                "startTimeLocal": "2026-12-01 09:00:00",
            },
            is_historical=True,
        )

    fake_extractor = MagicMock()
    fake_extractor.iter_all_activities.return_value = iter(
        [
            {"activityId": 100, "startTimeLocal": "2026-12-01 09:00:00"},
            {"activityId": 101, "startTimeLocal": "2026-11-28 09:00:00"},
        ]
    )
    fake_extractor.fetch_full_activity.return_value = ExtractedActivity(
        activity_id="101",
        activity_date="2026-11-28",
        summary={
            "activityId": 101,
            "activityName": "Historical Ride",
            "activityType": {"typeKey": "cycling"},
            "startTimeLocal": "2026-11-28 09:00:00",
            "duration": 3600.0,
            "distance": 30000.0,
            "averageHR": 138.0,
        },
        details=None,
        splits=None,
        hr_zones=None,
        weather=None,
        exercise_sets=None,
        daily_hr=None,
    )
    monkeypatch.setattr(cli.GarminExtractor, "from_config", classmethod(lambda cls, c: fake_extractor))

    rc = cli.main(["--env-file", str(env_file), "backfill", "--pause", "0"])
    assert rc == 0
    assert fake_extractor.fetch_full_activity.call_count == 1
    with WorkoutDatabase(cfg.db_path) as db:
        assert db.count_activities() == 2
