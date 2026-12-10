"""Tests for digest generation, Google Sheets sync, tailoring packet, and CLI."""

from datetime import date
from pathlib import Path

from jobhunt.cli import main as cli_main
from jobhunt.config import load_config
from jobhunt.models import ApplicationStatus, JobCategory, JobPosting, RoleTrack
from jobhunt.sync.google_sheets import SHEET_HEADERS, sync_jobs_to_sheets
from jobhunt.sync.notify import build_digest_html, build_digest_markdown, save_digest_files
from jobhunt.tailor.prompt_builder import generate_tailored_package

PROJECT_ROOT = Path(__file__).resolve().parents[1]


class _FakeWorksheet:
    def __init__(self, title: str) -> None:
        self.title = title
        self.rows: list[list[str]] = []

    def get_all_values(self) -> list[list[str]]:
        return self.rows

    def append_row(self, row: list[str], value_input_option: str = "") -> None:
        self.rows.append(row)

    def append_rows(self, rows: list[list[str]], value_input_option: str = "") -> None:
        self.rows.extend(rows)

    def update(self, range_name: str, values: list[list[str]], value_input_option: str = "") -> None:
        row_num = int(range_name.split(":")[0][1:])
        self.rows[row_num - 1] = values[0]


class _FakeSpreadsheet:
    def __init__(self) -> None:
        self.sheets: dict[str, _FakeWorksheet] = {}

    def worksheet(self, title: str) -> _FakeWorksheet:
        if title not in self.sheets:
            raise KeyError(title)
        return self.sheets[title]

    def add_worksheet(self, title: str, rows: int = 100, cols: int = 20) -> _FakeWorksheet:
        ws = _FakeWorksheet(title)
        self.sheets[title] = ws
        return ws


class _FakeGSpreadClient:
    def __init__(self) -> None:
        self.spreadsheet = _FakeSpreadsheet()

    def open_by_key(self, key: str) -> _FakeSpreadsheet:
        return self.spreadsheet


def test_digest_and_tailor_and_sheets_sync(tmp_path: Path) -> None:
    cfg = load_config(PROJECT_ROOT)
    cfg.root = tmp_path
    (tmp_path / "profile").mkdir(parents=True, exist_ok=True)
    (tmp_path / "profile" / "master_resume.md").write_text("# Resume\nPython, Playwright, Aspen", encoding="utf-8")
    (tmp_path / "profile" / "cover_letter_base.md").write_text(
        "Dear {{company}}, applying for {{title}} ({{matched_skills}}).", encoding="utf-8"
    )

    job = JobPosting(
        title="QA Automation Test Engineer",
        company_or_org="BrowserStack",
        category=JobCategory.ATS_DIRECT,
        role_track=RoleTrack.QA_SDET,
        source="greenhouse:browserstack",
        location="Mumbai, India",
        apply_url="https://boards.greenhouse.io/browserstack/jobs/55",
        raw_description="Playwright, Pytest, Selenium, API testing, CI/CD.",
        match_score=88,
        eligibility_verdict="Eligible",
    )
    govt_dl = JobPosting(
        title="Project Associate - Chemical Simulation",
        company_or_org="CSIR-CSMCRI",
        category=JobCategory.CENTRAL_GOVT,
        role_track=RoleTrack.CHEM_SOFTWARE,
        source="csir_csmcri",
        location="Bhavnagar, Gujarat",
        deadline_date="2026-12-12",
        gate_required="none",
        apply_url="https://www.csmcri.res.in/jobs/9",
    )

    md = build_digest_markdown([job, govt_dl], [govt_dl], run_date=date(2026, 12, 8))
    html = build_digest_html([job, govt_dl], [govt_dl], run_date=date(2026, 12, 8))
    md_path, html_path = save_digest_files(cfg, md, html, run_date=date(2026, 12, 8))
    assert md_path.exists() and html_path.exists()
    assert "QA Automation Test Engineer" in md
    assert "Urgent Govt &amp; PSU Deadlines" in html

    out_dir = generate_tailored_package(job, cfg)
    assert (out_dir / "cover_letter.md").exists()
    assert (out_dir / "resume_notes.md").exists()
    assert (out_dir / "ai_prompt.md").exists()

    fake_client = _FakeGSpreadClient()
    synced = sync_jobs_to_sheets([job, govt_dl], [govt_dl], sheet_id="abc123", gspread_client=fake_client)
    assert synced == 2
    ws_all = fake_client.spreadsheet.sheets["All Matches"]
    assert ws_all.rows[0] == SHEET_HEADERS
    # Simulate user marking status as applied in sheet, then re-sync
    ws_all.rows[1][13] = ApplicationStatus.APPLIED.value
    sync_jobs_to_sheets([job, govt_dl], [govt_dl], sheet_id="abc123", gspread_client=fake_client)
    assert ws_all.rows[1][13] == "applied"


def test_cli_stats_smoke() -> None:
    rc = cli_main(["--root", str(PROJECT_ROOT), "stats"])
    assert rc == 0
