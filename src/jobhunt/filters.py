"""Strict role-track classification, experience bounds, and Govt/PSU eligibility filtering."""

from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any, Optional

from jobhunt.config import AppConfig
from jobhunt.models import JobCategory, JobPosting, RoleTrack
from jobhunt.security import sanitize_posting_text
from jobhunt.sources.base import extract_posted_date, url_has_stale_year

_GOVT_CATEGORIES = frozenset({
    JobCategory.CENTRAL_GOVT,
    JobCategory.GUJARAT_GOVT,
    JobCategory.PSU,
})

_EXP_RANGE_RE = re.compile(
    r"(\d+(?:\.\d+)?)\s*(?:-|to|–)\s*(\d+(?:\.\d+)?)\s*(?:yrs?|years?)",
    re.IGNORECASE,
)
_EXP_MIN_RE = re.compile(
    r"(\d+(?:\.\d+)?)\s*\+?\s*(?:yrs?|years?)\s*(?:of\s+)?(?:exp|experience)?",
    re.IGNORECASE,
)
_FRESHER_RE = re.compile(r"\b(fresher|entry[- ]level|trainee|intern|0\s*year)\b", re.IGNORECASE)


def _contains_term(text: str, term: str) -> bool:
    """Match short alphanumeric tokens with word boundaries and longer phrases as substrings."""
    cleaned = term.strip().lower()
    if not cleaned:
        return False
    if len(cleaned) <= 4 and cleaned.isalnum():
        return re.search(rf"\b{re.escape(cleaned)}\b", text) is not None
    return cleaned in text


def _any_term(text: str, terms: list[str]) -> bool:
    return any(_contains_term(text, t) for t in terms)


def _count_terms(text: str, terms: list[str]) -> int:
    return sum(1 for t in terms if _contains_term(text, t))


def parse_experience_range(text: str) -> tuple[Optional[float], Optional[float]]:
    """Extract (min_years, max_years) from free text when present."""
    if not text:
        return None, None
    m = _EXP_RANGE_RE.search(text)
    if m:
        return float(m.group(1)), float(m.group(2))
    m_min = _EXP_MIN_RE.search(text)
    if m_min:
        val = float(m_min.group(1))
        return val, None
    if _FRESHER_RE.search(text):
        return 0.0, 1.0
    return None, None


def classify_role_track(
    job: JobPosting,
    keywords_cfg: dict[str, Any],
) -> Optional[RoleTrack]:
    """Classify a job strictly into QA/SDET, AI/ML, or Chemical+Software.

    Generic IT Software Engineer / SDE roles are rejected unless they require
    Chemical Engineering knowledge or belong to QA/SDET or AI/ML.
    """
    title_l = (job.title or "").lower()
    body_l = " ".join([
        job.raw_description or "",
        job.qualification or "",
        " ".join(job.skills or []),
    ]).lower()
    full_l = f"{title_l} {body_l}"

    exclude_seniority = keywords_cfg.get("exclude_seniority_keywords", [])
    if _any_term(title_l, exclude_seniority):
        return None

    tracks = keywords_cfg.get("tracks", {})
    chem_cfg = tracks.get("chem_software", {})
    qa_cfg = tracks.get("qa_sdet", {})
    ai_cfg = tracks.get("ai_ml", {})

    # 1. Chemical Engineering + Software / Simulation / Automation track
    if _any_term(full_l, chem_cfg.get("direct_phrases", [])):
        return RoleTrack.CHEM_SOFTWARE
    has_chem = _any_term(full_l, chem_cfg.get("chemical_keywords", []))
    has_tech = _any_term(full_l, chem_cfg.get("tech_keywords", []))
    if has_chem and has_tech:
        return RoleTrack.CHEM_SOFTWARE

    # 2. Check explicit title exclusions (drops generic IT SWE/SDE/Full-Stack/etc.)
    exclude_titles = keywords_cfg.get("exclude_title_keywords", [])
    title_excluded = _any_term(title_l, exclude_titles)

    # 3. QA / SDET / Test Automation track
    if not title_excluded:
        if _any_term(title_l, qa_cfg.get("title_keywords", [])):
            return RoleTrack.QA_SDET
        if _count_terms(body_l, qa_cfg.get("body_keywords", [])) >= 2:
            return RoleTrack.QA_SDET

    # 4. AI / ML Engineer track
    if not title_excluded:
        if _any_term(title_l, ai_cfg.get("title_keywords", [])):
            return RoleTrack.AI_ML
        if _count_terms(body_l, ai_cfg.get("body_keywords", [])) >= 2:
            return RoleTrack.AI_ML

    # 5. Govt/PSU postings often use generic post names ("Scientist-B", "GET", "Project Associate").
    if job.category in _GOVT_CATEGORIES and not title_excluded:
        govt_terms = keywords_cfg.get("govt_it_chem_keywords", [])
        if has_chem or _any_term(full_l, ["chemical", "petrochemical", "csmcri", "gsfc", "gnfc", "gacl"]):
            return RoleTrack.CHEM_SOFTWARE
        if _any_term(full_l, qa_cfg.get("title_keywords", [])):
            return RoleTrack.QA_SDET
        if _any_term(full_l, ai_cfg.get("title_keywords", [])):
            return RoleTrack.AI_ML
        if _any_term(full_l, govt_terms) and _any_term(
            full_l, ["ai", "ml", "machine learning", "data science", "information technology", "computer science"]
        ):
            return RoleTrack.AI_ML

    return None


def is_experience_eligible(job: JobPosting, max_years: float = 3.0) -> bool:
    """Return True if minimum required experience is within [0, max_years]."""
    exp_min = job.experience_min
    if exp_min is None:
        parsed_min, _ = parse_experience_range(f"{job.title} {job.raw_description}")
        exp_min = parsed_min
    if exp_min is not None and exp_min > max_years:
        return False
    return True


_SEO_AGGREGATOR_SOURCES = frozenset({
    "freshersnow",
    "indgovtjobs",
    "sarkariresult",
    "freejobalert_central",
    "freejobalert_gujarat",
    "freejobalert_psu",
})

_STALE_POST_RE = re.compile(
    r"\b(?:30\+\s*days?\s*ago|\d+\s*(?:months?|years?)\s*ago|"
    r"(?:posted|published|updated)\s*(?:on|:)?\s*(?:201\d|202[0-4])[-/\s])\b",
    re.IGNORECASE,
)


def filter_job(job: JobPosting, cfg: AppConfig) -> Optional[JobPosting]:
    """Filter, sanitize, and enrich a JobPosting according to strict user tracks and eligibility."""
    if job.raw_description:
        clean_desc, _ = sanitize_posting_text(job.raw_description)
        job.raw_description = clean_desc

    today_iso = date.today().isoformat()
    if url_has_stale_year(job.apply_url) and not (job.deadline_date and job.deadline_date >= today_iso):
        return None

    if job.raw_description and _STALE_POST_RE.search(job.raw_description[:2500]):
        if not (job.deadline_date and job.deadline_date >= today_iso):
            return None

    if not job.posted_date and job.raw_description:
        job.posted_date = extract_posted_date(job.raw_description[:1500])

    if job.source in _SEO_AGGREGATOR_SOURCES and not job.posted_date and not job.deadline_date:
        return None

    profile_cfg = cfg.profile
    exp_cfg = profile_cfg.get("experience", {})
    max_years = float(exp_cfg.get("max_years", 3.0))

    if job.experience_min is None and job.experience_max is None:
        parsed_min, parsed_max = parse_experience_range(f"{job.title} {job.raw_description}")
        job.experience_min = parsed_min
        job.experience_max = parsed_max

    if not is_experience_eligible(job, max_years=max_years):
        return None

    if job.deadline_date and job.deadline_date < date.today().isoformat():
        return None

    max_age_days = exp_cfg.get("max_post_age_days")
    if (
        max_age_days is not None
        and job.posted_date
        and job.category not in _GOVT_CATEGORIES
    ):
        cutoff = (date.today() - timedelta(days=int(max_age_days))).isoformat()
        if job.posted_date < cutoff:
            return None

    govt_cfg = profile_cfg.get("govt_preferences", {})
    if job.is_contractual and not govt_cfg.get("include_contractual", True):
        return None

    gate_cfg = profile_cfg.get("gate", {})
    if gate_cfg.get("require_non_gate_only", False) and job.gate_required.startswith("gate_"):
        return None

    track = classify_role_track(job, cfg.keywords)
    if track is None:
        return None

    allowed_tracks = set(profile_cfg.get("target_tracks", ["qa_sdet", "ai_ml", "chem_software"]))
    if str(track) not in allowed_tracks:
        return None

    job.role_track = track
    return job
