# Garmin Coach

> **תיעוד מלא ומפורט בעברית:** ראו [DOCS_HE.md](DOCS_HE.md)

Automated daily Garmin Connect workout extractor, SQLite telemetry archive, Gemini AI personal trainer, and SMTP email reporter.

## Features

- **Daily Workout Detection (`daily`)**: Checks Garmin Connect for new activities, downloads full details (summary, per-sample heart rate / speed / cadence / power / elevation telemetry, HR time-in-zones, splits, weather, strength exercise sets, and daily resting HR).
- **Historical Archive (`backfill`)**: Resumable pagination through your entire Garmin Connect history into a local SQLite database (`data/garmin_coach.db`) for long-term trend and baseline analysis.
- **Quantitative Trainer Metrics**: Computes HR drift, aerobic decoupling (1st vs 2nd half efficiency), Heart Rate Reserve % (Karvonen), rolling 7-day vs 28-day volume/load, Acute:Chronic Workload Ratio (ACWR), and same-sport baselines.
- **Gemini AI Personal Trainer**: Uses the `google-genai` SDK (`gemini-3.5-flash-lite` by default) to turn your telemetry + history into personalized coaching insights.
- **Email & Markdown Delivery**: Emails a formatted HTML + plain-text report via SMTP (e.g., Gmail App Password) and saves a local Markdown copy in `data/reports/`.

## Setup

1. **Activate the virtual environment** (already created in `.venv`):
   ```powershell
   .\.venv\Scripts\Activate.ps1
   ```
   *(Or install into another Python 3.11+ environment with `pip install -e .`)*

2. **Create your `.env` file** from `.env.example`:
   ```powershell
   Copy-Item .env.example .env
   ```
   Fill in:
   - `GARMIN_EMAIL` and `GARMIN_PASSWORD`
   - `GEMINI_API_KEY` (from Google AI Studio)
   - `SMTP_USERNAME`, `SMTP_PASSWORD` (for Gmail, create a 16-character App Password under Google Account → Security → 2-Step Verification → App Passwords), `EMAIL_FROM`, and `EMAIL_TO`
   - Optional: `ATHLETE_GOAL`, `ATHLETE_MAX_HR`, `ATHLETE_RESTING_HR`

3. **One-time Garmin login (caches OAuth tokens in `.garmin_tokens/`)**:
   ```powershell
   .\.venv\Scripts\python.exe run_daily.py login
   ```
   If your Garmin account uses 2FA/MFA, enter the code when prompted. Subsequent daily runs reuse the cached tokens automatically.

4. **Backfill historical workouts into SQLite** (recommended before your first daily run):
   ```powershell
   .\.venv\Scripts\python.exe run_daily.py backfill
   ```
   You can limit the test run first, e.g. `.\.venv\Scripts\python.exe run_daily.py backfill --limit 25`. If interrupted, re-running `backfill` skips activities already in SQLite.

5. **Run the daily check**:
   ```powershell
   # Dry run (prints coaching report locally without emailing)
   .\.venv\Scripts\python.exe run_daily.py daily --dry-run

   # Live daily run (emails insights for new workouts)
   .\.venv\Scripts\python.exe run_daily.py daily
   ```

## Useful Commands

```powershell
# View archive stats (total workouts, HR sample count, sport breakdown)
.\.venv\Scripts\python.exe run_daily.py stats

# Re-analyze the latest stored workout (add --send-email to email it)
.\.venv\Scripts\python.exe run_daily.py analyze

# Re-analyze the latest workout of a specific sport (e.g. swimming, running)
.\.venv\Scripts\python.exe run_daily.py analyze --type swimming --send-email

# Aggregate and email all workouts from a specific date (YYYY-MM-DD)
.\.venv\Scripts\python.exe run_daily.py analyze --date 2026-12-04 --send-email

# Re-analyze a specific workout ID
.\.venv\Scripts\python.exe run_daily.py analyze --activity-id 123456789
```

## Scheduling on Windows (Task Scheduler)

You can run `daily` multiple times per day (e.g. `12:00`, `17:00`, `21:30`):
- Every workout found is saved into SQLite immediately.
- At most **1 aggregated email per workout day** is sent (once sent for a date, later runs that day will not email again).
- If you frequently do both morning and evening workouts, set `DAILY_SEND_AFTER_HOUR=20` in `.env` so earlier runs store your morning workouts and the evening run sends one combined Hebrew summary covering the whole day.

## SQLite Tables (`data/garmin_coach.db`)

- `activities`: Core workout summary metrics + raw JSON payloads (`raw_summary_json`, `raw_details_json`, `raw_splits_json`, `raw_hr_zones_json`, `raw_weather_json`, `raw_exercise_sets_json`).
- `activity_hr_samples`: Per-sample heart rate, speed, cadence, power, and elevation time-series.
- `activity_hr_zones`: Seconds spent in each HR zone.
- `daily_health_context`: Daily resting/min/max HR by date.
- `coaching_reports`: Generated coaching insights, metrics snapshot, and email delivery status.
