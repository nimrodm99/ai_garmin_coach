"""Tests for SQLite workout storage and telemetry extraction."""

from pathlib import Path

from garmin_coach.db import WorkoutDatabase, extract_hr_zones, extract_telemetry_samples


def _sample_summary(activity_id: str = "1001", start_local: str = "2026-12-10 07:30:00") -> dict:
    return {
        "activityId": int(activity_id),
        "activityName": "Morning Tempo Run",
        "activityType": {"typeKey": "running"},
        "sportTypeId": 1,
        "startTimeLocal": start_local,
        "startTimeGMT": "2026-12-10 05:30:00",
        "duration": 2400.0,
        "elapsedDuration": 2430.0,
        "movingDuration": 2390.0,
        "distance": 8000.0,
        "elevationGain": 65.0,
        "elevationLoss": 62.0,
        "calories": 540.0,
        "averageHR": 156.0,
        "maxHR": 176.0,
        "minHR": 110.0,
        "averageSpeed": 3.333,
        "maxSpeed": 4.2,
        "averageRunningCadenceInStepsPerMinute": 174.0,
        "aerobicTrainingEffect": 3.6,
        "anaerobicTrainingEffect": 1.2,
        "activityTrainingLoad": 118.0,
        "vO2MaxValue": 52.0,
    }


def _sample_details() -> dict:
    return {
        "metricDescriptors": [
            {"metricsIndex": 0, "key": "directTimestamp"},
            {"metricsIndex": 1, "key": "directHeartRate"},
            {"metricsIndex": 2, "key": "directSpeed"},
            {"metricsIndex": 3, "key": "directRunCadence"},
            {"metricsIndex": 4, "key": "directElevation"},
        ],
        "activityDetailMetrics": [
            {"metrics": [1700000000000, 140, 3.2, 170, 100.0]},
            {"metrics": [1700000010000, 150, 3.3, 172, 102.5]},
            {"metrics": [1700000020000, 162, 3.4, 176, 105.0]},
        ],
    }


def test_extract_telemetry_samples_parses_descriptors() -> None:
    samples = extract_telemetry_samples(_sample_details())
    assert len(samples) == 3
    assert samples[0]["heart_rate"] == 140.0
    assert samples[0]["elapsed_sec"] == 0.0
    assert samples[2]["elapsed_sec"] == 20.0
    assert samples[2]["speed_mps"] == 3.4
    assert samples[2]["cadence"] == 176.0
    assert samples[2]["elevation_m"] == 105.0


def test_extract_hr_zones() -> None:
    zones = extract_hr_zones(
        [
            {"zoneNumber": 1, "zoneLowBoundary": 95, "secsInZone": 120.0},
            {"zoneNumber": 3, "zoneLowBoundary": 133, "secsInZone": 900.0},
        ]
    )
    assert len(zones) == 2
    assert zones[1]["zone_number"] == 3
    assert zones[1]["secs_in_zone"] == 900.0


def test_database_upsert_and_retrieval(tmp_path: Path) -> None:
    db_file = tmp_path / "test.db"
    with WorkoutDatabase(db_file) as db:
        act_id = db.upsert_activity(
            summary=_sample_summary(),
            details=_sample_details(),
            hr_zones=[{"zoneNumber": 2, "zoneLowBoundary": 114, "secsInZone": 600.0}],
            weather={"temp": 12, "relativeHumidity": 65},
            is_historical=False,
        )
        assert act_id == "1001"
        assert db.has_activity("1001")
        assert db.count_activities() == 1

        record = db.get_activity("1001")
        assert record is not None
        assert record.activity_name == "Morning Tempo Run"
        assert record.distance_m == 8000.0
        assert record.training_load == 118.0
        assert len(record.hr_zones) == 1

        samples = db.get_hr_samples("1001")
        assert len(samples) == 3
        assert samples[1]["heart_rate"] == 150.0

        db.upsert_daily_health("2026-12-10", {"restingHeartRate": 51, "minHeartRate": 48, "maxHeartRate": 176})
        health = db.get_daily_health("2026-12-10")
        assert health is not None
        assert health["resting_hr"] == 51


def test_get_latest_activity_filtered_by_type(tmp_path: Path) -> None:
    db_file = tmp_path / "filter.db"
    with WorkoutDatabase(db_file) as db:
        db.upsert_activity(
            summary={
                "activityId": 1,
                "activityName": "Pool Swim",
                "activityType": {"typeKey": "lap_swimming"},
                "startTimeLocal": "2026-12-08 08:00:00",
            }
        )
        db.upsert_activity(
            summary={
                "activityId": 2,
                "activityName": "Evening Run",
                "activityType": {"typeKey": "running"},
                "startTimeLocal": "2026-12-10 18:00:00",
            }
        )
        latest_swim = db.get_latest_activity(activity_type="swimming")
        assert latest_swim is not None
        assert latest_swim.activity_id == "1"
        assert db.get_latest_activity(activity_type="cycling") is None
