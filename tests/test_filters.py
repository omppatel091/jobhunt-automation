"""Tests for strict role classification and 0-3 year experience filtering."""

from pathlib import Path

from jobhunt.config import load_config
from jobhunt.filters import filter_job
from jobhunt.models import JobCategory, JobPosting, RoleTrack

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _make_job(**overrides: object) -> JobPosting:
    defaults = {
        "title": "QA Automation Engineer",
        "company_or_org": "Acme Tech",
        "category": JobCategory.PRIVATE_PORTAL,
        "source": "naukri",
        "location": "Ahmedabad, Gujarat",
        "apply_url": "https://example.com/jobs/1",
        "raw_description": "0-2 years experience in Playwright, Pytest, Selenium.",
    }
    defaults.update(overrides)
    return JobPosting(**defaults)  # type: ignore[arg-type]


def test_accepts_qa_sdet_role() -> None:
    cfg = load_config(PROJECT_ROOT)
    job = _make_job(title="SDET / QA Automation Test Engineer", apply_url="https://example.com/qa")
    kept = filter_job(job, cfg)
    assert kept is not None
    assert kept.role_track == RoleTrack.QA_SDET


def test_accepts_ai_ml_role() -> None:
    cfg = load_config(PROJECT_ROOT)
    job = _make_job(
        title="Junior AI/ML Engineer",
        raw_description="0-2 yrs PyTorch, LangChain, RAG, FastAPI.",
        apply_url="https://example.com/aiml",
    )
    kept = filter_job(job, cfg)
    assert kept is not None
    assert kept.role_track == RoleTrack.AI_ML


def test_accepts_chemical_engineering_software_role() -> None:
    cfg = load_config(PROJECT_ROOT)
    job = _make_job(
        title="Software Engineer - Process Simulation",
        raw_description="Requires Chemical Engineering knowledge, Aspen HYSYS, DWSIM, and Python.",
        apply_url="https://example.com/chem",
    )
    kept = filter_job(job, cfg)
    assert kept is not None
    assert kept.role_track == RoleTrack.CHEM_SOFTWARE


def test_rejects_generic_it_software_engineer() -> None:
    cfg = load_config(PROJECT_ROOT)
    for bad_title in (
        "Software Engineer - Backend",
        "Full Stack Developer (React / Node.js)",
        "Associate Software Developer (Java)",
        "Frontend Engineer",
    ):
        job = _make_job(
            title=bad_title,
            raw_description="1-2 years building web APIs with Java, Spring Boot, React, SQL.",
            apply_url=f"https://example.com/{bad_title.replace(' ', '-')}",
        )
        assert filter_job(job, cfg) is None, f"Should reject generic IT title: {bad_title}"


def test_rejects_high_experience_and_senior_titles() -> None:
    cfg = load_config(PROJECT_ROOT)
    senior_job = _make_job(title="Senior QA Automation Lead", raw_description="6+ years experience")
    assert filter_job(senior_job, cfg) is None

    exp_job = _make_job(title="ML Engineer", raw_description="Required experience: 4-7 years")
    assert filter_job(exp_job, cfg) is None


def test_rejects_expired_deadline() -> None:
    cfg = load_config(PROJECT_ROOT)
    expired = _make_job(
        title="QA Automation Engineer",
        deadline_date="2025-01-10",
        apply_url="https://example.com/expired",
    )
    assert filter_job(expired, cfg) is None
