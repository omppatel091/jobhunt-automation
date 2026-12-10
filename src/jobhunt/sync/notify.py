"""Daily digest builder and Email / Telegram delivery."""

from __future__ import annotations

import html
import logging
import os
import smtplib
from datetime import date
from email.message import EmailMessage
from pathlib import Path
from typing import Optional

import httpx

from jobhunt.config import AppConfig
from jobhunt.models import JobCategory, JobPosting, RoleTrack

logger = logging.getLogger("jobhunt.sync.notify")

_TRACK_LABELS = {
    RoleTrack.QA_SDET: "QA / SDET Automation",
    RoleTrack.AI_ML: "AI / ML Engineer",
    RoleTrack.CHEM_SOFTWARE: "Chemical Engg + Software / Process Tech",
}

_GUJARAT_HINTS = (
    "gujarat",
    "ahmedabad",
    "gandhinagar",
    "vadodara",
    "baroda",
    "bharuch",
    "surat",
    "ankleshwar",
    "jamnagar",
    "bhavnagar",
    "rajkot",
)


def _is_gujarat_job(job: JobPosting) -> bool:
    if job.category == JobCategory.GUJARAT_GOVT:
        return True
    haystack = f"{job.location} {job.title}".lower()
    return any(hint in haystack for hint in _GUJARAT_HINTS)


def build_digest_markdown(
    new_jobs: list[JobPosting],
    deadlines: list[JobPosting],
    attention_needed: list[str] | None = None,
    run_date: Optional[date] = None,
) -> str:
    """Render a structured Markdown digest grouped by deadlines and role tracks."""
    today = run_date or date.today()
    lines: list[str] = [
        f"# Daily JobHunt Digest — {today.isoformat()}",
        "",
        f"- **New Matched Jobs**: {len(new_jobs)}",
        f"- **Upcoming Govt/PSU Deadlines (<= 7 days)**: {len(deadlines)}",
        "",
    ]

    if attention_needed:
        lines.append("## Action Needed (Portal Sessions)")
        for msg in attention_needed:
            lines.append(f"- {msg}")
        lines.append("")

    if deadlines:
        lines.append("## Urgent Govt & PSU Deadlines")
        for job in deadlines:
            lines.append(
                f"- **[{job.deadline_date}]** {job.title} — *{job.company_or_org}* "
                f"(GATE: `{job.gate_required}`) — [Apply / Notice]({job.apply_url})"
            )
        lines.append("")

    gujarat_jobs = [j for j in new_jobs if _is_gujarat_job(j)]
    remaining_jobs = [j for j in new_jobs if not _is_gujarat_job(j)]

    if gujarat_jobs:
        lines.append(f"## Priority: Gujarat Jobs ({len(gujarat_jobs)})")
        for job in gujarat_jobs:
            score_str = f" | Score: **{job.match_score}**" if job.match_score is not None else ""
            dl_str = f" | Deadline: {job.deadline_date}" if job.deadline_date else ""
            lines.append(
                f"- **{job.title}** @ *{job.company_or_org}* ({job.location}{dl_str}{score_str}) "
                f"via `{', '.join(job.alternate_sources)}` — [Apply]({job.apply_url})"
            )
        lines.append("")

    govt_cats = {JobCategory.CENTRAL_GOVT, JobCategory.GUJARAT_GOVT, JobCategory.PSU}
    govt_jobs = [j for j in remaining_jobs if j.category in govt_cats]
    private_jobs = [j for j in remaining_jobs if j.category not in govt_cats]

    for track in (RoleTrack.QA_SDET, RoleTrack.AI_ML, RoleTrack.CHEM_SOFTWARE):
        track_jobs = [j for j in private_jobs if j.role_track == track]
        if not track_jobs:
            continue
        lines.append(f"## {_TRACK_LABELS[track]} ({len(track_jobs)})")
        for job in track_jobs[:20]:
            score_str = f" | Score: **{job.match_score}**" if job.match_score is not None else ""
            sal_str = f" | {job.salary_or_pay}" if job.salary_or_pay else ""
            lines.append(
                f"- **{job.title}** @ *{job.company_or_org}* ({job.location}{sal_str}{score_str}) "
                f"via `{', '.join(job.alternate_sources)}` — [Apply]({job.apply_url})"
            )
        lines.append("")

    if govt_jobs:
        lines.append(f"## New Central Govt, Gujarat Govt & PSU Notices ({len(govt_jobs)})")
        for job in govt_jobs[:20]:
            dl = f"Deadline: {job.deadline_date}" if job.deadline_date else "Check notice"
            contract = " | Contractual" if job.is_contractual else ""
            lines.append(
                f"- **{job.title}** — *{job.company_or_org}* ({job.category.value} | {dl} | "
                f"GATE: `{job.gate_required}`{contract}) — [Notice]({job.apply_url})"
            )
        lines.append("")

    return "\n".join(lines).strip() + "\n"


def build_digest_html(
    new_jobs: list[JobPosting],
    deadlines: list[JobPosting],
    attention_needed: list[str] | None = None,
    run_date: Optional[date] = None,
) -> str:
    """Render a clean HTML email digest."""
    today = run_date or date.today()
    parts = [
        "<html><body style='font-family:Segoe UI,Arial,sans-serif;color:#1f2937;line-height:1.5;'>",
        f"<h2>Daily JobHunt Digest — {today.isoformat()}</h2>",
        f"<p><strong>New Matched Jobs:</strong> {len(new_jobs)} &nbsp;|&nbsp; "
        f"<strong>Upcoming Deadlines (&le;7d):</strong> {len(deadlines)}</p>",
    ]

    if attention_needed:
        parts.append("<h3>Action Needed (Portal Login / Verification)</h3><ul>")
        for msg in attention_needed:
            parts.append(f"<li>{html.escape(msg)}</li>")
        parts.append("</ul>")

    if deadlines:
        parts.append("<h3 style='color:#b91c1c;'>Urgent Govt &amp; PSU Deadlines</h3><ul>")
        for j in deadlines:
            parts.append(
                f"<li><strong>[{html.escape(j.deadline_date or '')}]</strong> "
                f"<a href='{html.escape(j.apply_url)}'>{html.escape(j.title)}</a> — "
                f"{html.escape(j.company_or_org)} (GATE: {html.escape(j.gate_required)})</li>"
            )
        parts.append("</ul>")

    def _render_job_list(title: str, items: list[JobPosting], max_items: Optional[int] = 25) -> None:
        if not items:
            return
        parts.append(f"<h3>{html.escape(title)} ({len(items)})</h3><ul>")
        shown = items if max_items is None else items[:max_items]
        for j in shown:
            meta_bits = [j.company_or_org, j.location]
            if j.salary_or_pay:
                meta_bits.append(j.salary_or_pay)
            if j.deadline_date:
                meta_bits.append(f"Deadline: {j.deadline_date}")
            if j.match_score is not None:
                meta_bits.append(f"Score: {j.match_score}")
            meta = " | ".join(html.escape(b) for b in meta_bits if b)
            parts.append(
                f"<li><a href='{html.escape(j.apply_url)}'><strong>{html.escape(j.title)}</strong></a> "
                f"({meta}) <code>{html.escape(', '.join(j.alternate_sources))}</code></li>"
            )
        parts.append("</ul>")

    gujarat_jobs = [j for j in new_jobs if _is_gujarat_job(j)]
    remaining_jobs = [j for j in new_jobs if not _is_gujarat_job(j)]

    _render_job_list("Priority: Gujarat Jobs", gujarat_jobs, max_items=None)

    govt_cats = {JobCategory.CENTRAL_GOVT, JobCategory.GUJARAT_GOVT, JobCategory.PSU}
    govt_jobs = [j for j in remaining_jobs if j.category in govt_cats]
    private_jobs = [j for j in remaining_jobs if j.category not in govt_cats]

    for track in (RoleTrack.QA_SDET, RoleTrack.AI_ML, RoleTrack.CHEM_SOFTWARE):
        _render_job_list(f"All-India & Remote — {_TRACK_LABELS[track]}", [j for j in private_jobs if j.role_track == track])

    _render_job_list("New Central Govt & PSU Notices", govt_jobs)
    parts.append("</body></html>")
    return "".join(parts)


def save_digest_files(
    cfg: AppConfig,
    markdown_text: str,
    html_text: str,
    run_date: Optional[date] = None,
) -> tuple[Path, Path]:
    """Write daily markdown and HTML digest snapshots under output/digests/."""
    today = run_date or date.today()
    cfg.digests_dir.mkdir(parents=True, exist_ok=True)
    md_path = cfg.digests_dir / f"{today.isoformat()}.md"
    html_path = cfg.digests_dir / f"{today.isoformat()}.html"
    md_path.write_text(markdown_text, encoding="utf-8")
    html_path.write_text(html_text, encoding="utf-8")
    return md_path, html_path


def send_email_digest(subject: str, html_body: str, text_body: str) -> bool:
    """Send the daily digest via SMTP (STARTTLS)."""
    host = os.getenv("SMTP_HOST", "smtp.gmail.com").strip()
    port = int(os.getenv("SMTP_PORT", "587").strip())
    user = os.getenv("SMTP_USER", "").strip()
    password = os.getenv("SMTP_PASSWORD", "").strip()
    recipient = os.getenv("EMAIL_TO", "").strip() or user

    if not (user and password and recipient):
        logger.info("SMTP credentials not configured; skipping email delivery.")
        return False

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = user
    msg["To"] = recipient
    msg.set_content(text_body)
    msg.add_alternative(html_body, subtype="html")

    with smtplib.SMTP(host, port, timeout=20) as server:
        server.starttls()
        server.login(user, password)
        server.send_message(msg)
    return True


def send_telegram_digest(text: str, client: Optional[httpx.Client] = None) -> bool:
    """Send a digest message via Telegram Bot API if configured."""
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not (token and chat_id):
        return False

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    own_client = client is None
    http = client or httpx.Client(timeout=15.0)
    try:
        for chunk_start in range(0, len(text), 3800):
            resp = http.post(
                url,
                json={
                    "chat_id": chat_id,
                    "text": text[chunk_start : chunk_start + 3800],
                    "disable_web_page_preview": True,
                },
            )
            resp.raise_for_status()
        return True
    finally:
        if own_client:
            http.close()
