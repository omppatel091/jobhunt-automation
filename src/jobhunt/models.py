"""Core data models and normalization helpers for job postings."""

from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone
from enum import StrEnum
from typing import Optional
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from pydantic import BaseModel, Field, model_validator

_TRACKING_PARAMS = frozenset({
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_term",
    "utm_content",
    "trk",
    "refid",
    "trackingid",
    "src",
    "xp",
})

_CORP_SUFFIX_RE = re.compile(
    r"\b(pvt\.?\s*ltd\.?|private\s+limited|limited|ltd\.?|inc\.?|llc|llp|india)\b",
    re.IGNORECASE,
)
_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")


class JobCategory(StrEnum):
    PRIVATE_PORTAL = "private_portal"
    ATS_DIRECT = "ats_direct"
    AGGREGATOR = "aggregator"
    CENTRAL_GOVT = "central_govt"
    GUJARAT_GOVT = "gujarat_govt"
    PSU = "psu"


class RoleTrack(StrEnum):
    QA_SDET = "qa_sdet"
    AI_ML = "ai_ml"
    CHEM_SOFTWARE = "chem_software"


class ApplicationStatus(StrEnum):
    NEW = "new"
    SHORTLISTED = "shortlisted"
    APPLIED = "applied"
    EXAM_INTERVIEW = "exam_interview"
    REJECTED = "rejected"
    CLOSED = "closed"


def canonicalize_url(url: str) -> str:
    """Strip common tracking query parameters and trailing slashes for stable deduplication."""
    raw = (url or "").strip()
    if not raw:
        return ""
    parsed = urlparse(raw)
    kept_params = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=False)
        if k.lower() not in _TRACKING_PARAMS
    ]
    clean_path = parsed.path.rstrip("/") or "/"
    return urlunparse((
        parsed.scheme.lower(),
        parsed.netloc.lower(),
        clean_path,
        "",
        urlencode(kept_params),
        "",
    ))


def normalize_text(value: str, strip_corp: bool = False) -> str:
    """Normalize text into lowercase alphanumeric tokens for fuzzy hashing."""
    text = (value or "").lower().strip()
    if strip_corp:
        text = _CORP_SUFFIX_RE.sub(" ", text)
    return _NON_ALNUM_RE.sub(" ", text).strip()


def utc_now_iso() -> str:
    """Return an ISO-8601 UTC timestamp string."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


class JobPosting(BaseModel):
    """Unified schema across private portals, ATS feeds, Govt circulars, and PSUs."""

    job_id: str = ""
    title: str
    company_or_org: str
    category: JobCategory
    role_track: Optional[RoleTrack] = None
    source: str
    alternate_sources: list[str] = Field(default_factory=list)
    location: str = "India"
    experience_min: Optional[float] = None
    experience_max: Optional[float] = None
    salary_or_pay: str = ""
    qualification: str = ""
    gate_required: str = "unknown"  # unknown | none | gate_ch | gate_cs | gate_da | gate_any
    is_contractual: bool = False
    vacancies: Optional[int] = None
    age_limit: Optional[int] = None
    posted_date: Optional[str] = None
    deadline_date: Optional[str] = None
    apply_url: str
    notification_pdf_url: str = ""
    skills: list[str] = Field(default_factory=list)
    raw_description: str = ""
    match_score: Optional[int] = None
    eligibility_verdict: str = ""
    status: ApplicationStatus = ApplicationStatus.NEW
    content_hash: str = ""
    first_seen_at: str = Field(default_factory=utc_now_iso)
    last_seen_at: str = Field(default_factory=utc_now_iso)

    @model_validator(mode="after")
    def _populate_identifiers(self) -> "JobPosting":
        self.apply_url = canonicalize_url(self.apply_url) or self.apply_url.strip()
        if not self.content_hash:
            city = normalize_text(self.location.split(",")[0])
            key = "|".join([
                normalize_text(self.company_or_org, strip_corp=True),
                normalize_text(self.title),
                city,
            ])
            self.content_hash = hashlib.sha256(key.encode("utf-8")).hexdigest()[:24]
        if not self.job_id:
            seed = f"{self.content_hash}|{self.apply_url}"
            self.job_id = hashlib.sha256(seed.encode("utf-8")).hexdigest()[:16]
        if self.source and self.source not in self.alternate_sources:
            self.alternate_sources = [self.source, *self.alternate_sources]
        return self
