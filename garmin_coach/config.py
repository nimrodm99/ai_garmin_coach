"""Configuration loading from environment variables and .env files."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import dotenv_values


def _parse_bool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _parse_optional_int(value: str | None) -> int | None:
    if value is None or not value.strip():
        return None
    return int(value.strip())


@dataclass(frozen=True)
class AppConfig:
    """Application settings loaded from environment variables."""

    garmin_email: str
    garmin_password: str
    garmin_is_cn: bool
    garmin_token_dir: Path

    db_path: Path
    reports_dir: Path

    gemini_api_key: str
    gemini_model: str
    report_language: str
    daily_send_after_hour: int | None

    athlete_goal: str
    athlete_max_hr: int | None
    athlete_resting_hr: int | None

    smtp_host: str
    smtp_port: int
    smtp_use_tls: bool
    smtp_username: str
    smtp_password: str
    email_from: str
    email_to: str

    @classmethod
    def from_env(cls, env_file: Path | str | None = None) -> "AppConfig":
        """Load configuration from an optional .env file and process environment."""
        if env_file is not None:
            file_vals = {
                k: v for k, v in dotenv_values(Path(env_file)).items() if v is not None
            }
            env = {**os.environ, **file_vals}
        else:
            default_env = Path(".env")
            file_vals = (
                {k: v for k, v in dotenv_values(default_env).items() if v is not None}
                if default_env.is_file()
                else {}
            )
            env = {**file_vals, **os.environ}

        smtp_username = env.get("SMTP_USERNAME", "").strip()
        email_from = env.get("EMAIL_FROM", "").strip() or smtp_username
        email_to = env.get("EMAIL_TO", "").strip() or smtp_username

        return cls(
            garmin_email=env.get("GARMIN_EMAIL", "").strip(),
            garmin_password=env.get("GARMIN_PASSWORD", "").strip(),
            garmin_is_cn=_parse_bool(env.get("GARMIN_IS_CN"), default=False),
            garmin_token_dir=Path(env.get("GARMIN_TOKEN_DIR", ".garmin_tokens")),
            db_path=Path(env.get("GARMIN_DB_PATH", "data/garmin_coach.db")),
            reports_dir=Path(env.get("REPORTS_DIR", "data/reports")),
            gemini_api_key=env.get("GEMINI_API_KEY", "").strip(),
            gemini_model=env.get("GEMINI_MODEL", "gemini-3.5-flash-lite").strip(),
            report_language=env.get("REPORT_LANGUAGE", "Hebrew").strip() or "Hebrew",
            daily_send_after_hour=_parse_optional_int(env.get("DAILY_SEND_AFTER_HOUR")),
            athlete_goal=env.get(
                "ATHLETE_GOAL", "Improve aerobic fitness, endurance, and consistency"
            ).strip(),
            athlete_max_hr=_parse_optional_int(env.get("ATHLETE_MAX_HR")),
            athlete_resting_hr=_parse_optional_int(env.get("ATHLETE_RESTING_HR")),
            smtp_host=env.get("SMTP_HOST", "smtp.gmail.com").strip(),
            smtp_port=int(env.get("SMTP_PORT", "587")),
            smtp_use_tls=_parse_bool(env.get("SMTP_USE_TLS"), default=True),
            smtp_username=smtp_username,
            smtp_password=env.get("SMTP_PASSWORD", "").strip(),
            email_from=email_from,
            email_to=email_to,
        )
