"""Daily digest builder and Email / Telegram delivery."""

from __future__ import annotations

import html
import logging
import os
import re
import smtplib
from datetime import date, timedelta
from email.message import EmailMessage
from pathlib import Path
from typing import Optional

import httpx

from jobhunt.config import AppConfig
from jobhunt.models import JobCategory, JobPosting, RoleTrack
from jobhunt.security import sanitize_posting_text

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
    "halol",
    "dahej",
    "vapi",
    "hazira",
    "jamnagar",
    "bhavnagar",
    "rajkot",
)


def _is_gujarat_job(job: JobPosting) -> bool:
    if job.category == JobCategory.GUJARAT_GOVT:
        return True
    haystack = f"{job.location} {job.title}".lower()
    return any(hint in haystack for hint in _GUJARAT_HINTS)


_MARKDOWN_NOISE_RE = re.compile(r"(?:https?://\S+|[*_`#>]+)")


def _format_experience(job: JobPosting) -> str:
    if job.experience_min is not None and job.experience_max is not None:
        lo = int(job.experience_min) if float(job.experience_min).is_integer() else job.experience_min
        hi = int(job.experience_max) if float(job.experience_max).is_integer() else job.experience_max
        return f"Exp: {lo}–{hi} yrs"
    if job.experience_min is not None:
        lo = int(job.experience_min) if float(job.experience_min).is_integer() else job.experience_min
        return "Fresher / 0+ yrs" if lo == 0 else f"Exp: {lo}+ yrs"
    return ""


def _summarize_description(job: JobPosting, max_len: int = 190) -> str:
    """Produce a concise, clean single-paragraph JD snippet for email cards."""
    raw = job.raw_description or ""
    if not raw:
        return ""
    cleaned, _ = sanitize_posting_text(raw)
    cleaned = _MARKDOWN_NOISE_RE.sub(" ", cleaned)
    cleaned = " ".join(cleaned.split())
    title = (job.title or "").strip()
    if title and cleaned.lower().startswith(title.lower()):
        cleaned = cleaned[len(title) :].lstrip(" :-–|•")
    if len(cleaned) <= max_len:
        return cleaned
    cut = cleaned[:max_len].rsplit(" ", 1)[0].rstrip(" ,;:-")
    return f"{cut}…" if cut else f"{cleaned[:max_len]}…"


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
            post_str = f" | Posted: {job.posted_date}" if job.posted_date else ""
            exp_str = f" | {_format_experience(job)}" if _format_experience(job) else ""
            dl_str = f" | Deadline: {job.deadline_date}" if job.deadline_date else ""
            summary = _summarize_description(job, max_len=160)
            lines.append(
                f"- **{job.title}** @ *{job.company_or_org}* ({job.location}{post_str}{exp_str}{dl_str}{score_str}) "
                f"via `{', '.join(job.alternate_sources)}` — [Apply]({job.apply_url})"
            )
            if summary:
                lines.append(f"  - {summary}")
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
            post_str = f" | Posted: {job.posted_date}" if job.posted_date else ""
            exp_str = f" | {_format_experience(job)}" if _format_experience(job) else ""
            sal_str = f" | {job.salary_or_pay}" if job.salary_or_pay else ""
            summary = _summarize_description(job, max_len=160)
            lines.append(
                f"- **{job.title}** @ *{job.company_or_org}* ({job.location}{post_str}{exp_str}{sal_str}{score_str}) "
                f"via `{', '.join(job.alternate_sources)}` — [Apply]({job.apply_url})"
            )
            if summary:
                lines.append(f"  - {summary}")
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


def _short_title(title: str, limit: int = 105) -> str:
    cleaned = " ".join((title or "").split())
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: limit - 1].rstrip() + "…"


def _badge(label: str, bg: str, fg: str) -> str:
    return (
        f"<span style='display:inline-block;background:{bg};color:{fg};font-size:11px;"
        f"font-weight:600;padding:2px 8px;border-radius:12px;margin-right:6px;'>"
        f"{html.escape(label)}</span>"
    )


def build_digest_html(
    new_jobs: list[JobPosting],
    deadlines: list[JobPosting],
    attention_needed: list[str] | None = None,
    run_date: Optional[date] = None,
) -> str:
    """Render a clean, card-based Gmail-safe HTML email digest."""
    today = run_date or date.today()
    gujarat_jobs = [j for j in new_jobs if _is_gujarat_job(j)]
    remaining_jobs = [j for j in new_jobs if not _is_gujarat_job(j)]

    parts = [
        "<!DOCTYPE html><html><body style='margin:0;padding:16px;background-color:#f3f4f6;"
        "font-family:Segoe UI,Roboto,Arial,sans-serif;color:#111827;line-height:1.45;'>",
        "<div style='max-width:680px;margin:0 auto;'>",
        "<div style='background:#0f172a;color:#ffffff;padding:20px 24px;border-radius:10px;margin-bottom:16px;'>",
        f"<div style='font-size:20px;font-weight:700;margin-bottom:6px;'>JobHunt Daily Digest — {today.isoformat()}</div>",
        "<div style='font-size:13px;color:#cbd5e1;'>"
        f"<strong>{len(new_jobs)}</strong> New Matches &nbsp;&bull;&nbsp; "
        f"<strong>{len(gujarat_jobs)}</strong> Gujarat Priority &nbsp;&bull;&nbsp; "
        f"<strong>{len(deadlines)}</strong> Deadlines (&le;7d)</div>",
        "</div>",
    ]

    if attention_needed:
        parts.append(
            "<div style='background:#fef3c7;border-left:4px solid #d97706;padding:12px 16px;"
            "border-radius:6px;margin-bottom:16px;'>"
            "<div style='font-weight:700;color:#92400e;margin-bottom:6px;'>Action Needed (Portal Session)</div><ul style='margin:0;padding-left:18px;'>"
        )
        for msg in attention_needed:
            parts.append(f"<li style='font-size:13px;color:#78350f;'>{html.escape(msg)}</li>")
        parts.append("</ul></div>")

    if deadlines:
        parts.append(
            "<div style='background:#fef2f2;border:1px solid #fecaca;border-left:4px solid #dc2626;"
            "padding:14px 18px;border-radius:8px;margin-bottom:18px;'>"
            "<div style='font-size:15px;font-weight:700;color:#991b1b;margin-bottom:10px;'>"
            "Urgent Govt &amp; PSU Deadlines</div>"
        )
        for j in deadlines:
            parts.append(
                "<div style='padding:8px 0;border-top:1px solid #fee2e2;'>"
                f"<div style='font-size:13px;font-weight:600;color:#111827;'>"
                f"[{html.escape(j.deadline_date or '')}] "
                f"<a href='{html.escape(j.apply_url)}' style='color:#991b1b;text-decoration:none;'>"
                f"{html.escape(_short_title(j.title))}</a></div>"
                f"<div style='font-size:12px;color:#4b5563;margin-top:2px;'>"
                f"{html.escape(j.company_or_org)} &nbsp;|&nbsp; GATE: {html.escape(j.gate_required)}</div>"
                "</div>"
            )
        parts.append("</div>")

    def _render_job_list(
        title: str,
        items: list[JobPosting],
        accent: str = "#2563eb",
        max_items: Optional[int] = 25,
    ) -> None:
        if not items:
            return
        parts.append(
            f"<div style='margin-bottom:20px;'>"
            f"<div style='font-size:15px;font-weight:700;color:#0f172a;border-left:4px solid {accent};"
            f"padding-left:10px;margin-bottom:10px;'>{html.escape(title)} ({len(items)})</div>"
        )
        shown = items if max_items is None else items[:max_items]
        recent_cutoff = (today - timedelta(days=2)).isoformat()
        for j in shown:
            badges: list[str] = []
            if j.match_score is not None:
                if j.match_score >= 80:
                    badges.append(_badge(f"Score {j.match_score}", "#dcfce7", "#166534"))
                elif j.match_score >= 65:
                    badges.append(_badge(f"Score {j.match_score}", "#dbeafe", "#1e40af"))
                else:
                    badges.append(_badge(f"Score {j.match_score}", "#f3f4f6", "#374151"))
            if j.posted_date:
                if j.posted_date >= recent_cutoff:
                    badges.append(_badge(f"Posted {j.posted_date}", "#dcfce7", "#166534"))
                else:
                    badges.append(_badge(f"Posted {j.posted_date}", "#f1f5f9", "#475569"))
            if j.role_track and j.role_track in _TRACK_LABELS:
                short_track = {
                    RoleTrack.QA_SDET: "QA / SDET",
                    RoleTrack.AI_ML: "AI / ML",
                    RoleTrack.CHEM_SOFTWARE: "Chem + Tech",
                }[j.role_track]
                badges.append(_badge(short_track, "#e0e7ff", "#3730a3"))
            exp_text = _format_experience(j)
            if exp_text:
                badges.append(_badge(exp_text, "#fef9c3", "#854d0e"))
            if j.deadline_date:
                badges.append(_badge(f"Deadline {j.deadline_date}", "#fee2e2", "#991b1b"))
            if j.gate_required and j.gate_required != "unknown":
                badges.append(_badge(f"GATE: {j.gate_required}", "#ede9fe", "#5b21b6"))
            if j.is_contractual:
                badges.append(_badge("Contractual", "#fef3c7", "#92400e"))
            for src in j.alternate_sources[:2]:
                badges.append(_badge(src, "#f1f5f9", "#475569"))

            sub_bits = [j.company_or_org, j.location]
            if j.posted_date:
                sub_bits.append(f"Posted {j.posted_date}")
            if exp_text:
                sub_bits.append(exp_text)
            if j.salary_or_pay:
                sub_bits.append(j.salary_or_pay)
            sub_line = " &bull; ".join(html.escape(b) for b in sub_bits if b)
            summary = _summarize_description(j, max_len=190)
            summary_html = (
                f"<div style='font-size:12.5px;color:#334155;margin:0 0 8px 0;line-height:1.4;'>"
                f"{html.escape(summary)}</div>"
                if summary
                else ""
            )

            parts.append(
                "<div style='background:#ffffff;border:1px solid #e5e7eb;border-radius:8px;"
                "padding:14px 16px;margin-bottom:10px;'>"
                "<table width='100%' cellpadding='0' cellspacing='0' border='0'><tr>"
                "<td style='vertical-align:top;padding-right:12px;'>"
                f"<div style='font-size:15px;font-weight:700;color:#0f172a;margin-bottom:4px;'>"
                f"<a href='{html.escape(j.apply_url)}' style='color:#0f172a;text-decoration:none;'>"
                f"{html.escape(_short_title(j.title))}</a></div>"
                f"<div style='font-size:12.5px;color:#4b5563;margin-bottom:6px;'>{sub_line}</div>"
                f"{summary_html}"
                f"<div>{''.join(badges)}</div>"
                "</td>"
                "<td style='vertical-align:middle;text-align:right;white-space:nowrap;'>"
                f"<a href='{html.escape(j.apply_url)}' style='display:inline-block;background:{accent};"
                "color:#ffffff;font-size:12px;font-weight:600;padding:8px 14px;border-radius:6px;"
                "text-decoration:none;'>Apply &rarr;</a>"
                "</td></tr></table></div>"
            )
        parts.append("</div>")

    _render_job_list("Priority: Gujarat Jobs", gujarat_jobs, accent="#0f766e", max_items=None)

    govt_cats = {JobCategory.CENTRAL_GOVT, JobCategory.GUJARAT_GOVT, JobCategory.PSU}
    govt_jobs = [j for j in remaining_jobs if j.category in govt_cats]
    private_jobs = [j for j in remaining_jobs if j.category not in govt_cats]

    _render_job_list(
        f"All-India & Remote — {_TRACK_LABELS[RoleTrack.QA_SDET]}",
        [j for j in private_jobs if j.role_track == RoleTrack.QA_SDET],
        accent="#2563eb",
    )
    _render_job_list(
        f"All-India & Remote — {_TRACK_LABELS[RoleTrack.AI_ML]}",
        [j for j in private_jobs if j.role_track == RoleTrack.AI_ML],
        accent="#7c3aed",
    )
    _render_job_list(
        f"All-India & Remote — {_TRACK_LABELS[RoleTrack.CHEM_SOFTWARE]}",
        [j for j in private_jobs if j.role_track == RoleTrack.CHEM_SOFTWARE],
        accent="#d97706",
    )
    _render_job_list("New Central Govt & PSU Notices", govt_jobs, accent="#334155")

    parts.append(
        "<div style='font-size:11px;color:#6b7280;text-align:center;margin-top:20px;'>"
        "Automated by JobHunt • Sent only for newly discovered QA/SDET, AI/ML &amp; Chemical+Tech postings."
        "</div></div></body></html>"
    )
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
