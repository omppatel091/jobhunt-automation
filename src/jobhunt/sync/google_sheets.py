"""Google Sheets live tracker sync for matched jobs and Govt/PSU deadlines."""

from __future__ import annotations

import csv
import logging
import os
from pathlib import Path
from typing import Any, Optional

from jobhunt.models import JobPosting

logger = logging.getLogger("jobhunt.sync.google_sheets")

SHEET_HEADERS = [
    "Job ID",
    "Title",
    "Company / Org",
    "Category",
    "Role Track",
    "Location",
    "Experience",
    "Salary / Pay",
    "GATE Required",
    "Contractual",
    "Deadline",
    "Match Score",
    "Eligibility Verdict",
    "Status",
    "Sources",
    "Apply URL",
    "PDF Notice URL",
    "First Seen",
]


def job_to_sheet_row(job: JobPosting) -> list[str]:
    """Serialize a JobPosting to a spreadsheet row matching SHEET_HEADERS."""
    exp = ""
    if job.experience_min is not None or job.experience_max is not None:
        exp = f"{job.experience_min or 0}-{job.experience_max or '?'} yrs"
    return [
        job.job_id,
        job.title,
        job.company_or_org,
        str(job.category),
        str(job.role_track) if job.role_track else "",
        job.location,
        exp,
        job.salary_or_pay,
        job.gate_required,
        "Yes" if job.is_contractual else "No",
        job.deadline_date or "",
        str(job.match_score) if job.match_score is not None else "",
        job.eligibility_verdict,
        str(job.status),
        ", ".join(job.alternate_sources),
        job.apply_url,
        job.notification_pdf_url,
        job.first_seen_at[:10],
    ]


def _get_or_create_worksheet(spreadsheet: Any, title: str) -> Any:
    try:
        ws = spreadsheet.worksheet(title)
    except Exception:
        ws = spreadsheet.add_worksheet(title=title, rows=500, cols=len(SHEET_HEADERS) + 2)
    existing_values = ws.get_all_values()
    if not existing_values:
        ws.append_row(SHEET_HEADERS, value_input_option="USER_ENTERED")
    return ws


def _upsert_rows(ws: Any, jobs: list[JobPosting]) -> int:
    rows = ws.get_all_values()
    id_to_row_num = {
        row[0]: idx
        for idx, row in enumerate(rows[1:], start=2)
        if row and row[0]
    }

    to_append: list[list[str]] = []
    updated = 0
    for job in jobs:
        row_data = job_to_sheet_row(job)
        if job.job_id in id_to_row_num:
            row_num = id_to_row_num[job.job_id]
            # Preserve manual user Status if already changed from 'new'
            existing_row = rows[row_num - 1]
            if len(existing_row) > 13 and existing_row[13] and existing_row[13] != "new":
                row_data[13] = existing_row[13]
            ws.update(f"A{row_num}:R{row_num}", [row_data], value_input_option="USER_ENTERED")
            updated += 1
        else:
            to_append.append(row_data)

    if to_append:
        ws.append_rows(to_append, value_input_option="USER_ENTERED")
    return len(to_append) + updated


def sync_jobs_to_sheets(
    jobs: list[JobPosting],
    deadlines: list[JobPosting],
    sheet_id: Optional[str] = None,
    sa_json: Optional[str] = None,
    gspread_client: Any = None,
) -> int:
    """Sync matched jobs and upcoming Govt/PSU deadlines to Google Sheets."""
    target_sheet_id = (sheet_id or os.getenv("GOOGLE_SHEET_ID", "")).strip()
    if not target_sheet_id:
        logger.info("GOOGLE_SHEET_ID not configured; skipping Google Sheets sync.")
        return 0

    if gspread_client is None:
        import gspread

        creds_path = (sa_json or os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON", "")).strip()
        if not creds_path:
            logger.info("GOOGLE_SERVICE_ACCOUNT_JSON not configured; skipping Google Sheets sync.")
            return 0
        gspread_client = gspread.service_account(filename=creds_path)

    spreadsheet = gspread_client.open_by_key(target_sheet_id)
    ws_all = _get_or_create_worksheet(spreadsheet, "All Matches")
    ws_deadlines = _get_or_create_worksheet(spreadsheet, "Govt & PSU Deadlines")

    count = _upsert_rows(ws_all, jobs)
    if deadlines:
        _upsert_rows(ws_deadlines, deadlines)
    return count


def export_jobs_to_csv(jobs: list[JobPosting], output_path: Path | str) -> Path:
    """Write jobs to a CSV file matching SHEET_HEADERS for gsheets CLI import."""
    dest = Path(output_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with dest.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(SHEET_HEADERS)
        for job in jobs:
            writer.writerow(job_to_sheet_row(job))
    return dest
