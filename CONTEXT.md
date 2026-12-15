# CONTEXT.md — Garmin Coach (`garmin-coach`)

> Complete handoff document for AI coding agents (e.g., in VS Code) and developers.
> **Last verified & updated:** 2026-12-15
> **Local project path:** `C:\Users\dorde\.gemini\antigravity\scratch\garmin-coach`
> **GitHub repository:** `https://github.com/nimrodm99/ai_garmin_coach` (`main` branch, initial commit `050d6e0`)

---

## 1. Project Overview & Purpose

**Garmin Coach** (`garmin-coach`) is a personal automated workout extraction, historical telemetry archiving, quantitative performance analysis, and AI personal-trainer coaching pipeline built on Garmin Connect data.

### Core Features
- **Garmin Connect Extraction (`login`, `daily`, `backfill`):**
  - Authenticates via OAuth using `garminconnect` (`0.3.22`) with interactive 2FA/MFA support on `login`, caching session tokens in `.garmin_tokens/` so unattended scheduled runs work without re-entering credentials.
  - Extracts full activity payloads: summary DTOs, per-sample telemetry streams (`get_activity_details`: heart rate, speed, cadence, power, elevation), HR time-in-zones (`get_activity_hr_in_timezones`), lap splits (`get_activity_splits`), weather (`get_activity_weather`), strength exercise sets (`get_activity_exercise_sets` for strength/weight activities), and daily resting/min/max HR (`get_heart_rates`).
- **SQLite Telemetry Archive (`data/garmin_coach.db`):**
  - Persists normalized workout columns, normalized per-sample HR time-series, HR zone durations, daily health context, and full raw JSON payloads for 9.5+ years of historical workouts (`1,786` activities and `1,068,080` HR samples as of 2026-12-14).
- **Quantitative Analysis Engine (`garmin_coach/analyzer.py`):**
  - Computes first-half vs. second-half **HR drift** (`hr_drift_pct`), **aerobic decoupling** (`aerobic_decoupling_pct`, speed/HR efficiency factor), **% of Max HR**, **HR Reserve % (Karvonen)**, Garmin or estimated 5-zone distributions, split summaries, rolling **7-day / 28-day** volume & training load, **Acute:Chronic Workload Ratio (ACWR)**, and per-sport historical baselines.
  - **Multi-workout daily aggregation:** `build_daily_analysis_payload` combines all workouts performed on the same local date (`YYYY-MM-DD`) into daily totals (duration, moving duration, distance, elevation, calories, cumulative training load, duration-weighted avg HR, peak HR) alongside per-session breakdowns and per-sport baselines.
- **AI Personal Trainer (`garmin_coach/coach.py`):**
  - Sends structured JSON metrics + historical context to the Gemini API (`google-genai`, default model `gemini-3.5-flash-lite`) to generate actionable personal-trainer insights in **Hebrew** (default) or English.
  - Retries transient `429` / `5xx` errors (`4s`, `8s`) and falls back to a deterministic quantitative coaching report (`_format_fallback_hebrew` / English fallback) if Gemini remains unavailable.
- **Email & Local Markdown Delivery (`garmin_coach/notifier.py`):**
  - Converts Markdown reports to styled HTML (with `dir="rtl" lang="he"` for Hebrew) + plain-text `MIMEMultipart("alternative")` emails sent via SMTP (`smtp.gmail.com:587` STARTTLS or port `465` SSL), using a dedicated sender Gmail account + 16-char App Password delivering to the athlete's personal inbox.
  - Enforces **at most 1 aggregated email per workout day** (`daily_coaching_reports.email_sent = 1`) so scheduled runs can check multiple times per day without duplicate emails. Optionally defers sending until `DAILY_SEND_AFTER_HOUR`.
  - Saves local Markdown copies in `data/reports/`.

### Target User & Use Case
- Single-athlete personal endurance & strength coaching on Windows, primarily focused on aerobic fitness and consistency across `lap_swimming`, `strength_training`, `running` / `treadmill_running`, `jump_rope`, `walking`, and `open_water_swimming`, with coaching delivered in Hebrew.

---

## 2. Tech Stack & Dependencies

- **Language & Runtime:** Python `>=3.11` (verified on **Python `3.14.7`** in `.venv` on Windows 10/11).
- **Packaging & Build:** `setuptools>=68` via `pyproject.toml` (console script entry point: `garmin-coach = "garmin_coach.cli:main"`).
- **Installed Core Packages (verified in `.venv`):**
  - `garminconnect==0.3.22` (uses `curl_cffi==0.17.1`, `requests==2.34.2`, `ua-generator==2.1.10`, `tzdata==2026.6` — note: replaces legacy `garth` token format with its own `client.load`/`client.dump` tokenstore).
  - `google-genai==3.9.0` (Gemini Developer API SDK).
  - `python-dotenv==1.2.4` (reads `.env` via `dotenv_values`).
  - `pytest==9.2.0` (test runner).
- **Standard Library Services:**
  - `sqlite3` (WAL mode, `PRAGMA foreign_keys = ON`).
  - `smtplib` + `email.mime` (STARTTLS / SSL SMTP).
  - `argparse`, `logging`, `dataclasses`, `json`, `html`, `re`.
- **External APIs & Services:**
  - **Garmin Connect API** (unofficial endpoints via `garminconnect`).
  - **Google Gemini Developer API** (`generativelanguage.googleapis.com`, Free Tier AI Studio project, model `gemini-3.5-flash-lite`).
  - **Gmail SMTP** (`smtp.gmail.com:587`, dedicated sender account with App Password).
- **Automation / OS Scheduler:** Windows Task Scheduler (`GarminCoachDaily`).

---

## 3. Architecture & Directory Structure

### High-Level Data Flow
```text
Garmin Connect API (garmin_client.py: GarminExtractor)
        │
        ▼  summary, details (chart telemetry), splits, hrTimeInZones, weather, exerciseSets, daily HR
SQLite Archive: data/garmin_coach.db (db.py: WorkoutDatabase)
        │
        ▼  metrics, HR drift, decoupling, rolling 7d/28d, ACWR, per-sport baselines, daily aggregation
Quantitative Analyzer (analyzer.py: build_workout_analysis_payload / build_daily_analysis_payload)
        │
        ▼  structured JSON payload + Hebrew/English system instruction + 429/5xx retry + local fallback
Gemini AI Coach (coach.py: generate_coaching_insights)
        │
        ├──► Local Markdown Archive: data/reports/*.md (notifier.py: save_local_report)
        └──► SMTP RTL HTML + Plain-Text Email (notifier.py: send_email_report)
```

### Repository & Workspace Structure
```text
garmin-coach/
├── CONTEXT.md                     # This handoff document (untracked locally until committed)
├── DOCS_HE.md                     # Comprehensive user documentation in Hebrew
├── README.md                      # Quickstart & CLI reference in English (links to DOCS_HE.md)
├── pyproject.toml                 # Package metadata, dependencies, pytest testpaths = ["tests"]
├── run_daily.py                   # Entry-point wrapper calling garmin_coach.cli.main()
├── .env.example                   # Template of all environment variables (safe to commit)
├── .env                           # Local secrets & config (gitignored — NEVER commit)
├── .gitignore                     # Excludes .venv/, .env, .garmin_tokens/, data/, caches, dist/
├── .venv/                         # Python 3.14.7 virtual environment (gitignored)
├── .garmin_tokens/                # Cached Garmin OAuth tokens (gitignored)
├── data/
│   ├── garmin_coach.db            # ~256 MB SQLite archive (gitignored — exceeds GitHub 100 MB limit)
│   └── reports/                   # Archived Markdown coaching reports (gitignored)
├── garmin_coach/
│   ├── __init__.py                # Package version ("0.1.0")
│   ├── config.py                  # AppConfig frozen dataclass & AppConfig.from_env()
│   ├── garmin_client.py           # GarminExtractor & ExtractedActivity DTO
│   ├── db.py                      # SCHEMA_SQL, telemetry/zone parsers, WorkoutDatabase, ActivityRecord
│   ├── analyzer.py                # _compute_hr_sample_stats, _build_historical_context, single & daily payloads
│   ├── coach.py                   # Prompt builder, Hebrew/English instructions, retry loop, rule-based fallback
│   ├── notifier.py                # markdown_to_html (RTL/LTR), build_email_bodies, save_local_report, send_email_report
│   └── cli.py                     # CLI commands: login, daily, backfill, analyze, stats
└── tests/
    ├── test_analyzer.py           # Cardiac drift, ACWR, multi-workout daily aggregation
    ├── test_cli_and_notifier.py  # HTML escaping, Hebrew RTL daily emails, CLI daily dedup, send_after_hour, backfill
    ├── test_coach.py              # 503 retry, persistent 503 fallback, 402 raise, Hebrew daily fallback
    └── test_db.py                 # Descriptor parsing, HR zones, DB upsert/retrieval, --type filter
```

### SQLite Schema (`garmin_coach/db.py`)
1. **`activities`**: `activity_id` (PK), `activity_name`, `activity_type`, `sport_type`, `start_time_local`, `start_time_gmt`, `duration_sec`, `elapsed_duration_sec`, `moving_duration_sec`, `distance_m`, `elevation_gain_m`, `elevation_loss_m`, `calories`, `average_hr`, `max_hr`, `min_hr`, `average_speed_mps`, `max_speed_mps`, `average_cadence`, `avg_power`, `max_power`, `aerobic_training_effect`, `anaerobic_training_effect`, `training_load`, `vo2max`, `raw_summary_json`, `raw_details_json`, `raw_splits_json`, `raw_hr_zones_json`, `raw_weather_json`, `raw_exercise_sets_json`, `fetched_at`, `is_historical`. Indexed on `start_time_local DESC`.
2. **`activity_hr_samples`**: `(activity_id, sample_index)` PK, `timestamp_ms`, `elapsed_sec`, `heart_rate`, `speed_mps`, `cadence`, `power_w`, `elevation_m` (`ON DELETE CASCADE`).
3. **`activity_hr_zones`**: `(activity_id, zone_number)` PK, `zone_low_hr`, `secs_in_zone`.
4. **`daily_health_context`**: `date_str` (PK), `resting_hr`, `min_hr`, `max_hr`, `raw_hr_json`, `fetched_at`.
5. **`coaching_reports`**: Per-activity reports generated via `analyze` (`id`, `activity_id`, `created_at`, `model_name`, `metrics_json`, `report_markdown`, `email_sent`, `email_sent_at`, `error_message`).
6. **`daily_coaching_reports`**: Per-date aggregated reports generated via `daily` or `analyze --date` (`report_date` PK, `created_at`, `activity_ids_json`, `model_name`, `metrics_json`, `report_markdown`, `email_sent`, `email_sent_at`, `error_message`).

---

## 4. Setup, Environment & Run Commands

### Environment Variables (`.env` — see `.env.example`)
*Never commit `.env`, `.garmin_tokens/`, or `data/`, and never expose secret values.*
- **Garmin Connect:** `GARMIN_EMAIL`, `GARMIN_PASSWORD` *(optional after initial `login`; cached tokens live in `.garmin_tokens/`)*, `GARMIN_IS_CN`, `GARMIN_TOKEN_DIR`
- **Storage:** `GARMIN_DB_PATH` (default `data/garmin_coach.db`), `REPORTS_DIR` (default `data/reports`)
- **Gemini AI:** `GEMINI_API_KEY`, `GEMINI_MODEL` (default `gemini-3.5-flash-lite`)
- **Coaching & Schedule Behavior:**
  - `REPORT_LANGUAGE` (default `Hebrew`; supports `Hebrew` / `he` / `עברית` or `English`)
  - `DAILY_SEND_AFTER_HOUR` (optional local hour `0`–`23`, e.g. `20`; if blank, emails immediately on first detection of a workout that day, still capped at 1 email/day)
  - `ATHLETE_GOAL`, `ATHLETE_MAX_HR`, `ATHLETE_RESTING_HR`
- **SMTP Email:** `SMTP_HOST` (default `smtp.gmail.com`), `SMTP_PORT` (`587` STARTTLS or `465` SSL), `SMTP_USE_TLS`, `SMTP_USERNAME`, `SMTP_PASSWORD` (16-char Gmail App Password), `EMAIL_FROM`, `EMAIL_TO` (supports comma-separated recipients)

### Installation (Fresh Machine)
```powershell
cd C:\Users\dorde\.gemini\antigravity\scratch\garmin-coach
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install garminconnect google-genai python-dotenv pytest
# Optional editable install so `pytest` / `garmin-coach` resolve directly without `python -m`:
# .\.venv\Scripts\python.exe -m pip install -e .
Copy-Item .env.example .env
```

### CLI Commands (Windows PowerShell)
```powershell
# 1. One-time interactive Garmin login (prompts for MFA if enabled; caches tokens)
.\.venv\Scripts\python.exe run_daily.py login

# 2. Resumable historical backfill (skips activities already in SQLite; handles 429 retries)
.\.venv\Scripts\python.exe run_daily.py backfill
.\.venv\Scripts\python.exe run_daily.py backfill --limit 25 --pause 0.25

# 3. Daily sync + aggregated Hebrew email (default command if subcommand omitted)
.\.venv\Scripts\python.exe run_daily.py daily --dry-run
.\.venv\Scripts\python.exe run_daily.py daily
.\.venv\Scripts\python.exe run_daily.py daily --send-after-hour 20

# 4. Re-analyze stored workouts without hitting Garmin Connect
.\.venv\Scripts\python.exe run_daily.py analyze
.\.venv\Scripts\python.exe run_daily.py analyze --type swimming --send-email
.\.venv\Scripts\python.exe run_daily.py analyze --date 2026-12-12 --send-email
.\.venv\Scripts\python.exe run_daily.py analyze --activity-id 25235557410 --send-email
.\.venv\Scripts\python.exe run_daily.py analyze --no-ai

# 5. Database statistics
.\.venv\Scripts\python.exe run_daily.py stats
```

### Running Tests
Run via `python -m pytest` so the repository root is on `sys.path`:
```powershell
.\.venv\Scripts\python.exe -m pytest -v
```

### Windows Task Scheduler (`GarminCoachDaily`)
Currently registered on the host in state **`Ready`** with 4 daily triggers (`10:00`, `13:00`, `18:00`, `21:30`), `-StartWhenAvailable`, `-AllowStartIfOnBatteries`, `-DontStopIfGoingOnBatteries`:
```powershell
# Inspect triggers and last execution status
Get-ScheduledTask -TaskName "GarminCoachDaily"
(Get-ScheduledTask -TaskName "GarminCoachDaily").Triggers | Select-Object StartBoundary
Get-ScheduledTaskInfo -TaskName "GarminCoachDaily"

# Trigger manually
Start-ScheduledTask -TaskName "GarminCoachDaily"
```

---

## 5. Coding Rules & Conventions

1. **Config Loading (`config.py`):** Always use `dotenv_values` (never `load_dotenv` mutating `os.environ` globally) so `--env-file` in tests and multi-env runs stays completely isolated.
2. **Garmin API Compatibility (`garminconnect 0.3.22`):**
   - `get_activity(id)` nests fields inside `summaryDTO`, whereas `get_activities()` returns flat fields. `WorkoutDatabase.upsert_activity()` intentionally handles both shapes (`metric_src = summary.get("summaryDTO") ...`).
   - Legacy `garth` token directories (`oauth1_token.json` / `oauth2_token.json`) are not compatible with `0.3.22`; always use `client.client.load` / `client.client.dump`.
   - Optional Garmin endpoints (`details`, `splits`, `hr_zones`, `weather`, `exercise_sets`, `get_heart_rates`) are wrapped in `_safe_call` so missing data (e.g., indoor workouts with no weather) never fails ingestion.
   - Skip `get_heart_rates(date)` if `daily_health_context` already has that date to minimize API calls during backfill.
3. **Gemini Model & Resilience (`coach.py`):**
   - Default model is **`gemini-3.5-flash-lite`** (`gemini-2.5-flash` returns HTTP `404 NOT_FOUND` for new AI Studio projects).
   - Retry only transient HTTP errors (`{429, 500, 502, 503, 504}`); let client/billing errors (`401`, `402`, `403`, `404`) raise loudly so configuration issues surface immediately.
   - Ground every coaching statement strictly in numbers present in `analysis_payload`—never invent metrics.
4. **Hebrew & RTL Formatting (`coach.py` & `notifier.py`):**
   - `is_hebrew_language()` matches `{"he", "heb", "hebrew", "עברית"}`.
   - Hebrew AI reports use 4 fixed section headings:
     1. `## סיכום האימון היומי`
     2. `## ניתוח דופק, קצב וביצוע`
     3. `## עומס אימונים ומגמה היסטורית`
     4. `## התאוששות והמלצה לאימון הבא`
   - HTML emails set `dir="rtl" lang="he"`, `text-align:right;`, and right-padded lists (`padding-right:20px;padding-left:0;`).
5. **Email Client Compatibility:** Major clients (Gmail, Outlook) strip `<script>` tags, JS, and external CSS/Tailwind CDNs. Any visual charts added to emails **must use email-safe HTML tables/divs with inline CSS only**.
6. **Daily Email Deduplication (`cli.py` & `db.py`):**
   - On an empty DB's first `daily` run, archive older items from the first page as `is_historical=True` and only email the latest day to prevent email floods.
   - Once `daily_coaching_reports.email_sent = 1` for a `report_date`, later runs on that date still ingest new workouts into `activities` but never send a second email.
7. **Git & Cloud Constraints:**
   - Never commit `.env`, `.garmin_tokens/`, `data/garmin_coach.db`, or `data/reports/`.
   - Because `data/garmin_coach.db` is ~256 MB (above GitHub's 100 MB limit) and Garmin SSO may block datacenter IPs on fresh logins, any future cloud move should use a persistent VM/volume with cached tokens (or object storage/Postgres) rather than ephemeral GitHub Actions with git-tracked DBs.

---

## 6. Current Status & Recent Changes

### Verified Working State (as of 2026-12-15)
- **Test suite:** All **15 tests pass** (`.\.venv\Scripts\python.exe -m pytest -v`).
- **SQLite Archive (`data/garmin_coach.db`):** Full backfill + scheduled daily runs completed with **`1,786` workouts** (`2017-04-10` → `2026-12-14`), **`1,068,080` HR telemetry samples**, across 21 sport types (top: `628` `lap_swimming`, `391` `strength_training`, `171` `running`, `138` `treadmill_running`, `133` `jump_rope`, `76` `walking`, `49` `open_water_swimming`).
- **Automated Daily Runs:** `GarminCoachDaily` in Windows Task Scheduler is `Ready` (`10:00`, `13:00`, `18:00`, `21:30`) and has successfully synced and emailed reports automatically (e.g., `2026-12-14` marked `email_sent = 1` with `gemini-3.5-flash-lite` in `daily_coaching_reports` and archived in `data/reports/2026-12-14_daily_summary.md`).
- **GitHub Sync:** Initialized `main` branch (`050d6e0`) and pushed to `https://github.com/nimrodm99/ai_garmin_coach`. Note: `CONTEXT.md` is currently untracked locally and should be committed/pushed when ready.

### Recent Session Work & Unintegrated Experimentation
- **2026-12-11 / 2026-12-12 Core Updates:**
  - Switched default Gemini model to `gemini-3.5-flash-lite` with `429`/`5xx` retry + richer fallback.
  - Added `--type` and `--date` filters to `analyze`.
  - Added Hebrew RTL reporting (`REPORT_LANGUAGE=Hebrew`), `daily_coaching_reports` deduplication, `DAILY_SEND_AFTER_HOUR`, and multi-workout same-day aggregation (`build_daily_analysis_payload`).
  - Added comprehensive Hebrew documentation in `DOCS_HE.md` and pushed repo to GitHub.
- **2026-12-12 Extended Email Prototype (not yet merged into `garmin_coach/`):**
  - During an exploratory session analyzing `2026-12-12` (`Strength` 86.1 load + `Jump Rope` 62.0 load = `148.2` cumulative load, RHR `66.0 bpm`, ACWR `0.6`), a one-off script sent an extended HTML email containing **email-safe HTML+CSS bar charts** (HR Zone distribution + 0–200 Training Load scale with 6-day comparison), an expert **1–10 coach rating** (`8.2 / 10`), and a structured 2,000m Zone 2 Pool Swim plan.
  - Those chart builders and rating/workout-plan prompt additions are **not yet integrated** into `garmin_coach/notifier.py` and `garmin_coach/coach.py`.

### Known Caveats & Edge Cases
- Running `.\.venv\Scripts\pytest.exe` directly without `python -m pytest` (or `pip install -e .`) fails with `ModuleNotFoundError: No module named 'garmin_coach'`.
- `gemini-3.5-flash-lite` occasionally returns transient HTTP `503 UNAVAILABLE` spikes; the retry loop usually succeeds on attempt 2–3, or falls back to local Hebrew quantitative coaching (`rule-based-fallback`).
- With `DAILY_SEND_AFTER_HOUR` unset, if the user trains both morning and evening and a scheduled task runs between them, the morning run sends that day's 1 allowed email and the evening workout is stored silently without triggering a second email (setting `DAILY_SEND_AFTER_HOUR=20` avoids this).

---

## 7. Next Steps / Roadmap

1. **Integrate Email-Safe Visual Charts into `garmin_coach/notifier.py` (High Priority):**
   - Build reusable HTML+CSS table/div chart renderers inside `notifier.py` (no `<script>` or external CSS) for:
     - **HR Zone Distribution:** Stacked percentage bar + per-zone breakdown rows using `garmin_hr_zones` / `estimated_hr_zone_pct` (and combined across `sessions` for multi-workout days).
     - **Training Load Scale & 6-Day Trend:** 0–200 segmented load bar + recent 6-day comparison strip (requires adding a small recent-days load summary into `analyzer.py`'s `history` payload).
   - Embed these charts inside `build_email_bodies()` when zone/load data is available.
2. **Add Coach Rating (1–10) & Structured Next-Workout Plan to `garmin_coach/coach.py`:**
   - Update `build_system_instruction()` (both Hebrew and English) so Gemini consistently outputs a **1–10 workout rating** with justification, explicit comparison against recent same-sport sessions, and a concrete, structured next-session prescription (e.g., interval/pool swim set when swimming is due next).
3. **Add Unit Tests for Charts & Enhanced Prompting:**
   - Extend `tests/test_analyzer.py`, `tests/test_coach.py`, and `tests/test_cli_and_notifier.py` to test 6-day load trend extraction, inline-CSS HTML chart rendering, and RTL alignment of chart blocks.
4. **Commit & Push `CONTEXT.md` (and Future Changes) to GitHub:**
   - Stage and push `CONTEXT.md` to `origin/main` (`https://github.com/nimrodm99/ai_garmin_coach`), and optionally run `.\.venv\Scripts\python.exe -m pip install -e .` so `pytest` and `garmin-coach` work directly.
5. **Optional Future Enhancements:**
   - Pull additional Garmin recovery metrics (`get_sleep_data`, `get_body_battery`, `get_hrv_data`) into `daily_health_context` for sharper readiness/recovery coaching.
   - Weekly Sunday digest command (`weekly`) summarizing 7-day volume, zone polarization, and PRs.
   - Cloud deployment packaging (`Dockerfile` + persistent volume or VM setup) if the user wants 24/7 execution independent of PC sleep.
