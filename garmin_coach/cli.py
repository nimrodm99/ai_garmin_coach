"""Command-line interface for daily Garmin workout extraction, backfill, and coaching."""

from __future__ import annotations

import argparse
from datetime import datetime
import logging
import sys
import time
from pathlib import Path
from typing import Sequence

from garminconnect import GarminConnectConnectionError, GarminConnectTooManyRequestsError

from .analyzer import build_daily_analysis_payload, build_workout_analysis_payload
from .coach import generate_coaching_insights
from .config import AppConfig
from .db import ActivityRecord, WorkoutDatabase
from .garmin_client import GarminExtractor
from .notifier import save_local_report, send_email_report

logger = logging.getLogger("garmin_coach")


def _configure_logging(verbose: bool) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


def _ingest_activity(
    extractor: GarminExtractor,
    db: WorkoutDatabase,
    stub: dict,
    *,
    is_historical: bool,
    fetch_details: bool = True,
) -> str:
    if fetch_details:
        start_local = stub.get("startTimeLocal")
        date_str = str(start_local)[:10] if start_local else None
        need_daily_hr = not (date_str and db.get_daily_health(date_str) is not None)
        extracted = extractor.fetch_full_activity(stub, include_daily_hr=need_daily_hr)
        if extracted.activity_date and extracted.daily_hr:
            db.upsert_daily_health(extracted.activity_date, extracted.daily_hr)
        return db.upsert_activity(
            summary=extracted.summary,
            details=extracted.details,
            splits=extracted.splits,
            hr_zones=extracted.hr_zones,
            weather=extracted.weather,
            exercise_sets=extracted.exercise_sets,
            is_historical=is_historical,
        )
    return db.upsert_activity(summary=stub, is_historical=is_historical)


def _analyze_and_notify(
    db: WorkoutDatabase,
    activity: ActivityRecord,
    config: AppConfig,
    *,
    use_ai: bool,
    send_email: bool,
) -> int:
    payload = build_workout_analysis_payload(db, activity, config)
    report_md, model_used = generate_coaching_insights(payload, config, use_ai=use_ai)
    local_path = save_local_report(config.reports_dir, payload, report_md)
    logger.info("Saved local coaching report: %s", local_path)

    report_id = db.save_coaching_report(
        activity_id=activity.activity_id,
        model_name=model_used,
        metrics=payload,
        report_markdown=report_md,
        email_sent=False,
    )

    if send_email:
        try:
            send_email_report(config, payload, report_md)
            db.mark_report_email_status(report_id, email_sent=True)
            logger.info("Emailed coaching report for activity %s to %s", activity.activity_id, config.email_to)
        except Exception as exc:
            db.mark_report_email_status(report_id, email_sent=False, error_message=str(exc))
            logger.error("Failed to send email for activity %s: %s", activity.activity_id, exc)
            raise
    else:
        print(f"\n--- Coaching Report ({activity.activity_name}) ---\n")
        print(report_md)

    return report_id


def _analyze_daily_and_notify(
    db: WorkoutDatabase,
    report_date: str,
    activities: list[ActivityRecord],
    config: AppConfig,
    *,
    use_ai: bool,
    send_email: bool,
) -> None:
    payload = build_daily_analysis_payload(db, report_date, activities, config)
    report_md, model_used = generate_coaching_insights(payload, config, use_ai=use_ai)
    local_path = save_local_report(config.reports_dir, payload, report_md)
    logger.info("Saved local daily coaching report: %s", local_path)

    activity_ids = [a.activity_id for a in activities]
    db.save_daily_coaching_report(
        report_date=report_date,
        activity_ids=activity_ids,
        model_name=model_used,
        metrics=payload,
        report_markdown=report_md,
        email_sent=False,
    )

    if send_email:
        try:
            send_email_report(config, payload, report_md)
            db.mark_daily_report_email_status(report_date, email_sent=True)
            logger.info(
                "Emailed daily coaching report for %s (%d workout(s)) to %s",
                report_date,
                len(activities),
                config.email_to,
            )
        except Exception as exc:
            db.mark_daily_report_email_status(report_date, email_sent=False, error_message=str(exc))
            logger.error("Failed to send daily email for %s: %s", report_date, exc)
            raise
    else:
        print(f"\n--- Daily Coaching Report ({report_date}, {len(activities)} workout(s)) ---\n")
        print(report_md)


def cmd_login(config: AppConfig) -> int:
    extractor = GarminExtractor.from_config(config)
    extractor.login(interactive_mfa=True)
    print(f"Login successful. Tokens saved in: {config.garmin_token_dir.resolve()}")
    return 0


def cmd_daily(
    config: AppConfig,
    *,
    check_limit: int,
    dry_run: bool,
    no_ai: bool,
    send_after_hour: int | None = None,
) -> int:
    extractor = GarminExtractor.from_config(config)
    extractor.login(interactive_mfa=False)

    effective_send_after_hour = (
        send_after_hour if send_after_hour is not None else config.daily_send_after_hour
    )
    now_local = datetime.now()
    today_str = now_local.strftime("%Y-%m-%d")

    with WorkoutDatabase(config.db_path) as db:
        had_existing = db.count_activities() > 0
        recent_stubs = extractor.list_recent_activities(start=0, limit=check_limit)

        pending_dates: set[str] = set()
        if recent_stubs:
            new_stubs = [s for s in recent_stubs if not db.has_activity(s["activityId"])]
            if new_stubs:
                # Oldest-first so each new workout sees earlier workouts in its historical context.
                new_stubs.sort(key=lambda s: (str(s.get("startTimeLocal") or ""), str(s["activityId"])))

                if not had_existing and len(new_stubs) > 1:
                    # First-ever run on an empty DB: archive older items from the first page as historical
                    # and only coach/email the latest workout's day so the user isn't flooded.
                    logger.info(
                        "Initial empty DB detected: archiving %d older activities as historical and coaching only the latest day.",
                        len(new_stubs) - 1,
                    )
                    to_archive = new_stubs[:-1]
                    to_ingest_live = new_stubs[-1:]
                    for stub in to_archive:
                        _ingest_activity(extractor, db, stub, is_historical=True, fetch_details=True)
                else:
                    to_ingest_live = new_stubs

                for stub in to_ingest_live:
                    activity_id = _ingest_activity(
                        extractor, db, stub, is_historical=False, fetch_details=True
                    )
                    record = db.get_activity(activity_id)
                    if record and record.start_time_local:
                        pending_dates.add(record.start_time_local[:10])
            else:
                logger.info(
                    "No new workouts since last run (checked %d recent activities).",
                    len(recent_stubs),
                )
        else:
            logger.info("No activities found on Garmin Connect.")

        # Also check if today already has non-historical workouts stored earlier (e.g. before send_after_hour)
        # that haven't received their daily email yet.
        if not db.has_daily_email_sent(today_str):
            todays_activities = db.get_activities_by_date(today_str)
            if any(not a.is_historical for a in todays_activities):
                pending_dates.add(today_str)

        if not pending_dates:
            logger.info("Nothing pending to report.")
            return 0

        emailed_days = 0
        for report_date in sorted(pending_dates):
            if not dry_run and db.has_daily_email_sent(report_date):
                logger.info("Daily email already sent for %s; skipping duplicate send.", report_date)
                continue

            if (
                not dry_run
                and effective_send_after_hour is not None
                and report_date == today_str
                and now_local.hour < effective_send_after_hour
            ):
                logger.info(
                    "Workouts stored for %s; deferring daily email until %02d:00 (currently %02d:%02d).",
                    report_date,
                    effective_send_after_hour,
                    now_local.hour,
                    now_local.minute,
                )
                continue

            day_activities = db.get_activities_by_date(report_date)
            if not day_activities:
                continue

            _analyze_daily_and_notify(
                db,
                report_date,
                day_activities,
                config,
                use_ai=not no_ai,
                send_email=not dry_run,
            )
            emailed_days += 1

        logger.info("Daily run complete: processed %d day(s).", emailed_days)
    return 0


def cmd_backfill(
    config: AppConfig,
    *,
    limit: int | None,
    page_size: int,
    pause_sec: float,
    refresh: bool,
    skip_details: bool,
) -> int:
    extractor = GarminExtractor.from_config(config)
    extractor.login(interactive_mfa=False)

    stored = 0
    skipped = 0
    failed = 0
    with WorkoutDatabase(config.db_path) as db:
        for stub in extractor.iter_all_activities(
            page_size=page_size,
            max_activities=limit,
            pause_sec=pause_sec,
        ):
            activity_id = str(stub["activityId"])
            if not refresh and db.has_activity(activity_id):
                skipped += 1
                continue

            ingested = False
            for attempt in range(1, 4):
                try:
                    _ingest_activity(
                        extractor,
                        db,
                        stub,
                        is_historical=True,
                        fetch_details=not skip_details,
                    )
                    ingested = True
                    break
                except GarminConnectTooManyRequestsError as exc:
                    wait_s = 60.0 * attempt
                    logger.warning(
                        "Garmin rate limit (429) on activity %s (attempt %d/3); sleeping %.0fs: %s",
                        activity_id,
                        attempt,
                        wait_s,
                        exc,
                    )
                    time.sleep(wait_s)
                except (GarminConnectConnectionError, OSError) as exc:
                    wait_s = 5.0 * attempt
                    logger.warning(
                        "Connection error on activity %s (attempt %d/3); retrying in %.0fs: %s",
                        activity_id,
                        attempt,
                        wait_s,
                        exc,
                    )
                    time.sleep(wait_s)
                except Exception as exc:
                    logger.error("Unexpected error ingesting activity %s: %s", activity_id, exc)
                    break

            if not ingested:
                failed += 1
                continue

            stored += 1
            if stored % 25 == 0:
                logger.info("Backfill progress: %d stored, %d skipped, %d failed...", stored, skipped, failed)
            if pause_sec > 0:
                time.sleep(pause_sec)

        total = db.count_activities()

    logger.info(
        "Backfill finished: %d newly stored/updated, %d skipped, %d failed, %d total in %s.",
        stored,
        skipped,
        failed,
        total,
        config.db_path,
    )
    return 0


def cmd_analyze(
    config: AppConfig,
    *,
    activity_id: str | None,
    activity_type: str | None,
    date_str: str | None,
    send_email: bool,
    no_ai: bool,
) -> int:
    with WorkoutDatabase(config.db_path) as db:
        if date_str:
            activities = db.get_activities_by_date(date_str)
            if not activities:
                logger.error("No activities found for date %s in %s.", date_str, config.db_path)
                return 1
            _analyze_daily_and_notify(
                db,
                date_str,
                activities,
                config,
                use_ai=not no_ai,
                send_email=send_email,
            )
            return 0

        record = (
            db.get_activity(activity_id)
            if activity_id
            else db.get_latest_activity(activity_type=activity_type)
        )
        if record is None:
            logger.error("No matching activity found in %s.", config.db_path)
            return 1
        _analyze_and_notify(
            db,
            record,
            config,
            use_ai=not no_ai,
            send_email=send_email,
        )
    return 0


def cmd_stats(config: AppConfig) -> int:
    with WorkoutDatabase(config.db_path) as db:
        conn = db._conn
        total = db.count_activities()
        span = conn.execute(
            "SELECT MIN(start_time_local) AS oldest, MAX(start_time_local) AS newest FROM activities"
        ).fetchone()
        samples_cnt = conn.execute("SELECT COUNT(*) AS c FROM activity_hr_samples").fetchone()["c"]
        reports_cnt = conn.execute("SELECT COUNT(*) AS c FROM coaching_reports").fetchone()["c"]
        by_type = conn.execute(
            "SELECT activity_type, COUNT(*) AS c FROM activities GROUP BY activity_type ORDER BY c DESC"
        ).fetchall()

    print(f"Database: {config.db_path.resolve()}")
    print(f"Total workouts: {total}")
    if span and span["oldest"]:
        print(f"Date range: {span['oldest']} -> {span['newest']}")
    print(f"HR telemetry samples stored: {samples_cnt}")
    print(f"Coaching reports generated: {reports_cnt}")
    if by_type:
        print("Workouts by type:")
        for row in by_type:
            print(f"  - {row['activity_type']}: {row['c']}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="garmin-coach",
        description="Daily Garmin Connect extractor, SQLite archive, and Gemini personal trainer.",
    )
    parser.add_argument("--env-file", type=Path, default=None, help="Optional path to .env file.")
    parser.add_argument("--verbose", action="store_true", help="Enable debug logging.")

    sub = parser.add_subparsers(dest="command")

    sub.add_parser("login", help="Interactive Garmin login (caches OAuth tokens for daily runs).")

    p_daily = sub.add_parser(
        "daily",
        help="Check Garmin Connect for new workouts, extract details, analyze, and email insights.",
    )
    p_daily.add_argument("--check-limit", type=int, default=10, help="Recent activities to inspect.")
    p_daily.add_argument("--dry-run", action="store_true", help="Skip sending email; print report.")
    p_daily.add_argument("--no-ai", action="store_true", help="Use rule-based summary instead of Gemini.")
    p_daily.add_argument(
        "--send-after-hour",
        type=int,
        default=None,
        help="Optional local hour (0-23) to wait until before sending today's aggregated email.",
    )

    p_backfill = sub.add_parser(
        "backfill",
        help="Extract historical workouts and HR telemetry into the local SQLite database.",
    )
    p_backfill.add_argument("--limit", type=int, default=None, help="Max historical activities to fetch.")
    p_backfill.add_argument("--page-size", type=int, default=50, help="Garmin API page size.")
    p_backfill.add_argument("--pause", type=float, default=0.5, help="Delay (seconds) between API calls.")
    p_backfill.add_argument("--refresh", action="store_true", help="Re-fetch activities already in SQLite.")
    p_backfill.add_argument("--skip-details", action="store_true", help="Fetch summaries only (faster).")

    p_analyze = sub.add_parser(
        "analyze",
        help="Generate coaching insights for a workout already stored in SQLite.",
    )
    p_analyze.add_argument("--activity-id", default=None, help="Activity ID (defaults to latest).")
    p_analyze.add_argument(
        "--type",
        dest="activity_type",
        default=None,
        help="Pick latest activity matching this type or name (e.g. swimming, running).",
    )
    p_analyze.add_argument(
        "--date",
        dest="date_str",
        default=None,
        help="Analyze and aggregate all workouts from a specific date (YYYY-MM-DD).",
    )
    p_analyze.add_argument("--send-email", action="store_true", help="Send the coaching report via email.")
    p_analyze.add_argument("--no-ai", action="store_true", help="Use rule-based summary instead of Gemini.")

    sub.add_parser("stats", help="Show summary statistics of the local SQLite workout archive.")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    _configure_logging(args.verbose)

    config = AppConfig.from_env(args.env_file)
    command = args.command or "daily"

    if command == "login":
        return cmd_login(config)
    if command == "daily":
        return cmd_daily(
            config,
            check_limit=getattr(args, "check_limit", 10),
            dry_run=getattr(args, "dry_run", False),
            no_ai=getattr(args, "no_ai", False),
            send_after_hour=getattr(args, "send_after_hour", None),
        )
    if command == "backfill":
        return cmd_backfill(
            config,
            limit=args.limit,
            page_size=args.page_size,
            pause_sec=args.pause,
            refresh=args.refresh,
            skip_details=args.skip_details,
        )
    if command == "analyze":
        return cmd_analyze(
            config,
            activity_id=args.activity_id,
            activity_type=args.activity_type,
            date_str=args.date_str,
            send_email=args.send_email,
            no_ai=args.no_ai,
        )
    if command == "stats":
        return cmd_stats(config)

    parser.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
