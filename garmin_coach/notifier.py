"""Email formatting, SMTP delivery, and local Markdown report archiving."""

from __future__ import annotations

import html
import re
import smtplib
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path
from typing import Any

from .coach import is_hebrew_language
from .config import AppConfig

_INLINE_BOLD_RE = re.compile(r"\*\*(.+?)\*\*")
_INLINE_CODE_RE = re.compile(r"`([^`]+)`")


def _format_inline(text: str) -> str:
    escaped = html.escape(text)
    escaped = _INLINE_BOLD_RE.sub(r"<strong>\1</strong>", escaped)
    escaped = _INLINE_CODE_RE.sub(
        r"<code style='background:#f3f4f6;padding:2px 4px;border-radius:3px;'>\1</code>",
        escaped,
    )
    return escaped


def markdown_to_html(markdown_text: str, *, rtl: bool = False) -> str:
    """Convert common coaching-report Markdown (headings, bullets, paragraphs) into clean HTML."""
    lines = markdown_text.splitlines()
    parts: list[str] = []
    in_list = False
    list_pad = "padding-right:20px;padding-left:0;" if rtl else "padding-left:20px;"

    def close_list() -> None:
        nonlocal in_list
        if in_list:
            parts.append("</ul>")
            in_list = False

    for raw in lines:
        line = raw.strip()
        if not line:
            close_list()
            continue

        if line.startswith("### "):
            close_list()
            parts.append(
                f"<h3 style='margin:16px 0 6px;color:#1f2937;'>{_format_inline(line[4:])}</h3>"
            )
        elif line.startswith("## "):
            close_list()
            parts.append(
                f"<h2 style='margin:20px 0 8px;color:#111827;border-bottom:1px solid #e5e7eb;padding-bottom:4px;'>"
                f"{_format_inline(line[3:])}</h2>"
            )
        elif line.startswith("# "):
            close_list()
            parts.append(
                f"<h1 style='margin:0 0 12px;color:#111827;'>{_format_inline(line[2:])}</h1>"
            )
        elif line.startswith("- ") or line.startswith("* "):
            if not in_list:
                parts.append(f"<ul style='margin:6px 0 12px;{list_pad}'>")
                in_list = True
            parts.append(f"<li style='margin:4px 0;'>{_format_inline(line[2:])}</li>")
        else:
            close_list()
            parts.append(f"<p style='margin:8px 0;line-height:1.55;'>{_format_inline(line)}</p>")

    close_list()
    return "\n".join(parts)


def build_email_bodies(
    analysis_payload: dict[str, Any],
    report_markdown: str,
    *,
    language: str = "Hebrew",
) -> tuple[str, str, str]:
    """Build (subject, plain_text, html_body) for a single-workout or daily coaching email."""
    rtl = is_hebrew_language(language)

    if "daily_summary" in analysis_payload:
        ds = analysis_payload["daily_summary"]
        date_part = ds.get("date") or "Today"
        session_count = ds.get("session_count") or len(analysis_payload.get("sessions", []))
        sports_text = ", ".join(str(s).replace("_", " ") for s in (ds.get("sport_types") or []))
        names_text = " + ".join(str(n) for n in (ds.get("session_names") or []))

        if rtl:
            brand = "מאמן אישי Garmin"
            title = (
                f"סיכום אימון יומי ({session_count} אימונים)"
                if session_count > 1
                else f"סיכום אימון: {names_text or 'אימון'}"
            )
            subtitle = f"{date_part} • {names_text}" if names_text else date_part
            subject = (
                f"[מאמן Garmin] סיכום {session_count} אימונים ({date_part})"
                if session_count > 1
                else f"[מאמן Garmin] {names_text or sports_text} ({date_part})"
            )
            summary_items = [
                ("אימונים", str(session_count)),
                ("משך כולל", ds.get("total_duration")),
                ("מרחק כולל", f"{ds['total_distance_km']} ק\"מ" if ds.get("total_distance_km") else None),
                ("דופק ממוצע", f"{ds['weighted_avg_hr']:.0f} bpm" if ds.get("weighted_avg_hr") else None),
                ("דופק מקסימלי", f"{ds['max_hr']:.0f} bpm" if ds.get("max_hr") else None),
                ("עומס כולל", f"{ds['total_training_load']:.0f}" if ds.get("total_training_load") else None),
            ]
        else:
            brand = "Garmin Personal Trainer"
            title = (
                f"Daily Training Summary ({session_count} Workouts)"
                if session_count > 1
                else (names_text or "Workout")
            )
            subtitle = f"{date_part} • {names_text}" if names_text else date_part
            subject = (
                f"[Garmin Coach] Daily Summary: {session_count} Workouts ({date_part})"
                if session_count > 1
                else f"[Garmin Coach] {names_text or sports_text} ({date_part})"
            )
            summary_items = [
                ("Workouts", str(session_count)),
                ("Total Duration", ds.get("total_duration")),
                ("Total Distance", f"{ds['total_distance_km']} km" if ds.get("total_distance_km") else None),
                ("Avg HR", f"{ds['weighted_avg_hr']:.0f} bpm" if ds.get("weighted_avg_hr") else None),
                ("Max HR", f"{ds['max_hr']:.0f} bpm" if ds.get("max_hr") else None),
                ("Total Load", f"{ds['total_training_load']:.0f}" if ds.get("total_training_load") else None),
            ]
    else:
        workout = analysis_payload.get("workout", {})
        name = workout.get("name") or "Workout"
        sport = str(workout.get("type") or "activity").replace("_", " ").title()
        start_local = workout.get("start_time_local") or ""
        date_part = start_local[:10] if start_local else "Today"

        if rtl:
            brand = "מאמן אישי Garmin"
            title = name
            subtitle = f"{sport} • {start_local}"
            subject = f"[מאמן Garmin] {name} ({date_part})"
            summary_items = [
                ("משך", workout.get("duration")),
                ("מרחק", f"{workout['distance_km']} ק\"מ" if workout.get("distance_km") else None),
                ("קצב", workout.get("pace_per_km")),
                ("דופק ממוצע", f"{workout['average_hr']:.0f} bpm" if workout.get("average_hr") else None),
                ("דופק מקסימלי", f"{workout['max_hr']:.0f} bpm" if workout.get("max_hr") else None),
                ("עומס", f"{workout['training_load']:.0f}" if workout.get("training_load") else None),
            ]
        else:
            brand = "Garmin Personal Trainer"
            title = name
            subtitle = f"{sport} • {start_local}"
            subject = f"[Garmin Coach] {sport}: {name} ({date_part})"
            summary_items = [
                ("Duration", workout.get("duration")),
                ("Distance", f"{workout['distance_km']} km" if workout.get("distance_km") else None),
                ("Pace", workout.get("pace_per_km")),
                ("Avg HR", f"{workout['average_hr']:.0f} bpm" if workout.get("average_hr") else None),
                ("Max HR", f"{workout['max_hr']:.0f} bpm" if workout.get("max_hr") else None),
                ("Load", f"{workout['training_load']:.0f}" if workout.get("training_load") else None),
            ]

    badge_margin = "margin:2px 0 2px 4px;" if rtl else "margin:2px 4px 2px 0;"
    summary_badges = [
        f"<span style='display:inline-block;background:#eff6ff;color:#1e3a8a;padding:4px 10px;"
        f"border-radius:999px;font-size:12px;{badge_margin}'>"
        f"<strong>{html.escape(label)}:</strong> {html.escape(str(val))}</span>"
        for label, val in summary_items
        if val
    ]

    plain_header = (
        f"{title} — {subtitle}\n"
        + " | ".join(f"{label}: {val}" for label, val in summary_items if val)
        + "\n"
        + "=" * 60
        + "\n\n"
    )
    plain_body = plain_header + report_markdown

    html_content = markdown_to_html(report_markdown, rtl=rtl)
    dir_attr = 'dir="rtl" lang="he"' if rtl else 'dir="ltr" lang="en"'
    align_style = "text-align:right;" if rtl else "text-align:left;"
    html_body = f"""<!DOCTYPE html>
<html {dir_attr}>
<body style="font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Arial,sans-serif;color:#1f2937;background:#f9fafb;padding:20px;{align_style}">
  <div {dir_attr} style="max-width:680px;margin:0 auto;background:#ffffff;border:1px solid #e5e7eb;border-radius:10px;padding:24px;{align_style}">
    <div style="margin-bottom:16px;">
      <div style="font-size:12px;text-transform:uppercase;letter-spacing:0.06em;color:#2563eb;font-weight:600;">{html.escape(brand)}</div>
      <h1 style="margin:4px 0 6px;font-size:22px;color:#111827;">{html.escape(title)}</h1>
      <div style="font-size:13px;color:#6b7280;margin-bottom:10px;">{html.escape(subtitle)}</div>
      <div>{''.join(summary_badges)}</div>
    </div>
    <hr style="border:none;border-top:1px solid #e5e7eb;margin:16px 0;" />
    <div style="font-size:15px;">
      {html_content}
    </div>
  </div>
</body>
</html>"""
    return subject, plain_body, html_body


def save_local_report(
    reports_dir: Path,
    analysis_payload: dict[str, Any],
    report_markdown: str,
) -> Path:
    """Persist a copy of the coaching report as a local Markdown file."""
    reports_dir.mkdir(parents=True, exist_ok=True)
    if "daily_summary" in analysis_payload:
        ds = analysis_payload["daily_summary"]
        safe_date = re.sub(r"[^0-9A-Za-z_-]", "-", str(ds.get("date") or "undated"))
        out_path = reports_dir / f"{safe_date}_daily_summary.md"
        header = (
            f"# Daily Summary ({ds.get('date')}) — {ds.get('session_count')} workout(s)\n"
            f"- **Sessions:** {', '.join(ds.get('session_names') or [])}\n"
            f"- **Total Duration:** {ds.get('total_duration')} | "
            f"**Total Distance:** {ds.get('total_distance_km')} km\n"
            f"- **Weighted Avg / Max HR:** {ds.get('weighted_avg_hr')} / {ds.get('max_hr')} bpm\n\n"
            "---\n\n"
        )
    else:
        workout = analysis_payload.get("workout", {})
        activity_id = workout.get("activity_id", "unknown")
        start_local = str(workout.get("start_time_local") or "undated")[:10]
        safe_date = re.sub(r"[^0-9A-Za-z_-]", "-", start_local)
        out_path = reports_dir / f"{safe_date}_activity_{activity_id}.md"
        header = (
            f"# {workout.get('name', 'Workout')} ({workout.get('type', 'unknown')})\n"
            f"- **Date:** {workout.get('start_time_local')}\n"
            f"- **Activity ID:** {activity_id}\n"
            f"- **Duration:** {workout.get('duration')} | **Distance:** {workout.get('distance_km')} km\n"
            f"- **Avg/Max HR:** {workout.get('average_hr')} / {workout.get('max_hr')} bpm\n\n"
            "---\n\n"
        )
    out_path.write_text(header + report_markdown + "\n", encoding="utf-8")
    return out_path


def send_email_report(
    config: AppConfig,
    analysis_payload: dict[str, Any],
    report_markdown: str,
) -> None:
    """Send the coaching report via SMTP (supporting STARTTLS on 587 and SSL on 465)."""
    if not config.smtp_host or not config.email_from or not config.email_to:
        raise ValueError(
            "SMTP configuration incomplete. Set SMTP_HOST, SMTP_USERNAME, SMTP_PASSWORD, "
            "EMAIL_FROM, and EMAIL_TO in your .env file."
        )

    subject, plain_body, html_body = build_email_bodies(
        analysis_payload, report_markdown, language=config.report_language
    )

    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = config.email_from
    msg["To"] = config.email_to
    msg.attach(MIMEText(plain_body, "plain", "utf-8"))
    msg.attach(MIMEText(html_body, "html", "utf-8"))

    recipients = [addr.strip() for addr in config.email_to.split(",") if addr.strip()]

    if config.smtp_port == 465 and not config.smtp_use_tls:
        with smtplib.SMTP_SSL(config.smtp_host, config.smtp_port, timeout=30) as server:
            if config.smtp_username and config.smtp_password:
                server.login(config.smtp_username, config.smtp_password)
            server.sendmail(config.email_from, recipients, msg.as_string())
        return

    with smtplib.SMTP(config.smtp_host, config.smtp_port, timeout=30) as server:
        server.ehlo()
        if config.smtp_use_tls:
            server.starttls()
            server.ehlo()
        if config.smtp_username and config.smtp_password:
            server.login(config.smtp_username, config.smtp_password)
        server.sendmail(config.email_from, recipients, msg.as_string())
