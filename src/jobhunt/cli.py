"""Command-line interface for the JobHunt automation workflow."""

from __future__ import annotations

import argparse
import logging
from datetime import datetime, timedelta, timezone
from typing import Sequence

from rich.console import Console
from rich.table import Table

from jobhunt.config import AppConfig, load_config
from jobhunt.db import JobDatabase
from jobhunt.filters import filter_job
from jobhunt.models import ApplicationStatus, JobCategory, JobPosting
from jobhunt.security import sanitize_posting_text
from jobhunt.sources.aggregators import AggregatorsSource
from jobhunt.sources.ats_boards import ATSBoardsSource
from jobhunt.sources.base import BaseSource, url_has_stale_year
from jobhunt.sources.browser_portals import BrowserPortalsSource, PORTAL_LOGIN_URLS, interactive_login
from jobhunt.sources.central_govt import CentralGovtSource
from jobhunt.sources.freehire import FreehireSource
from jobhunt.sources.gujarat_govt import GujaratGovtSource
from jobhunt.sources.linkedin_guest import LinkedInGuestSource
from jobhunt.sources.psu import PSUSource
from jobhunt.sources.public_portals import PublicPortalsSource
from jobhunt.sources.tinyfish_careers import TinyFishCareersSource
from jobhunt.sync.google_sheets import export_jobs_to_csv, sync_jobs_to_sheets
from jobhunt.sync.notion import sync_jobs_to_notion
from jobhunt.sync.notify import (
    _is_gujarat_job,
    build_digest_html,
    build_digest_markdown,
    save_digest_files,
    send_email_digest,
    send_telegram_digest,
)
from jobhunt.tailor.prompt_builder import generate_tailored_package, score_job_against_profile

console = Console()


def _build_sources(tier: str) -> list[BaseSource]:
    registry: dict[str, BaseSource] = {
        "ats": ATSBoardsSource(),
        "freehire": FreehireSource(),
        "tinyfish": TinyFishCareersSource(),
        "aggregators": AggregatorsSource(),
        "public_portals": PublicPortalsSource(),
        "linkedin_guest": LinkedInGuestSource(),
        "browser": BrowserPortalsSource(),
        "central_govt": CentralGovtSource(),
        "gujarat_govt": GujaratGovtSource(),
        "psu": PSUSource(),
    }
    if tier == "all":
        return list(registry.values())
    if tier == "private":
        return [
            registry["ats"],
            registry["freehire"],
            registry["tinyfish"],
            registry["aggregators"],
            registry["public_portals"],
            registry["linkedin_guest"],
            registry["browser"],
        ]
    if tier == "govt":
        return [registry["central_govt"], registry["gujarat_govt"], registry["psu"]]
    if tier in registry:
        return [registry[tier]]
    raise ValueError(f"Unknown tier '{tier}'")


def cmd_fetch(cfg: AppConfig, tier: str, include_browser: bool) -> int:
    sources = _build_sources(tier)
    if not include_browser:
        sources = [s for s in sources if s.name != "browser_portals"]

    total_raw = 0
    total_kept = 0
    total_new = 0
    attention_notes: list[str] = []

    with JobDatabase(cfg.db_path) as db:
        for source in sources:
            console.print(f"[cyan]Fetching[/cyan] {source.name}...")
            try:
                raw_jobs = source.fetch(cfg)
                if isinstance(source, BrowserPortalsSource):
                    attention_notes.extend(source.last_status.needs_attention)
                kept_jobs: list[JobPosting] = []
                for raw in raw_jobs:
                    filtered = filter_job(raw, cfg)
                    if filtered is None:
                        continue
                    score, verdict, _, _ = score_job_against_profile(filtered, cfg)
                    filtered.match_score = score
                    filtered.eligibility_verdict = verdict
                    kept_jobs.append(filtered)

                kept_count, new_count = db.upsert_many(kept_jobs)
                db.record_fetch_run(source.name, "ok", fetched_count=len(raw_jobs), new_count=new_count)
                total_raw += len(raw_jobs)
                total_kept += kept_count
                total_new += new_count
                console.print(
                    f"  [green]done[/green] raw={len(raw_jobs)} matched={kept_count} new={new_count}"
                )
            except Exception as exc:
                db.record_fetch_run(source.name, "error", error_message=str(exc))
                console.print(f"  [red]error[/red] {source.name}: {exc}")

    if attention_notes:
        console.print("[yellow]Portal session attention needed:[/yellow]")
        for note in attention_notes:
            console.print(f"  - {note}")

    console.print(
        f"[bold green]Summary:[/bold green] raw={total_raw}, matched={total_kept}, newly_added={total_new}"
    )
    return 0


def cmd_report(
    cfg: AppConfig,
    hours: int,
    send_email: bool,
    send_telegram: bool,
    sync_sheets: bool,
    sync_notion: bool,
    strict_email: bool = False,
    require_date: bool = False,
) -> int:
    since_iso = (datetime.now(timezone.utc) - timedelta(hours=hours)).replace(microsecond=0).isoformat()
    govt_cats = {JobCategory.CENTRAL_GOVT, JobCategory.GUJARAT_GOVT, JobCategory.PSU}
    with JobDatabase(cfg.db_path) as db:
        raw_new = db.query_jobs(
            since_iso=since_iso,
            only_unemailed=send_email,
            limit=250,
        )
        new_jobs = [
            j
            for j in raw_new
            if filter_job(j, cfg) is not None
            and not url_has_stale_year(j.apply_url)
            and (
                not require_date
                or j.posted_date is not None
                or (j.category in govt_cats and j.deadline_date is not None)
                or (j.source.startswith("tinyfish:") and len(j.raw_description) >= 200)
            )
        ]
        deadlines = db.get_upcoming_deadlines(days_ahead=7, govt_only=True)
        all_active = db.query_jobs(limit=500)

        md_text = build_digest_markdown(new_jobs, deadlines)
        html_text = build_digest_html(new_jobs, deadlines)
        md_path, html_path = save_digest_files(cfg, md_text, html_text)
        matches_csv = export_jobs_to_csv(all_active, cfg.digests_dir / "latest_matches.csv")
        deadlines_csv = export_jobs_to_csv(deadlines, cfg.digests_dir / "latest_deadlines.csv")
        console.print(f"Saved digest: [link=file://{md_path}]{md_path}[/link] & {html_path}")
        console.print(f"Saved CSV exports: {matches_csv} & {deadlines_csv}")

        if send_email:
            if not new_jobs and not deadlines:
                console.print("Email delivery: skipped (0 new unemailed postings today)")
            else:
                sent = send_email_digest(
                    subject=f"JobHunt Daily Digest — {len(new_jobs)} new matches, {len(deadlines)} deadlines",
                    html_body=html_text,
                    text_body=md_text,
                )
                if sent:
                    db.mark_emailed([j.job_id for j in new_jobs])
                console.print(f"Email delivery: {'sent' if sent else 'skipped (missing SMTP env)'}")
                if strict_email and not sent:
                    console.print("[red]Strict email enabled and SMTP credentials are missing.[/red]")
                    return 1

    if send_telegram:
        sent_tg = send_telegram_digest(md_text)
        console.print(f"Telegram delivery: {'sent' if sent_tg else 'skipped (missing Telegram env)'}")

    if sync_sheets:
        synced = sync_jobs_to_sheets(all_active, deadlines)
        console.print(f"Google Sheets sync: {synced} rows processed")

    if sync_notion:
        synced_n = sync_jobs_to_notion(new_jobs)
        console.print(f"Notion sync: {synced_n} pages created")
    return 0


def cmd_tailor(cfg: AppConfig, job_id: str | None, top_n: int) -> int:
    with JobDatabase(cfg.db_path) as db:
        if job_id:
            job = db.get_job(job_id)
            if not job:
                console.print(f"[red]Job ID not found:[/red] {job_id}")
                return 1
            jobs = [job]
        else:
            jobs = db.query_jobs(limit=top_n)

    for job in jobs:
        out_dir = generate_tailored_package(job, cfg)
        console.print(f"Generated tailored package for [bold]{job.job_id}[/bold] ({job.title}) -> {out_dir}")
    return 0


def cmd_deadlines(cfg: AppConfig, days: int) -> int:
    with JobDatabase(cfg.db_path) as db:
        items = db.get_upcoming_deadlines(days_ahead=days)
    table = Table(title=f"Upcoming Deadlines (Next {days} Days)")
    table.add_column("Job ID")
    table.add_column("Deadline")
    table.add_column("Title")
    table.add_column("Organization")
    table.add_column("GATE")
    table.add_column("Status")
    for j in items:
        table.add_row(j.job_id, j.deadline_date or "", j.title, j.company_or_org, j.gate_required, str(j.status))
    console.print(table)
    return 0


def cmd_stats(cfg: AppConfig) -> int:
    with JobDatabase(cfg.db_path) as db:
        stats = db.stats()
    console.print("[bold]JobHunt Database Stats[/bold]", stats)
    return 0


def cmd_shortlist(
    cfg: AppConfig,
    top_n: int,
    track: str | None,
    status: str | None,
    gujarat_only: bool,
) -> int:
    with JobDatabase(cfg.db_path) as db:
        items = db.query_jobs(role_track=track, status=status, limit=max(top_n * 4, 100))

    if gujarat_only:
        items = [j for j in items if _is_gujarat_job(j)]
    else:
        items = sorted(items, key=lambda j: (1 if _is_gujarat_job(j) else 0, j.match_score or -1), reverse=True)

    shown = items[:top_n]
    table = Table(title=f"JobHunt Shortlist ({len(shown)} of {len(items)})")
    table.add_column("Job ID", no_wrap=True)
    table.add_column("Score", justify="right")
    table.add_column("Track", no_wrap=True)
    table.add_column("Location")
    table.add_column("Company")
    table.add_column("Title")
    table.add_column("Status", no_wrap=True)
    for j in shown:
        table.add_row(
            j.job_id,
            str(j.match_score if j.match_score is not None else "-"),
            str(j.role_track or "-"),
            j.location,
            j.company_or_org,
            j.title[:65],
            str(j.status),
        )
    console.print(table)
    return 0


def cmd_inspect(cfg: AppConfig, job_id: str) -> int:
    with JobDatabase(cfg.db_path) as db:
        job = db.get_job(job_id)
    if not job:
        console.print(f"[red]Job ID not found:[/red] {job_id}")
        return 1

    clean_desc, sec_warnings = sanitize_posting_text(job.raw_description)
    score, verdict, matched, missing = score_job_against_profile(job, cfg)
    console.print(f"[bold cyan]{job.title}[/bold cyan] @ [bold]{job.company_or_org}[/bold]")
    console.print(f"ID: {job.job_id} | Track: {job.role_track} | Score: {score}/100 ({verdict}) | Status: {job.status}")
    console.print(f"Location: {job.location} | Posted: {job.posted_date or 'n/a'} | Deadline: {job.deadline_date or 'n/a'}")
    console.print(f"Sources: {', '.join(job.alternate_sources)} | Apply URL: {job.apply_url}")
    console.print(f"Matched skills: {', '.join(matched) or 'none'}")
    console.print(f"Missing skills: {', '.join(missing) or 'none'}")
    if sec_warnings:
        console.print(f"[yellow]Posting integrity flags:[/yellow] {', '.join(sec_warnings)}")
    console.print("\n[bold]Sanitized Description:[/bold]")
    console.print(clean_desc[:3500])
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="jobhunt", description="Automated India Job Search Workflow")
    parser.add_argument("--root", default=None, help="Override project root path")
    parser.add_argument("-v", "--verbose", action="store_true", help="Enable debug logging")
    sub = parser.add_subparsers(dest="command", required=True)

    p_fetch = sub.add_parser("fetch", help="Fetch and filter jobs across portals")
    p_fetch.add_argument(
        "--tier",
        default="all",
        choices=[
            "all",
            "private",
            "govt",
            "ats",
            "freehire",
            "tinyfish",
            "aggregators",
            "public_portals",
            "linkedin_guest",
            "browser",
            "central_govt",
            "gujarat_govt",
            "psu",
        ],
    )
    p_fetch.add_argument("--no-browser", action="store_true", help="Skip Playwright browser portals")

    p_login = sub.add_parser("login", help="Interactive one-time login for Naukri/Apna/LinkedIn/Foundit/Internshala")
    p_login.add_argument("portal", choices=list(PORTAL_LOGIN_URLS.keys()))

    p_rep = sub.add_parser("report", help="Generate daily digest and sync to Email / Google Sheets")
    p_rep.add_argument("--hours", type=int, default=24)
    p_rep.add_argument("--send-email", action="store_true")
    p_rep.add_argument("--strict-email", action="store_true")
    p_rep.add_argument("--require-date", action="store_true")
    p_rep.add_argument("--send-telegram", action="store_true")
    p_rep.add_argument("--sync-sheets", action="store_true")
    p_rep.add_argument("--sync-notion", action="store_true")

    p_tailor = sub.add_parser("tailor", help="Generate tailored resume notes and cover letter drafts")
    p_tailor.add_argument("job_id", nargs="?", default=None)
    p_tailor.add_argument("--top", type=int, default=5)

    p_status = sub.add_parser("status", help="Update application status for a job ID")
    p_status.add_argument("job_id")
    p_status.add_argument("new_status", choices=[s.value for s in ApplicationStatus])

    p_dl = sub.add_parser("deadlines", help="List upcoming Govt/PSU application deadlines")
    p_dl.add_argument("--days", type=int, default=7)

    sub.add_parser("stats", help="Show database job counts")

    p_short = sub.add_parser("shortlist", help="Triage top ranked matching jobs from SQLite")
    p_short.add_argument("--top", type=int, default=15)
    p_short.add_argument("--track", choices=["qa_sdet", "ai_ml", "chem_software"], default=None)
    p_short.add_argument("--status", choices=[s.value for s in ApplicationStatus], default="new")
    p_short.add_argument("--gujarat-only", action="store_true")

    p_insp = sub.add_parser("inspect", help="Inspect full sanitized posting & fit details for a Job ID")
    p_insp.add_argument("job_id")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    cfg = load_config(args.root)

    if args.command == "fetch":
        return cmd_fetch(cfg, args.tier, include_browser=not args.no_browser)
    if args.command == "login":
        interactive_login(args.portal, cfg)
        return 0
    if args.command == "report":
        return cmd_report(
            cfg,
            args.hours,
            args.send_email,
            args.send_telegram,
            args.sync_sheets,
            sync_notion=args.sync_notion,
            strict_email=args.strict_email,
            require_date=args.require_date,
        )
    if args.command == "tailor":
        return cmd_tailor(cfg, args.job_id, args.top)
    if args.command == "status":
        with JobDatabase(cfg.db_path) as db:
            ok = db.update_status(args.job_id, args.new_status)
        console.print("Updated." if ok else f"[red]Job ID not found:[/red] {args.job_id}")
        return 0 if ok else 1
    if args.command == "deadlines":
        return cmd_deadlines(cfg, args.days)
    if args.command == "stats":
        return cmd_stats(cfg)
    if args.command == "shortlist":
        return cmd_shortlist(cfg, args.top, args.track, args.status, args.gujarat_only)
    if args.command == "inspect":
        return cmd_inspect(cfg, args.job_id)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
