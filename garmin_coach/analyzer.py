"""Quantitative workout and historical training-load analyzer."""

from __future__ import annotations

from datetime import datetime
from statistics import median
from typing import Any

from .config import AppConfig
from .db import ActivityRecord, WorkoutDatabase


def _parse_iso_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    cleaned = value.strip().replace("Z", "+00:00")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(cleaned[:19], fmt)
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(cleaned)
    except ValueError:
        return None


def _format_duration(seconds: float | None) -> str | None:
    if seconds is None or seconds < 0:
        return None
    total = int(round(seconds))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def _pace_min_per_km(speed_mps: float | None) -> str | None:
    if speed_mps is None or speed_mps <= 0.1:
        return None
    sec_per_km = 1000.0 / speed_mps
    minutes, secs = divmod(int(round(sec_per_km)), 60)
    return f"{minutes}:{secs:02d} /km"


def _compute_hr_sample_stats(
    samples: list[dict[str, Any]],
    max_hr_ref: float | None,
) -> dict[str, Any]:
    hr_points = [s for s in samples if isinstance(s.get("heart_rate"), (int, float)) and s["heart_rate"] > 0]
    if not hr_points:
        return {"sample_count": 0}

    hrs = [float(s["heart_rate"]) for s in hr_points]
    sorted_hrs = sorted(hrs)
    p95_idx = min(len(sorted_hrs) - 1, int(0.95 * (len(sorted_hrs) - 1)))

    stats: dict[str, Any] = {
        "sample_count": len(hr_points),
        "hr_min_sampled": round(min(hrs), 1),
        "hr_median_sampled": round(median(hrs), 1),
        "hr_avg_sampled": round(sum(hrs) / len(hrs), 1),
        "hr_p95_sampled": round(sorted_hrs[p95_idx], 1),
        "hr_max_sampled": round(max(hrs), 1),
    }

    # First-half vs second-half cardiac drift and aerobic decoupling (when speed > 0).
    if len(hr_points) >= 10:
        mid = len(hr_points) // 2
        first_half = hr_points[:mid]
        second_half = hr_points[mid:]
        hr_1 = sum(float(s["heart_rate"]) for s in first_half) / len(first_half)
        hr_2 = sum(float(s["heart_rate"]) for s in second_half) / len(second_half)
        stats["first_half_avg_hr"] = round(hr_1, 1)
        stats["second_half_avg_hr"] = round(hr_2, 1)
        stats["hr_drift_pct"] = round(((hr_2 - hr_1) / hr_1) * 100.0, 2) if hr_1 > 0 else None

        def _valid_speeds(items: list[dict[str, Any]]) -> list[float]:
            return [
                float(s["speed_mps"])
                for s in items
                if isinstance(s.get("speed_mps"), (int, float)) and s["speed_mps"] > 0.3
            ]

        spd_1_vals = _valid_speeds(first_half)
        spd_2_vals = _valid_speeds(second_half)
        if spd_1_vals and spd_2_vals and hr_1 > 0 and hr_2 > 0:
            ef_1 = (sum(spd_1_vals) / len(spd_1_vals)) / hr_1
            ef_2 = (sum(spd_2_vals) / len(spd_2_vals)) / hr_2
            if ef_1 > 0:
                decoupling_pct = ((ef_1 - ef_2) / ef_1) * 100.0
                stats["aerobic_decoupling_pct"] = round(decoupling_pct, 2)

    if max_hr_ref and max_hr_ref > 0:
        zone_bounds = [
            (1, 0.50, 0.60),
            (2, 0.60, 0.70),
            (3, 0.70, 0.80),
            (4, 0.80, 0.90),
            (5, 0.90, 1.50),
        ]
        counts = {z: 0 for z, _, _ in zone_bounds}
        for hr in hrs:
            pct = hr / max_hr_ref
            for z, lo, hi in zone_bounds:
                if lo <= pct < hi:
                    counts[z] += 1
                    break
        total = len(hrs)
        stats["estimated_hr_zone_pct"] = {
            f"Z{z}": round((cnt / total) * 100.0, 1) for z, cnt in counts.items()
        }

    return stats


def _summarize_splits(splits_payload: Any, max_laps: int = 12) -> list[dict[str, Any]]:
    if not isinstance(splits_payload, dict):
        return []
    laps = splits_payload.get("lapDTOs")
    if not isinstance(laps, list):
        return []
    summarized: list[dict[str, Any]] = []
    for idx, lap in enumerate(laps[:max_laps], start=1):
        if not isinstance(lap, dict):
            continue
        spd = lap.get("averageSpeed")
        summarized.append(
            {
                "lap": lap.get("lapIndex") or idx,
                "distance_km": round(lap["distance"] / 1000.0, 2)
                if isinstance(lap.get("distance"), (int, float))
                else None,
                "duration": _format_duration(lap.get("duration")),
                "pace_per_km": _pace_min_per_km(spd),
                "avg_hr": round(lap["averageHR"], 1)
                if isinstance(lap.get("averageHR"), (int, float))
                else None,
                "max_hr": round(lap["maxHR"], 1)
                if isinstance(lap.get("maxHR"), (int, float))
                else None,
                "elevation_gain_m": lap.get("elevationGain"),
            }
        )
    return summarized


def _summarize_zones(hr_zones: list[dict[str, Any]]) -> list[dict[str, Any]]:
    total_secs = sum(float(z.get("secs_in_zone") or 0.0) for z in hr_zones)
    if total_secs <= 0:
        return []
    result: list[dict[str, Any]] = []
    for z in sorted(hr_zones, key=lambda item: item["zone_number"]):
        secs = float(z.get("secs_in_zone") or 0.0)
        result.append(
            {
                "zone": z["zone_number"],
                "low_hr": z.get("zone_low_hr"),
                "duration": _format_duration(secs),
                "pct": round((secs / total_secs) * 100.0, 1),
            }
        )
    return result


def _build_historical_context(
    target: ActivityRecord,
    recent_activities: list[ActivityRecord],
) -> dict[str, Any]:
    target_dt = _parse_iso_dt(target.start_time_local)
    if target_dt is None:
        return {"prior_workouts_count": len(recent_activities)}

    last_7d: list[ActivityRecord] = []
    last_28d: list[ActivityRecord] = []
    same_sport: list[ActivityRecord] = []
    min_days_gap: float | None = None

    for act in recent_activities:
        act_dt = _parse_iso_dt(act.start_time_local)
        if act_dt is None:
            continue
        delta_days = (target_dt - act_dt).total_seconds() / 86400.0
        if delta_days < 0:
            continue
        if min_days_gap is None or delta_days < min_days_gap:
            min_days_gap = delta_days
        if delta_days <= 7.0:
            last_7d.append(act)
        if delta_days <= 28.0:
            last_28d.append(act)
        if act.activity_type == target.activity_type:
            same_sport.append(act)

    def _agg(items: list[ActivityRecord]) -> dict[str, Any]:
        dur_h = sum((a.duration_sec or 0.0) for a in items) / 3600.0
        dist_km = sum((a.distance_m or 0.0) for a in items) / 1000.0
        loads = [a.training_load for a in items if isinstance(a.training_load, (int, float))]
        return {
            "sessions": len(items),
            "duration_hours": round(dur_h, 2),
            "distance_km": round(dist_km, 2),
            "total_training_load": round(sum(loads), 1) if loads else None,
        }

    agg_7d = _agg(last_7d)
    agg_28d = _agg(last_28d)

    acwr: float | None = None
    if agg_7d["total_training_load"] and agg_28d["total_training_load"]:
        chronic_weekly = agg_28d["total_training_load"] / 4.0
        if chronic_weekly > 0:
            acwr = round(agg_7d["total_training_load"] / chronic_weekly, 2)
    elif agg_7d["duration_hours"] > 0 and agg_28d["duration_hours"] > 0:
        chronic_weekly_h = agg_28d["duration_hours"] / 4.0
        if chronic_weekly_h > 0:
            acwr = round(agg_7d["duration_hours"] / chronic_weekly_h, 2)

    same_sport_recent = same_sport[:10]
    same_sport_hrs = [a.average_hr for a in same_sport_recent if a.average_hr]
    same_sport_spds = [a.average_speed_mps for a in same_sport_recent if a.average_speed_mps]
    same_sport_durs = [a.duration_sec for a in same_sport_recent if a.duration_sec]

    return {
        "days_since_previous_workout": round(min_days_gap, 1) if min_days_gap is not None else None,
        "rolling_7d": agg_7d,
        "rolling_28d": agg_28d,
        "acute_to_chronic_ratio": acwr,
        "same_sport_baseline": {
            "activity_type": target.activity_type,
            "sample_sessions": len(same_sport_recent),
            "avg_duration": _format_duration(
                sum(same_sport_durs) / len(same_sport_durs) if same_sport_durs else None
            ),
            "avg_hr": round(sum(same_sport_hrs) / len(same_sport_hrs), 1)
            if same_sport_hrs
            else None,
            "avg_pace_per_km": _pace_min_per_km(
                sum(same_sport_spds) / len(same_sport_spds) if same_sport_spds else None
            ),
        },
    }


def _build_session_detail(
    db: WorkoutDatabase,
    activity: ActivityRecord,
    config: AppConfig,
    resting_hr: float | None,
) -> dict[str, Any]:
    """Assemble quantitative metrics, HR telemetry, zones, and splits for one session."""
    samples = db.get_hr_samples(activity.activity_id)
    max_hr_ref = float(config.athlete_max_hr) if config.athlete_max_hr else activity.max_hr
    telemetry = _compute_hr_sample_stats(samples, max_hr_ref=max_hr_ref)

    hrr_pct: float | None = None
    if activity.average_hr and max_hr_ref and resting_hr and max_hr_ref > resting_hr:
        hrr_pct = round(
            ((activity.average_hr - resting_hr) / (max_hr_ref - resting_hr)) * 100.0, 1
        )

    distance_km = round(activity.distance_m / 1000.0, 2) if activity.distance_m else None
    avg_speed_kmh = (
        round(activity.average_speed_mps * 3.6, 2) if activity.average_speed_mps else None
    )

    weather_summary = None
    if activity.weather:
        weather_summary = {
            "temp_c": activity.weather.get("temp"),
            "apparent_temp_c": activity.weather.get("apparentTemp"),
            "humidity_pct": activity.weather.get("relativeHumidity"),
            "wind_speed_mps": activity.weather.get("windSpeed"),
            "condition": (activity.weather.get("weatherTypeDTO") or {}).get("desc"),
        }

    return {
        "workout": {
            "activity_id": activity.activity_id,
            "name": activity.activity_name,
            "type": activity.activity_type,
            "start_time_local": activity.start_time_local,
            "duration": _format_duration(activity.duration_sec),
            "duration_sec": activity.duration_sec,
            "moving_duration": _format_duration(activity.moving_duration_sec),
            "distance_km": distance_km,
            "pace_per_km": _pace_min_per_km(activity.average_speed_mps),
            "avg_speed_kmh": avg_speed_kmh,
            "elevation_gain_m": activity.elevation_gain_m,
            "elevation_loss_m": activity.elevation_loss_m,
            "calories": activity.calories,
            "average_hr": activity.average_hr,
            "max_hr": activity.max_hr,
            "min_hr": activity.min_hr,
            "pct_max_hr": round((activity.average_hr / max_hr_ref) * 100.0, 1)
            if activity.average_hr and max_hr_ref
            else None,
            "pct_hr_reserve": hrr_pct,
            "average_cadence": activity.average_cadence,
            "avg_power_w": activity.avg_power,
            "max_power_w": activity.max_power,
            "aerobic_training_effect": activity.aerobic_training_effect,
            "anaerobic_training_effect": activity.anaerobic_training_effect,
            "training_load": activity.training_load,
            "vo2max": activity.vo2max,
        },
        "hr_telemetry": telemetry,
        "garmin_hr_zones": _summarize_zones(activity.hr_zones),
        "splits": _summarize_splits(activity.splits),
        "weather": weather_summary,
    }


def build_workout_analysis_payload(
    db: WorkoutDatabase,
    activity: ActivityRecord,
    config: AppConfig,
) -> dict[str, Any]:
    """Assemble quantitative workout metrics, HR telemetry analysis, and historical context."""
    activity_date = activity.start_time_local[:10] if activity.start_time_local else None
    daily_health = db.get_daily_health(activity_date) if activity_date else None
    resting_hr = (
        daily_health.get("resting_hr")
        if daily_health and daily_health.get("resting_hr")
        else config.athlete_resting_hr
    )

    session = _build_session_detail(db, activity, config, resting_hr)
    prior = db.get_recent_activities(
        before_start_local=activity.start_time_local,
        exclude_activity_id=activity.activity_id,
        limit=100,
    )
    history = _build_historical_context(activity, prior)

    return {
        "athlete_profile": {
            "goal": config.athlete_goal,
            "configured_max_hr": config.athlete_max_hr,
            "resting_hr": resting_hr,
        },
        **session,
        "daily_health": {
            "date": activity_date,
            "resting_hr": daily_health.get("resting_hr") if daily_health else None,
            "min_hr": daily_health.get("min_hr") if daily_health else None,
            "max_hr": daily_health.get("max_hr") if daily_health else None,
        },
        "history": history,
    }


def build_daily_analysis_payload(
    db: WorkoutDatabase,
    date_str: str,
    activities: list[ActivityRecord],
    config: AppConfig,
) -> dict[str, Any]:
    """Aggregate all workouts on date_str into a unified daily coaching payload."""
    if not activities:
        raise ValueError(f"Cannot build daily payload for {date_str} with zero activities.")

    ordered = sorted(
        activities,
        key=lambda a: (a.start_time_local or "", a.activity_id),
    )
    daily_health = db.get_daily_health(date_str)
    resting_hr = (
        daily_health.get("resting_hr")
        if daily_health and daily_health.get("resting_hr")
        else config.athlete_resting_hr
    )

    sessions = [_build_session_detail(db, act, config, resting_hr) for act in ordered]

    total_dur_sec = sum((a.duration_sec or 0.0) for a in ordered)
    total_moving_sec = sum((a.moving_duration_sec or 0.0) for a in ordered)
    total_dist_m = sum((a.distance_m or 0.0) for a in ordered)
    total_elev_m = sum((a.elevation_gain_m or 0.0) for a in ordered)
    calories_vals = [a.calories for a in ordered if isinstance(a.calories, (int, float))]
    load_vals = [a.training_load for a in ordered if isinstance(a.training_load, (int, float))]
    max_hr_vals = [a.max_hr for a in ordered if isinstance(a.max_hr, (int, float))]

    weighted_hr_num = 0.0
    weighted_hr_den = 0.0
    for a in ordered:
        if isinstance(a.average_hr, (int, float)) and a.average_hr > 0:
            weight = a.duration_sec if isinstance(a.duration_sec, (int, float)) and a.duration_sec > 0 else 1.0
            weighted_hr_num += a.average_hr * weight
            weighted_hr_den += weight
    weighted_avg_hr = round(weighted_hr_num / weighted_hr_den, 1) if weighted_hr_den > 0 else None

    # Exclude all activities from date_str when computing prior 7d/28d/baselines.
    all_before = db.get_recent_activities(
        before_start_local=f"{date_str}T23:59:59.999",
        limit=120,
    )
    day_ids = {a.activity_id for a in ordered}
    prior = [a for a in all_before if a.activity_id not in day_ids]

    latest_act = ordered[-1]
    history = _build_historical_context(latest_act, prior)

    # Also compute per-sport baselines for every sport practiced today.
    seen_sports: list[str] = []
    for a in ordered:
        if a.activity_type not in seen_sports:
            seen_sports.append(a.activity_type)

    sport_baselines: dict[str, Any] = {}
    for sport in seen_sports:
        same = [a for a in prior if a.activity_type == sport][:10]
        hrs = [a.average_hr for a in same if a.average_hr]
        spds = [a.average_speed_mps for a in same if a.average_speed_mps]
        durs = [a.duration_sec for a in same if a.duration_sec]
        sport_baselines[sport] = {
            "sample_sessions": len(same),
            "avg_duration": _format_duration(sum(durs) / len(durs) if durs else None),
            "avg_hr": round(sum(hrs) / len(hrs), 1) if hrs else None,
            "avg_pace_per_km": _pace_min_per_km(sum(spds) / len(spds) if spds else None),
        }
    history["same_sport_baselines"] = sport_baselines

    sport_names = [a.activity_name for a in ordered]
    return {
        "athlete_profile": {
            "goal": config.athlete_goal,
            "configured_max_hr": config.athlete_max_hr,
            "resting_hr": resting_hr,
        },
        "daily_summary": {
            "date": date_str,
            "session_count": len(ordered),
            "activity_ids": [a.activity_id for a in ordered],
            "session_names": sport_names,
            "sport_types": seen_sports,
            "total_duration": _format_duration(total_dur_sec),
            "total_duration_sec": round(total_dur_sec, 1),
            "total_moving_duration": _format_duration(total_moving_sec) if total_moving_sec > 0 else None,
            "total_distance_km": round(total_dist_m / 1000.0, 2) if total_dist_m > 0 else None,
            "total_elevation_gain_m": round(total_elev_m, 1) if total_elev_m > 0 else None,
            "total_calories": round(sum(calories_vals), 0) if calories_vals else None,
            "total_training_load": round(sum(load_vals), 1) if load_vals else None,
            "weighted_avg_hr": weighted_avg_hr,
            "max_hr": max(max_hr_vals) if max_hr_vals else None,
        },
        "sessions": sessions,
        "daily_health": {
            "date": date_str,
            "resting_hr": daily_health.get("resting_hr") if daily_health else None,
            "min_hr": daily_health.get("min_hr") if daily_health else None,
            "max_hr": daily_health.get("max_hr") if daily_health else None,
        },
        "history": history,
    }
