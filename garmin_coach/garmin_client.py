"""Garmin Connect extraction client with token caching and full activity telemetry."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterator

from garminconnect import Garmin, GarminConnectAuthenticationError

from .config import AppConfig

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ExtractedActivity:
    """Complete payload bundle extracted from Garmin Connect for one activity."""

    activity_id: str
    activity_date: str | None
    summary: dict[str, Any]
    details: dict[str, Any] | None
    splits: Any
    hr_zones: Any
    weather: dict[str, Any] | None
    exercise_sets: Any
    daily_hr: dict[str, Any] | None


class GarminExtractor:
    """Thin resilient wrapper around garminconnect.Garmin."""

    def __init__(
        self,
        email: str = "",
        password: str = "",
        *,
        is_cn: bool = False,
        token_dir: Path | str = ".garmin_tokens",
        prompt_mfa: Callable[[], str] | None = None,
    ) -> None:
        self.email = email
        self.password = password
        self.is_cn = is_cn
        self.token_dir = Path(token_dir)
        self.prompt_mfa = prompt_mfa
        self._client: Garmin | None = None

    @classmethod
    def from_config(
        cls, config: AppConfig, *, prompt_mfa: Callable[[], str] | None = None
    ) -> "GarminExtractor":
        return cls(
            email=config.garmin_email,
            password=config.garmin_password,
            is_cn=config.garmin_is_cn,
            token_dir=config.garmin_token_dir,
            prompt_mfa=prompt_mfa,
        )

    @property
    def client(self) -> Garmin:
        if self._client is None:
            raise RuntimeError("GarminExtractor is not logged in yet. Call login() first.")
        return self._client

    def login(self, *, interactive_mfa: bool = False) -> None:
        """Authenticate using cached tokens when available, falling back to credentials."""
        self.token_dir.mkdir(parents=True, exist_ok=True)

        mfa_callback = self.prompt_mfa
        if mfa_callback is None and interactive_mfa:
            mfa_callback = lambda: input("Enter Garmin MFA code: ").strip()

        client = Garmin(
            email=self.email or None,
            password=self.password or None,
            is_cn=self.is_cn,
            prompt_mfa=mfa_callback,
        )
        token_path = str(self.token_dir)
        token_files_exist = any(self.token_dir.iterdir())
        try:
            client.login(tokenstore=token_path if token_files_exist else None)
        except GarminConnectAuthenticationError:
            if token_files_exist:
                logger.warning("Saved Garmin tokens failed; retrying with credentials.")
                client.login(tokenstore=None)
            else:
                raise

        # Always persist fresh tokens after successful login so subsequent scheduled runs
        # reuse the session without prompting for MFA.
        try:
            client.client.dump(token_path)
        except Exception as exc:  # pragma: no cover - defensive persistence guard
            logger.warning("Could not persist Garmin tokens to %s: %s", token_path, exc)

        self._client = client
        logger.info("Authenticated with Garmin Connect successfully.")

    def list_recent_activities(self, start: int = 0, limit: int = 20) -> list[dict[str, Any]]:
        """Fetch a page of activities ordered newest first."""
        result = self.client.get_activities(start=start, limit=limit)
        if isinstance(result, list):
            return result
        if isinstance(result, dict):
            return list(result.get("activityList") or [])
        return []

    def iter_all_activities(
        self,
        *,
        page_size: int = 50,
        max_activities: int | None = None,
        pause_sec: float = 0.5,
    ) -> Iterator[dict[str, Any]]:
        """Paginate through historical Garmin Connect activities."""
        start = 0
        yielded = 0
        while True:
            batch_limit = page_size
            if max_activities is not None:
                remaining = max_activities - yielded
                if remaining <= 0:
                    return
                batch_limit = min(page_size, remaining)

            batch = self.list_recent_activities(start=start, limit=batch_limit)
            if not batch:
                return

            for item in batch:
                yield item
                yielded += 1
                if max_activities is not None and yielded >= max_activities:
                    return

            if len(batch) < batch_limit:
                return
            start += len(batch)
            if pause_sec > 0:
                time.sleep(pause_sec)

    def fetch_full_activity(
        self,
        activity_stub: dict[str, Any],
        *,
        maxchart: int = 2000,
        include_daily_hr: bool = True,
    ) -> ExtractedActivity:
        """Extract summary, HR time-series, splits, HR zones, weather, and exercise sets."""
        activity_id = str(activity_stub["activityId"])
        summary = self._safe_call(
            f"get_activity({activity_id})", self.client.get_activity, activity_id
        )
        merged_summary = summary if isinstance(summary, dict) else activity_stub
        if isinstance(summary, dict):
            # Preserve top-level list fields when detailed payload nests them under summaryDTO.
            merged_summary = {**activity_stub, **summary}

        details = self._safe_call(
            f"get_activity_details({activity_id})",
            self.client.get_activity_details,
            activity_id,
            maxchart,
        )
        splits = self._safe_call(
            f"get_activity_splits({activity_id})",
            self.client.get_activity_splits,
            activity_id,
        )
        hr_zones = self._safe_call(
            f"get_activity_hr_in_timezones({activity_id})",
            self.client.get_activity_hr_in_timezones,
            activity_id,
        )
        weather = self._safe_call(
            f"get_activity_weather({activity_id})",
            self.client.get_activity_weather,
            activity_id,
        )

        exercise_sets = None
        type_key = (
            (merged_summary.get("activityType") or {}).get("typeKey")
            or (merged_summary.get("activityTypeDTO") or {}).get("typeKey")
            or ""
        ).lower()
        if "strength" in type_key or "weight" in type_key or "fitness_equipment" in type_key:
            exercise_sets = self._safe_call(
                f"get_activity_exercise_sets({activity_id})",
                self.client.get_activity_exercise_sets,
                activity_id,
            )

        start_local = (
            (merged_summary.get("summaryDTO") or {}).get("startTimeLocal")
            or merged_summary.get("startTimeLocal")
        )
        activity_date = str(start_local)[:10] if start_local else None
        daily_hr = None
        if include_daily_hr and activity_date:
            daily_hr = self._safe_call(
                f"get_heart_rates({activity_date})",
                self.client.get_heart_rates,
                activity_date,
            )

        return ExtractedActivity(
            activity_id=activity_id,
            activity_date=activity_date,
            summary=merged_summary,
            details=details if isinstance(details, dict) else None,
            splits=splits,
            hr_zones=hr_zones,
            weather=weather if isinstance(weather, dict) else None,
            exercise_sets=exercise_sets,
            daily_hr=daily_hr if isinstance(daily_hr, dict) else None,
        )

    @staticmethod
    def _safe_call(label: str, fn: Callable[..., Any], *args: Any) -> Any:
        try:
            return fn(*args)
        except Exception as exc:
            logger.debug("Optional Garmin call %s failed/unavailable: %s", label, exc)
            return None
