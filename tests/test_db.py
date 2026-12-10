"""Tests for SQLite persistence, deduplication, and deadline queries."""

from datetime import date, timedelta
from pathlib import Path

from jobhunt.db import JobDatabase
from jobhunt.models import ApplicationStatus, JobCategory, JobPosting, RoleTrack


def test_cross_portal_deduplication_merges_sources(tmp_path: Path) -> None:
    db_path = tmp_path / "test.db"
    with JobDatabase(db_path) as db:
        j1 = JobPosting(
            title="AI/ML Engineer",
            company_or_org="Krutrim Pvt. Ltd.",
            category=JobCategory.PRIVATE_PORTAL,
            role_track=RoleTrack.AI_ML,
            source="naukri",
            location="Bengaluru, Karnataka",
            apply_url="https://www.naukri.com/job/123?utm_source=google",
            raw_description="Short desc",
        )
        j2 = JobPosting(
            title="AI/ML Engineer",
            company_or_org="Krutrim",
            category=JobCategory.PRIVATE_PORTAL,
            role_track=RoleTrack.AI_ML,
            source="linkedin_guest",
            location="Bengaluru",
            apply_url="https://www.linkedin.com/jobs/view/99999999",
            raw_description="Full detailed job description with PyTorch, RAG, and evaluation metrics.",
        )

        id1, is_new1 = db.upsert_job(j1)
        id2, is_new2 = db.upsert_job(j2)

        assert is_new1 is True
        assert is_new2 is False
        assert id1 == id2

        stored = db.get_job(id1)
        assert stored is not None
        assert stored.alternate_sources == ["naukri", "linkedin_guest"]
        assert "PyTorch" in stored.raw_description


def test_upcoming_deadlines_and_status_updates(tmp_path: Path) -> None:
    today = date(2026, 12, 8)
    with JobDatabase(tmp_path / "deadlines.db") as db:
        soon = JobPosting(
            title="Project Associate (Chemical + AI)",
            company_or_org="CSIR-CSMCRI",
            category=JobCategory.CENTRAL_GOVT,
            role_track=RoleTrack.CHEM_SOFTWARE,
            source="csir_csmcri",
            location="Bhavnagar",
            deadline_date=(today + timedelta(days=3)).isoformat(),
            apply_url="https://www.csmcri.res.in/jobs/1",
        )
        later = JobPosting(
            title="QA Engineer",
            company_or_org="GIL",
            category=JobCategory.GUJARAT_GOVT,
            role_track=RoleTrack.QA_SDET,
            source="gil",
            location="Gandhinagar",
            deadline_date=(today + timedelta(days=15)).isoformat(),
            apply_url="https://gil.gujarat.gov.in/jobs/2",
        )
        db.upsert_many([soon, later])

        due = db.get_upcoming_deadlines(days_ahead=7, today=today)
        assert [j.job_id for j in due] == [soon.job_id]

        assert db.update_status(soon.job_id, ApplicationStatus.APPLIED) is True
        assert db.get_upcoming_deadlines(days_ahead=7, today=today) == []
