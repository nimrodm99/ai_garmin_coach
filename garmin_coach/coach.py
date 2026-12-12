"""Personal trainer coaching generator powered by the Gemini API."""

from __future__ import annotations

import json
import logging
import time
from typing import Any

from google import genai
from google.genai import errors as genai_errors
from google.genai import types

from .config import AppConfig

logger = logging.getLogger(__name__)
TRANSIENT_HTTP_CODES = {429, 500, 502, 503, 504}

SYSTEM_INSTRUCTION_BASE = """You are an experienced, data-driven personal trainer and endurance/strength coach.
You analyze Garmin workout telemetry and recent training history to give concise, specific, encouraging, and actionable coaching feedback.

Guidelines:
- Ground every observation in the provided metrics (exact HR, pace, cardiac drift / decoupling, zones, splits, training load, ACWR, and resting HR). Do NOT invent numbers not present in the data.
- Explain what the numbers mean physiologically (e.g., aerobic base building, threshold stimulus, cardiac drift indicating fatigue/heat/dehydration, or acute-to-chronic load ratio warning).
- Keep the tone supportive, direct, and practical—like a real personal coach texting/emailing after checking the athlete's file.
- If multiple workouts occurred on the same day (`daily_summary` / `sessions`), evaluate BOTH each individual workout AND the combined cumulative load/synergy across the day.
"""


def is_hebrew_language(language: str | None) -> bool:
    """Return True when configured report language selects Hebrew."""
    if not language:
        return False
    norm = language.strip().lower()
    return norm in {"he", "heb", "hebrew", "עברית"}


def build_system_instruction(language: str, *, is_daily: bool = False) -> str:
    """Build system instructions with exact output language and section structure."""
    if is_hebrew_language(language):
        scope_note = (
            "כל הניתוח צריך להתייחס לסיכום היומי המצטבר וגם לכל אימון בנפרד (אם היו מספר אימונים באותו יום)."
            if is_daily
            else "התמקד באימון הנתון ובהקשר האימוני שלו."
        )
        return (
            SYSTEM_INSTRUCTION_BASE
            + f"""
Language & Formatting (CRITICAL):
- Write the ENTIRE response in natural, fluent, professional Hebrew (עברית). Every heading, bullet, and explanation must be in Hebrew (standard units like bpm, km, min/km, or Zone 1-5 may remain clear).
- {scope_note}
- Use clean Markdown with these exact Hebrew section headings:
  1. ## סיכום האימון היומי
  2. ## ניתוח דופק, קצב וביצוע
  3. ## עומס אימונים ומגמה היסטורית
  4. ## התאוששות והמלצה לאימון הבא
"""
        )

    scope_note = (
        "Analyze both the combined daily totals and each individual session if multiple workouts occurred."
        if is_daily
        else "Focus on the workout and its recent training context."
    )
    return (
        SYSTEM_INSTRUCTION_BASE
        + f"""
Language & Formatting:
- Write the entire response in {language or 'English'}.
- {scope_note}
- Use clean Markdown with these exact sections:
  1. ## Session Verdict
  2. ## Heart Rate & Execution Breakdown
  3. ## Training Load & Trend Context
  4. ## Recovery & Next Workout Plan
"""
    )


def build_coaching_prompt(analysis_payload: dict[str, Any], *, language: str = "Hebrew") -> str:
    """Serialize the quantitative analysis into a structured prompt for Gemini."""
    serialized = json.dumps(analysis_payload, indent=2, ensure_ascii=False)
    is_daily = "daily_summary" in analysis_payload
    kind_desc = (
        "aggregated daily Garmin training data (covering all workouts from the day)"
        if is_daily
        else "Garmin workout data"
    )
    lang_directive = (
        "Respond strictly in Hebrew (עברית)."
        if is_hebrew_language(language)
        else f"Respond in {language or 'English'}."
    )
    return (
        f"Analyze the following {kind_desc}, heart rate telemetry, and historical training context. "
        f"Deliver personalized coaching insights tailored to the athlete's goal. {lang_directive}\n\n"
        f"```json\n{serialized}\n```"
    )


def _format_fallback_hebrew(
    analysis_payload: dict[str, Any],
    fallback_note: str | None = None,
) -> str:
    hist = analysis_payload.get("history", {})
    r7 = hist.get("rolling_7d", {})
    acwr = hist.get("acute_to_chronic_ratio")

    lines: list[str] = []
    if fallback_note:
        lines.extend([f"*{fallback_note}*", ""])

    if "daily_summary" in analysis_payload:
        ds = analysis_payload["daily_summary"]
        sessions = analysis_payload.get("sessions", [])
        lines.extend(
            [
                "## סיכום האימון היומי",
                (
                    f"בוצעו **{ds.get('session_count', len(sessions))} אימונים** בתאריך **{ds.get('date')}** "
                    f"במשך כולל של **{ds.get('total_duration') or 'N/A'}**"
                    + (f" ובמרחק כולל של **{ds['total_distance_km']} ק\"מ**" if ds.get("total_distance_km") else "")
                    + (f" (עומס מצטבר: **{ds['total_training_load']}**)" if ds.get("total_training_load") else "")
                    + "."
                ),
                "",
                "## ניתוח דופק, קצב וביצוע",
                (
                    f"- **דופק ממוצע משוקלל:** {ds.get('weighted_avg_hr') or 'N/A'} bpm | "
                    f"**דופק מקסימלי:** {ds.get('max_hr') or 'N/A'} bpm"
                ),
            ]
        )
        for idx, sess in enumerate(sessions, start=1):
            w = sess.get("workout", {})
            tel = sess.get("hr_telemetry", {})
            drift_txt = (
                f", סחיפת דופק: {tel['hr_drift_pct']:+.2f}%"
                if tel.get("hr_drift_pct") is not None
                else ""
            )
            dist_txt = f", מרחק: {w['distance_km']} ק\"מ" if w.get("distance_km") else ""
            lines.append(
                f"- **אימון {idx} — {w.get('name', 'אימון')} ({w.get('type', '')}):** "
                f"משך {w.get('duration') or 'N/A'}{dist_txt}, "
                f"דופק ממוצע {w.get('average_hr') or 'N/A'} / מקס' {w.get('max_hr') or 'N/A'} bpm{drift_txt}"
            )
    else:
        w = analysis_payload.get("workout", {})
        tel = analysis_payload.get("hr_telemetry", {})
        lines.extend(
            [
                "## סיכום האימון היומי",
                (
                    f"הושלם אימון **{w.get('name', 'אימון')}** ({w.get('type', 'לא ידוע')}) "
                    f"במשך **{w.get('duration') or 'N/A'}**"
                    + (f" ובמרחק **{w['distance_km']} ק\"מ**" if w.get("distance_km") else "")
                    + "."
                ),
                "",
                "## ניתוח דופק, קצב וביצוע",
                (
                    f"- **דופק ממוצע:** {w.get('average_hr') or 'N/A'} bpm | "
                    f"**דופק מקסימלי:** {w.get('max_hr') or 'N/A'} bpm"
                    + (f" ({w['pct_max_hr']}% מהמקסימום)" if w.get("pct_max_hr") else "")
                ),
            ]
        )
        if w.get("pace_per_km"):
            lines.append(f"- **קצב ממוצע:** {w['pace_per_km']}")
        if tel.get("hr_drift_pct") is not None:
            lines.append(
                f"- **סחיפת דופק (חצי ראשון מול שני):** {tel['hr_drift_pct']:+.2f}% "
                f"({tel.get('first_half_avg_hr')} -> {tel.get('second_half_avg_hr')} bpm)"
            )

    acwr_note = ""
    if isinstance(acwr, (int, float)):
        if acwr > 1.3:
            acwr_note = " (עומס גבוה יחסית — מומלץ לתת דגש להתאוששות)"
        elif acwr >= 0.8:
            acwr_note = " (טווח עומס מאוזן ויעיל)"
        else:
            acwr_note = " (שבוע קל יחסית)"

    lines.extend(
        [
            "",
            "## עומס אימונים ומגמה היסטורית",
            (
                f"- **7 ימים אחרונים:** {r7.get('sessions', 0)} אימונים, "
                f"{r7.get('duration_hours', 0)} שעות, {r7.get('distance_km', 0)} ק\"מ"
            ),
            f"- **יחס עומס אקוטי-כרוני (ACWR):** {acwr if acwr is not None else 'N/A'}{acwr_note}",
            "",
            "## התאוששות והמלצה לאימון הבא",
            (
                "- מומלץ לשמור על אימון קל (אזור דופק 1–2) או מנוחה מחר בעקבות העומס הגבוה."
                if isinstance(acwr, (int, float)) and acwr > 1.3
                else "- הקפידו על שתייה מספקת ושינה של 7–9 שעות, והתאימו את עצימות האימון הבא לפי דופק המנוחה בבוקר."
            ),
        ]
    )
    return "\n".join(lines)


def build_rule_based_fallback(
    analysis_payload: dict[str, Any],
    *,
    language: str = "Hebrew",
    fallback_note: str | None = None,
) -> str:
    """Deterministic fallback report when Gemini API is disabled or temporarily unavailable."""
    if is_hebrew_language(language):
        return _format_fallback_hebrew(analysis_payload, fallback_note=fallback_note)

    hist = analysis_payload.get("history", {})
    r7 = hist.get("rolling_7d", {})
    acwr = hist.get("acute_to_chronic_ratio")

    lines: list[str] = []
    if fallback_note:
        lines.extend([f"*{fallback_note}*", ""])

    if "daily_summary" in analysis_payload:
        ds = analysis_payload["daily_summary"]
        sessions = analysis_payload.get("sessions", [])
        lines.extend(
            [
                "## Session Verdict",
                (
                    f"Completed **{ds.get('session_count', len(sessions))} session(s)** on **{ds.get('date')}** "
                    f"totaling **{ds.get('total_duration') or 'N/A'}**"
                    + (f" and **{ds['total_distance_km']} km**" if ds.get("total_distance_km") else "")
                    + "."
                ),
                "",
                "## Heart Rate & Execution Breakdown",
                (
                    f"- **Weighted Avg HR:** {ds.get('weighted_avg_hr') or 'N/A'} bpm | "
                    f"**Peak HR:** {ds.get('max_hr') or 'N/A'} bpm"
                ),
            ]
        )
        for idx, sess in enumerate(sessions, start=1):
            w = sess.get("workout", {})
            lines.append(
                f"- **Session {idx} — {w.get('name', 'Workout')} ({w.get('type', '')}):** "
                f"{w.get('duration') or 'N/A'}, avg HR {w.get('average_hr') or 'N/A'} bpm"
            )
    else:
        w = analysis_payload.get("workout", {})
        tel = analysis_payload.get("hr_telemetry", {})
        baseline = hist.get("same_sport_baseline", {})
        zones = analysis_payload.get("garmin_hr_zones") or []

        lines.extend(
            [
                "## Session Verdict",
                (
                    f"Completed **{w.get('name', 'Workout')}** ({w.get('type', 'unknown')}) "
                    f"for **{w.get('duration') or 'N/A'}**"
                    + (f" covering **{w['distance_km']} km**" if w.get("distance_km") else "")
                    + "."
                ),
                "",
                "## Heart Rate & Execution Breakdown",
                (
                    f"- **Average HR:** {w.get('average_hr') or 'N/A'} bpm | "
                    f"**Max HR:** {w.get('max_hr') or 'N/A'} bpm"
                    + (f" ({w['pct_max_hr']}% max HR)" if w.get("pct_max_hr") else "")
                ),
            ]
        )
        if w.get("pace_per_km"):
            lines.append(f"- **Average Pace:** {w['pace_per_km']}")
        if tel.get("hr_drift_pct") is not None:
            drift = tel["hr_drift_pct"]
            drift_note = (
                "steady aerobic control"
                if abs(drift) < 3.0
                else "mild cardiovascular drift"
                if drift < 5.0
                else "elevated drift—consider hydration, heat, or pacing"
            )
            lines.append(
                f"- **HR Drift (1st vs 2nd half):** {drift:+.2f}% "
                f"({tel.get('first_half_avg_hr')} -> {tel.get('second_half_avg_hr')} bpm — {drift_note})"
            )
        if tel.get("aerobic_decoupling_pct") is not None:
            lines.append(f"- **Aerobic Decoupling:** {tel['aerobic_decoupling_pct']:+.2f}%")
        if zones:
            zone_str = ", ".join(f"Z{z['zone']}: {z['pct']}%" for z in zones if z.get("pct"))
            if zone_str:
                lines.append(f"- **Garmin HR Zones:** {zone_str}")
        elif tel.get("estimated_hr_zone_pct"):
            est_str = ", ".join(f"{k}: {v}%" for k, v in tel["estimated_hr_zone_pct"].items() if v)
            if est_str:
                lines.append(f"- **Estimated HR Zones:** {est_str}")
        if baseline.get("sample_sessions"):
            lines.append(
                f"- **Recent {baseline.get('activity_type', 'same-sport')} baseline "
                f"({baseline['sample_sessions']} sessions):** "
                f"avg HR {baseline.get('avg_hr') or 'N/A'} bpm, "
                f"avg pace {baseline.get('avg_pace_per_km') or 'N/A'}"
            )

    acwr_note = ""
    if isinstance(acwr, (int, float)):
        if acwr > 1.3:
            acwr_note = " (elevated spike—prioritize recovery)"
        elif acwr >= 0.8:
            acwr_note = " (balanced training progression)"
        else:
            acwr_note = " (lighter recent week / taper)"

    lines.extend(
        [
            "",
            "## Training Load & Trend Context",
            (
                f"- **Last 7 days:** {r7.get('sessions', 0)} sessions, "
                f"{r7.get('duration_hours', 0)} hrs, {r7.get('distance_km', 0)} km"
            ),
            f"- **Acute:Chronic Ratio:** {acwr if acwr is not None else 'N/A'}{acwr_note}",
            "",
            "## Recovery & Next Workout Plan",
            "- "
            + (
                "Keep tomorrow easy (Zone 1–2 recovery or rest) given the elevated training load ratio."
                if isinstance(acwr, (int, float)) and acwr > 1.3
                else "Hydrate well, prioritize 7–9 hours of sleep, and use morning resting HR to guide tomorrow's intensity."
            ),
        ]
    )
    return "\n".join(lines)


def generate_coaching_insights(
    analysis_payload: dict[str, Any],
    config: AppConfig,
    *,
    use_ai: bool = True,
    max_attempts: int = 3,
    retry_delays: tuple[float, ...] = (4.0, 8.0),
) -> tuple[str, str]:
    """Generate personal trainer insights using Gemini API, returning (markdown, model_used)."""
    language = config.report_language
    is_daily = "daily_summary" in analysis_payload

    if not use_ai or not config.gemini_api_key:
        if use_ai and not config.gemini_api_key:
            logger.warning("GEMINI_API_KEY is not set; falling back to rule-based summary.")
        return (
            build_rule_based_fallback(analysis_payload, language=language),
            "rule-based-fallback",
        )

    client = genai.Client(api_key=config.gemini_api_key)
    prompt = build_coaching_prompt(analysis_payload, language=language)
    sys_instruction = build_system_instruction(language, is_daily=is_daily)

    last_transient_error: genai_errors.APIError | None = None
    for attempt in range(1, max_attempts + 1):
        try:
            response = client.models.generate_content(
                model=config.gemini_model,
                contents=prompt,
                config=types.GenerateContentConfig(
                    system_instruction=sys_instruction,
                    temperature=0.4,
                ),
            )
            text = (response.text or "").strip()
            if not text:
                logger.warning("Gemini returned an empty response; using rule-based fallback.")
                return (
                    build_rule_based_fallback(
                        analysis_payload,
                        language=language,
                        fallback_note="Gemini returned an empty response; generated local quantitative analysis.",
                    ),
                    "rule-based-fallback",
                )
            return text, config.gemini_model
        except genai_errors.APIError as exc:
            if exc.code not in TRANSIENT_HTTP_CODES:
                raise
            last_transient_error = exc
            if attempt < max_attempts:
                delay = retry_delays[min(attempt - 1, len(retry_delays) - 1)]
                logger.warning(
                    "Gemini model %s returned HTTP %s (attempt %d/%d); retrying in %.0fs...",
                    config.gemini_model,
                    exc.code,
                    attempt,
                    max_attempts,
                    delay,
                )
                if delay > 0:
                    time.sleep(delay)

    logger.warning(
        "Gemini model %s remained unavailable (HTTP %s) after %d attempts; using local fallback.",
        config.gemini_model,
        last_transient_error.code if last_transient_error else "unknown",
        max_attempts,
    )
    return (
        build_rule_based_fallback(
            analysis_payload,
            language=language,
            fallback_note=(
                f"Note: Gemini ({config.gemini_model}) was temporarily unavailable "
                f"(HTTP {last_transient_error.code if last_transient_error else '503'}); "
                "generated using local quantitative coaching analysis."
            ),
        ),
        "rule-based-fallback",
    )
