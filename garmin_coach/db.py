"""SQLite persistence layer for Garmin activities, telemetry samples, and coaching reports."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


SCHEMA_SQL = """
PRAGMA foreign_keys = ON;
PRAGMA journal_mode = WAL;

CREATE TABLE IF NOT EXISTS activities (
    activity_id TEXT PRIMARY KEY,
    activity_name TEXT,
    activity_type TEXT,
    sport_type TEXT,
    start_time_local TEXT,
    start_time_gmt TEXT,
    duration_sec REAL,
    elapsed_duration_sec REAL,
    moving_duration_sec REAL,
    distance_m REAL,
    elevation_gain_m REAL,
    elevation_loss_m REAL,
    calories REAL,
    average_hr REAL,
    max_hr REAL,
    min_hr REAL,
    average_speed_mps REAL,
    max_speed_mps REAL,
    average_cadence REAL,
    avg_power REAL,
    max_power REAL,
    aerobic_training_effect REAL,
    anaerobic_training_effect REAL,
    training_load REAL,
    vo2max REAL,
    raw_summary_json TEXT NOT NULL,
    raw_details_json TEXT,
    raw_splits_json TEXT,
    raw_hr_zones_json TEXT,
    raw_weather_json TEXT,
    raw_exercise_sets_json TEXT,
    fetched_at TEXT NOT NULL,
    is_historical INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_activities_start_local
    ON activities (start_time_local DESC);

CREATE TABLE IF NOT EXISTS activity_hr_samples (
    activity_id TEXT NOT NULL,
    sample_index INTEGER NOT NULL,
    timestamp_ms INTEGER,
    elapsed_sec REAL,
    heart_rate REAL,
    speed_mps REAL,
    cadence REAL,
    power_w REAL,
    elevation_m REAL,
    PRIMARY KEY (activity_id, sample_index),
    FOREIGN KEY (activity_id) REFERENCES activities (activity_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS activity_hr_zones (
    activity_id TEXT NOT NULL,
    zone_number INTEGER NOT NULL,
    zone_low_hr REAL,
    secs_in_zone REAL,
    PRIMARY KEY (activity_id, zone_number),
    FOREIGN KEY (activity_id) REFERENCES activities (activity_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS daily_health_context (
    date_str TEXT PRIMARY KEY,
    resting_hr REAL,
    min_hr REAL,
    max_hr REAL,
    raw_hr_json TEXT,
    fetched_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS coaching_reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    activity_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    model_name TEXT,
    metrics_json TEXT NOT NULL,
    report_markdown TEXT NOT NULL,
    email_sent INTEGER NOT NULL DEFAULT 0,
    email_sent_at TEXT,
    error_message TEXT,
    FOREIGN KEY (activity_id) REFERENCES activities (activity_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_coaching_reports_activity
    ON coaching_reports (activity_id, created_at DESC);

CREATE TABLE IF NOT EXISTS daily_coaching_reports (
    report_date TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    activity_ids_json TEXT NOT NULL,
    model_name TEXT,
    metrics_json TEXT NOT NULL,
    report_markdown TEXT NOT NULL,
    email_sent INTEGER NOT NULL DEFAULT 0,
    email_sent_at TEXT,
    error_message TEXT
);
"""


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _dumps_or_none(payload: Any) -> str | None:
    if payload is None:
        return None
    return json.dumps(payload, ensure_ascii=False)


def _extract_descriptor_map(details: dict[str, Any] | None) -> dict[str, int]:
    if not details:
        return {}
    descriptors = details.get("metricDescriptors") or []
    mapping: dict[str, int] = {}
    for item in descriptors:
        key = item.get("key")
        idx = item.get("metricsIndex")
        if isinstance(key, str) and isinstance(idx, int):
            mapping[key] = idx
    return mapping


def _first_present(metrics: list[Any], idx_map: dict[str, int], keys: tuple[str, ...]) -> float | None:
    for key in keys:
        idx = idx_map.get(key)
        if idx is not None and 0 <= idx < len(metrics):
            val = metrics[idx]
            if isinstance(val, (int, float)):
                return float(val)
    return None


def extract_telemetry_samples(details: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Parse Garmin activityDetailMetrics into normalized per-sample telemetry rows."""
    if not details:
        return []
    idx_map = _extract_descriptor_map(details)
    raw_samples = details.get("activityDetailMetrics") or []
    if not isinstance(raw_samples, list) or not idx_map:
        return []

    rows: list[dict[str, Any]] = []
    first_ts: float | None = None
    for sample_index, entry in enumerate(raw_samples):
        metrics = entry.get("metrics") if isinstance(entry, dict) else None
        if not isinstance(metrics, list):
            continue

        ts_val = _first_present(metrics, idx_map, ("directTimestamp", "timestamp"))
        if ts_val is not None and first_ts is None:
            first_ts = ts_val

        elapsed_sec = _first_present(
            metrics, idx_map, ("sumDuration", "sumElapsedDuration", "directDuration")
        )
        if elapsed_sec is None and ts_val is not None and first_ts is not None:
            elapsed_sec = (ts_val - first_ts) / 1000.0

        rows.append(
            {
                "sample_index": sample_index,
                "timestamp_ms": int(ts_val) if ts_val is not None else None,
                "elapsed_sec": elapsed_sec,
                "heart_rate": _first_present(metrics, idx_map, ("directHeartRate", "heartRate")),
                "speed_mps": _first_present(
                    metrics, idx_map, ("directSpeed", "speed", "directVerticalSpeed")
                ),
                "cadence": _first_present(
                    metrics,
                    idx_map,
                    ("directRunCadence", "directBikeCadence", "directSwimCadence", "cadence"),
                ),
                "power_w": _first_present(metrics, idx_map, ("directPower", "power")),
                "elevation_m": _first_present(
                    metrics, idx_map, ("directElevation", "elevation", "directCorrectedElevation")
                ),
            }
        )
    return rows


def extract_hr_zones(hr_zones_payload: Any) -> list[dict[str, Any]]:
    """Normalize Garmin hrTimeInZones response into zone rows."""
    if not isinstance(hr_zones_payload, list):
        return []
    rows: list[dict[str, Any]] = []
    for item in hr_zones_payload:
        if not isinstance(item, dict):
            continue
        zone_num = item.get("zoneNumber")
        if zone_num is None:
            continue
        rows.append(
            {
                "zone_number": int(zone_num),
                "zone_low_hr": float(item["zoneLowBoundary"])
                if item.get("zoneLowBoundary") is not None
                else None,
                "secs_in_zone": float(item["secsInZone"])
                if item.get("secsInZone") is not None
                else 0.0,
            }
        )
    return rows


@dataclass(frozen=True)
class ActivityRecord:
    """Hydrated activity row with parsed JSON payloads."""

    activity_id: str
    activity_name: str
    activity_type: str
    sport_type: str | None
    start_time_local: str | None
    start_time_gmt: str | None
    duration_sec: float | None
    elapsed_duration_sec: float | None
    moving_duration_sec: float | None
    distance_m: float | None
    elevation_gain_m: float | None
    elevation_loss_m: float | None
    calories: float | None
    average_hr: float | None
    max_hr: float | None
    min_hr: float | None
    average_speed_mps: float | None
    max_speed_mps: float | None
    average_cadence: float | None
    avg_power: float | None
    max_power: float | None
    aerobic_training_effect: float | None
    anaerobic_training_effect: float | None
    training_load: float | None
    vo2max: float | None
    is_historical: bool
    summary: dict[str, Any]
    details: dict[str, Any] | None
    splits: Any
    hr_zones: list[dict[str, Any]]
    weather: dict[str, Any] | None
    exercise_sets: Any


class WorkoutDatabase:
    """SQLite database wrapper for workout history, telemetry, and coaching reports."""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.db_path)
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(SCHEMA_SQL)

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> "WorkoutDatabase":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def has_activity(self, activity_id: str | int) -> bool:
        row = self._conn.execute(
            "SELECT 1 FROM activities WHERE activity_id = ?",
            (str(activity_id),),
        ).fetchone()
        return row is not None

    def has_coaching_report(self, activity_id: str | int) -> bool:
        row = self._conn.execute(
            "SELECT 1 FROM coaching_reports WHERE activity_id = ?",
            (str(activity_id),),
        ).fetchone()
        return row is not None

    def upsert_activity(
        self,
        summary: dict[str, Any],
        details: dict[str, Any] | None = None,
        splits: Any = None,
        hr_zones: Any = None,
        weather: dict[str, Any] | None = None,
        exercise_sets: Any = None,
        *,
        is_historical: bool = False,
    ) -> str:
        """Insert or update an activity and its normalized HR samples and HR zones."""
        activity_id = str(summary["activityId"])
        activity_type_obj = summary.get("activityType") or {}
        activity_type = activity_type_obj.get("typeKey") or summary.get("activityTypeDTO", {}).get("typeKey") or "unknown"

        # Detailed endpoint (/activity/{id}) nests core metrics under summaryDTO,
        # while list endpoint (/activities/search) places them at top level.
        metric_src = summary.get("summaryDTO") if isinstance(summary.get("summaryDTO"), dict) else summary
        if isinstance(summary.get("summaryDTO"), dict) and not activity_type_obj:
            activity_type = (summary.get("activityTypeDTO") or {}).get("typeKey") or "unknown"

        avg_cadence = (
            metric_src.get("averageRunningCadenceInStepsPerMinute")
            or metric_src.get("averageBikingCadenceInRevPerMinute")
            or metric_src.get("averageSwimCadenceInStrokesPerMinute")
            or summary.get("averageRunningCadenceInStepsPerMinute")
            or summary.get("averageBikingCadenceInRevPerMinute")
        )

        with self._conn:
            self._conn.execute(
                """
                INSERT INTO activities (
                    activity_id, activity_name, activity_type, sport_type,
                    start_time_local, start_time_gmt,
                    duration_sec, elapsed_duration_sec, moving_duration_sec,
                    distance_m, elevation_gain_m, elevation_loss_m, calories,
                    average_hr, max_hr, min_hr,
                    average_speed_mps, max_speed_mps, average_cadence,
                    avg_power, max_power,
                    aerobic_training_effect, anaerobic_training_effect, training_load, vo2max,
                    raw_summary_json, raw_details_json, raw_splits_json,
                    raw_hr_zones_json, raw_weather_json, raw_exercise_sets_json,
                    fetched_at, is_historical
                ) VALUES (
                    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
                )
                ON CONFLICT(activity_id) DO UPDATE SET
                    activity_name = excluded.activity_name,
                    activity_type = excluded.activity_type,
                    sport_type = excluded.sport_type,
                    start_time_local = excluded.start_time_local,
                    start_time_gmt = excluded.start_time_gmt,
                    duration_sec = excluded.duration_sec,
                    elapsed_duration_sec = excluded.elapsed_duration_sec,
                    moving_duration_sec = excluded.moving_duration_sec,
                    distance_m = excluded.distance_m,
                    elevation_gain_m = excluded.elevation_gain_m,
                    elevation_loss_m = excluded.elevation_loss_m,
                    calories = excluded.calories,
                    average_hr = excluded.average_hr,
                    max_hr = excluded.max_hr,
                    min_hr = excluded.min_hr,
                    average_speed_mps = excluded.average_speed_mps,
                    max_speed_mps = excluded.max_speed_mps,
                    average_cadence = excluded.average_cadence,
                    avg_power = excluded.avg_power,
                    max_power = excluded.max_power,
                    aerobic_training_effect = excluded.aerobic_training_effect,
                    anaerobic_training_effect = excluded.anaerobic_training_effect,
                    training_load = excluded.training_load,
                    vo2max = excluded.vo2max,
                    raw_summary_json = excluded.raw_summary_json,
                    raw_details_json = COALESCE(excluded.raw_details_json, activities.raw_details_json),
                    raw_splits_json = COALESCE(excluded.raw_splits_json, activities.raw_splits_json),
                    raw_hr_zones_json = COALESCE(excluded.raw_hr_zones_json, activities.raw_hr_zones_json),
                    raw_weather_json = COALESCE(excluded.raw_weather_json, activities.raw_weather_json),
                    raw_exercise_sets_json = COALESCE(excluded.raw_exercise_sets_json, activities.raw_exercise_sets_json),
                    fetched_at = excluded.fetched_at,
                    is_historical = CASE
                        WHEN activities.is_historical = 0 THEN 0
                        ELSE excluded.is_historical
                    END
                """,
                (
                    activity_id,
                    summary.get("activityName") or metric_src.get("activityName") or "Workout",
                    activity_type,
                    str(summary.get("sportTypeId") or ""),
                    metric_src.get("startTimeLocal") or summary.get("startTimeLocal"),
                    metric_src.get("startTimeGMT") or summary.get("startTimeGMT"),
                    metric_src.get("duration") or summary.get("duration"),
                    metric_src.get("elapsedDuration") or summary.get("elapsedDuration"),
                    metric_src.get("movingDuration") or summary.get("movingDuration"),
                    metric_src.get("distance") or summary.get("distance"),
                    metric_src.get("elevationGain") or summary.get("elevationGain"),
                    metric_src.get("elevationLoss") or summary.get("elevationLoss"),
                    metric_src.get("calories") or summary.get("calories"),
                    metric_src.get("averageHR") or summary.get("averageHR"),
                    metric_src.get("maxHR") or summary.get("maxHR"),
                    metric_src.get("minHR") or summary.get("minHR"),
                    metric_src.get("averageSpeed") or summary.get("averageSpeed"),
                    metric_src.get("maxSpeed") or summary.get("maxSpeed"),
                    avg_cadence,
                    metric_src.get("avgPower") or summary.get("avgPower"),
                    metric_src.get("maxPower") or summary.get("maxPower"),
                    metric_src.get("trainingEffect") or summary.get("aerobicTrainingEffect"),
                    metric_src.get("anaerobicTrainingEffect") or summary.get("anaerobicTrainingEffect"),
                    metric_src.get("activityTrainingLoad") or summary.get("activityTrainingLoad"),
                    summary.get("vO2MaxValue") or metric_src.get("vO2MaxValue"),
                    json.dumps(summary, ensure_ascii=False),
                    _dumps_or_none(details),
                    _dumps_or_none(splits),
                    _dumps_or_none(hr_zones),
                    _dumps_or_none(weather),
                    _dumps_or_none(exercise_sets),
                    _utc_now_iso(),
                    1 if is_historical else 0,
                ),
            )

            samples = extract_telemetry_samples(details)
            if samples:
                self._conn.execute(
                    "DELETE FROM activity_hr_samples WHERE activity_id = ?",
                    (activity_id,),
                )
                self._conn.executemany(
                    """
                    INSERT INTO activity_hr_samples (
                        activity_id, sample_index, timestamp_ms, elapsed_sec,
                        heart_rate, speed_mps, cadence, power_w, elevation_m
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        (
                            activity_id,
                            s["sample_index"],
                            s["timestamp_ms"],
                            s["elapsed_sec"],
                            s["heart_rate"],
                            s["speed_mps"],
                            s["cadence"],
                            s["power_w"],
                            s["elevation_m"],
                        )
                        for s in samples
                    ],
                )

            zone_rows = extract_hr_zones(hr_zones)
            if zone_rows:
                self._conn.execute(
                    "DELETE FROM activity_hr_zones WHERE activity_id = ?",
                    (activity_id,),
                )
                self._conn.executemany(
                    """
                    INSERT INTO activity_hr_zones (
                        activity_id, zone_number, zone_low_hr, secs_in_zone
                    ) VALUES (?, ?, ?, ?)
                    """,
                    [
                        (
                            activity_id,
                            z["zone_number"],
                            z["zone_low_hr"],
                            z["secs_in_zone"],
                        )
                        for z in zone_rows
                    ],
                )

        return activity_id

    def upsert_daily_health(self, date_str: str, hr_payload: dict[str, Any] | None) -> None:
        if not hr_payload:
            return
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO daily_health_context (
                    date_str, resting_hr, min_hr, max_hr, raw_hr_json, fetched_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(date_str) DO UPDATE SET
                    resting_hr = excluded.resting_hr,
                    min_hr = excluded.min_hr,
                    max_hr = excluded.max_hr,
                    raw_hr_json = excluded.raw_hr_json,
                    fetched_at = excluded.fetched_at
                """,
                (
                    date_str,
                    hr_payload.get("restingHeartRate"),
                    hr_payload.get("minHeartRate"),
                    hr_payload.get("maxHeartRate"),
                    json.dumps(hr_payload, ensure_ascii=False),
                    _utc_now_iso(),
                ),
            )

    def get_daily_health(self, date_str: str) -> dict[str, Any] | None:
        row = self._conn.execute(
            "SELECT * FROM daily_health_context WHERE date_str = ?",
            (date_str,),
        ).fetchone()
        return dict(row) if row else None

    def get_activity(self, activity_id: str | int) -> ActivityRecord | None:
        row = self._conn.execute(
            "SELECT * FROM activities WHERE activity_id = ?",
            (str(activity_id),),
        ).fetchone()
        if not row:
            return None
        return self._row_to_record(row)

    def get_latest_activity(self, *, activity_type: str | None = None) -> ActivityRecord | None:
        if activity_type:
            pattern = f"%{activity_type.strip().lower()}%"
            row = self._conn.execute(
                """
                SELECT * FROM activities
                WHERE LOWER(activity_type) LIKE ? OR LOWER(activity_name) LIKE ?
                ORDER BY start_time_local DESC, activity_id DESC
                LIMIT 1
                """,
                (pattern, pattern),
            ).fetchone()
        else:
            row = self._conn.execute(
                "SELECT * FROM activities ORDER BY start_time_local DESC, activity_id DESC LIMIT 1"
            ).fetchone()
        if not row:
            return None
        return self._row_to_record(row)

    def get_recent_activities(
        self,
        *,
        before_start_local: str | None = None,
        exclude_activity_id: str | None = None,
        limit: int = 50,
    ) -> list[ActivityRecord]:
        clauses: list[str] = []
        params: list[Any] = []
        if before_start_local is not None:
            clauses.append("start_time_local <= ?")
            params.append(before_start_local)
        if exclude_activity_id is not None:
            clauses.append("activity_id != ?")
            params.append(str(exclude_activity_id))
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = self._conn.execute(
            f"""
            SELECT * FROM activities
            {where_sql}
            ORDER BY start_time_local DESC, activity_id DESC
            LIMIT ?
            """,
            (*params, limit),
        ).fetchall()
        return [self._row_to_record(row) for row in rows]

    def get_hr_samples(self, activity_id: str | int) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            """
            SELECT sample_index, timestamp_ms, elapsed_sec, heart_rate, speed_mps, cadence, power_w, elevation_m
            FROM activity_hr_samples
            WHERE activity_id = ?
            ORDER BY sample_index ASC
            """,
            (str(activity_id),),
        ).fetchall()
        return [dict(r) for r in rows]

    def save_coaching_report(
        self,
        activity_id: str | int,
        model_name: str,
        metrics: dict[str, Any],
        report_markdown: str,
        *,
        email_sent: bool = False,
        error_message: str | None = None,
    ) -> int:
        now = _utc_now_iso()
        with self._conn:
            cursor = self._conn.execute(
                """
                INSERT INTO coaching_reports (
                    activity_id, created_at, model_name, metrics_json,
                    report_markdown, email_sent, email_sent_at, error_message
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(activity_id),
                    now,
                    model_name,
                    json.dumps(metrics, ensure_ascii=False),
                    report_markdown,
                    1 if email_sent else 0,
                    now if email_sent else None,
                    error_message,
                ),
            )
            return int(cursor.lastrowid)

    def mark_report_email_status(
        self, report_id: int, *, email_sent: bool, error_message: str | None = None
    ) -> None:
        now = _utc_now_iso()
        with self._conn:
            self._conn.execute(
                """
                UPDATE coaching_reports
                SET email_sent = ?, email_sent_at = ?, error_message = ?
                WHERE id = ?
                """,
                (1 if email_sent else 0, now if email_sent else None, error_message, report_id),
            )

    def get_activities_by_date(self, date_str: str) -> list[ActivityRecord]:
        """Return all stored activities occurring on a local date (YYYY-MM-DD), chronological order."""
        rows = self._conn.execute(
            """
            SELECT * FROM activities
            WHERE substr(start_time_local, 1, 10) = ?
            ORDER BY start_time_local ASC, activity_id ASC
            """,
            (date_str,),
        ).fetchall()
        return [self._row_to_record(row) for row in rows]

    def has_daily_email_sent(self, report_date: str) -> bool:
        """Return True if a daily coaching email has already been sent for report_date."""
        row = self._conn.execute(
            "SELECT 1 FROM daily_coaching_reports WHERE report_date = ? AND email_sent = 1",
            (report_date,),
        ).fetchone()
        return row is not None

    def save_daily_coaching_report(
        self,
        report_date: str,
        activity_ids: list[str],
        model_name: str,
        metrics: dict[str, Any],
        report_markdown: str,
        *,
        email_sent: bool = False,
        error_message: str | None = None,
    ) -> None:
        now = _utc_now_iso()
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO daily_coaching_reports (
                    report_date, created_at, activity_ids_json, model_name,
                    metrics_json, report_markdown, email_sent, email_sent_at, error_message
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(report_date) DO UPDATE SET
                    created_at = excluded.created_at,
                    activity_ids_json = excluded.activity_ids_json,
                    model_name = excluded.model_name,
                    metrics_json = excluded.metrics_json,
                    report_markdown = excluded.report_markdown,
                    email_sent = CASE
                        WHEN daily_coaching_reports.email_sent = 1 THEN 1
                        ELSE excluded.email_sent
                    END,
                    email_sent_at = COALESCE(daily_coaching_reports.email_sent_at, excluded.email_sent_at),
                    error_message = excluded.error_message
                """,
                (
                    report_date,
                    now,
                    json.dumps(activity_ids, ensure_ascii=False),
                    model_name,
                    json.dumps(metrics, ensure_ascii=False),
                    report_markdown,
                    1 if email_sent else 0,
                    now if email_sent else None,
                    error_message,
                ),
            )

    def mark_daily_report_email_status(
        self, report_date: str, *, email_sent: bool, error_message: str | None = None
    ) -> None:
        now = _utc_now_iso()
        with self._conn:
            self._conn.execute(
                """
                UPDATE daily_coaching_reports
                SET email_sent = ?, email_sent_at = ?, error_message = ?
                WHERE report_date = ?
                """,
                (1 if email_sent else 0, now if email_sent else None, error_message, report_date),
            )

    def count_activities(self) -> int:
        row = self._conn.execute("SELECT COUNT(*) AS cnt FROM activities").fetchone()
        return int(row["cnt"]) if row else 0

    def _row_to_record(self, row: sqlite3.Row) -> ActivityRecord:
        hr_zones_raw = json.loads(row["raw_hr_zones_json"]) if row["raw_hr_zones_json"] else []
        return ActivityRecord(
            activity_id=row["activity_id"],
            activity_name=row["activity_name"] or "Workout",
            activity_type=row["activity_type"] or "unknown",
            sport_type=row["sport_type"],
            start_time_local=row["start_time_local"],
            start_time_gmt=row["start_time_gmt"],
            duration_sec=row["duration_sec"],
            elapsed_duration_sec=row["elapsed_duration_sec"],
            moving_duration_sec=row["moving_duration_sec"],
            distance_m=row["distance_m"],
            elevation_gain_m=row["elevation_gain_m"],
            elevation_loss_m=row["elevation_loss_m"],
            calories=row["calories"],
            average_hr=row["average_hr"],
            max_hr=row["max_hr"],
            min_hr=row["min_hr"],
            average_speed_mps=row["average_speed_mps"],
            max_speed_mps=row["max_speed_mps"],
            average_cadence=row["average_cadence"],
            avg_power=row["avg_power"],
            max_power=row["max_power"],
            aerobic_training_effect=row["aerobic_training_effect"],
            anaerobic_training_effect=row["anaerobic_training_effect"],
            training_load=row["training_load"],
            vo2max=row["vo2max"],
            is_historical=bool(row["is_historical"]),
            summary=json.loads(row["raw_summary_json"]),
            details=json.loads(row["raw_details_json"]) if row["raw_details_json"] else None,
            splits=json.loads(row["raw_splits_json"]) if row["raw_splits_json"] else None,
            hr_zones=extract_hr_zones(hr_zones_raw),
            weather=json.loads(row["raw_weather_json"]) if row["raw_weather_json"] else None,
            exercise_sets=json.loads(row["raw_exercise_sets_json"]) if row["raw_exercise_sets_json"] else None,
        )
