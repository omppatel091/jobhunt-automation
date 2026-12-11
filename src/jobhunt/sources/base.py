"""Shared connector interface and polite HTTP / HTML utilities."""

from __future__ import annotations

import logging
import re
from abc import ABC, abstractmethod
from datetime import date, timedelta
from typing import Optional
from urllib.parse import urlparse

import httpx
from bs4 import BeautifulSoup

from jobhunt.config import AppConfig
from jobhunt.models import JobCategory, JobPosting
from jobhunt.pdf_parser import parse_date_to_iso
from jobhunt.security import strip_hidden_html

logger = logging.getLogger("jobhunt.sources")

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-IN,en-US;q=0.9,en;q=0.8",
}

_INDIA_LOCATION_HINTS = (
    "india",
    "bengaluru",
    "bangalore",
    "hyderabad",
    "pune",
    "ahmedabad",
    "gandhinagar",
    "vadodara",
    "baroda",
    "surat",
    "bharuch",
    "ankleshwar",
    "halol",
    "dahej",
    "vapi",
    "hazira",
    "jamnagar",
    "mumbai",
    "navi mumbai",
    "thane",
    "delhi",
    "gurgaon",
    "gurugram",
    "noida",
    "chennai",
    "kolkata",
    "remote",
    "anywhere",
    "work from home",
)


def build_http_client(timeout: float = 10.0) -> httpx.Client:
    """Create a configured httpx.Client with sane timeouts and headers."""
    return httpx.Client(
        timeout=httpx.Timeout(timeout, connect=5.0),
        headers=DEFAULT_HEADERS,
        follow_redirects=True,
    )


def html_to_text(raw_html: str) -> str:
    """Convert HTML snippets to sanitized, normalized readable plain text."""
    if not raw_html:
        return ""
    text, _ = strip_hidden_html(raw_html)
    return " ".join(text.split())


def is_india_or_remote(location: str) -> bool:
    """Check whether a location string targets India or Remote."""
    loc_l = (location or "").lower().strip()
    if not loc_l:
        return True
    return any(hint in loc_l for hint in _INDIA_LOCATION_HINTS)


_REL_DAYS_RE = re.compile(r"(\d+)\s*\+?\s*days?\s*(?:ago)?", re.IGNORECASE)
_REL_WEEKS_RE = re.compile(r"(\d+)\s*\+?\s*weeks?\s*(?:ago)?", re.IGNORECASE)
_REL_MONTHS_RE = re.compile(r"(\d+)\s*\+?\s*months?\s*(?:ago)?", re.IGNORECASE)
_REL_YEARS_RE = re.compile(r"(\d+)\s*\+?\s*years?\s*ago", re.IGNORECASE)
_LABELED_DATE_RE = re.compile(
    r"(?:posted(?:\s+on)?|published(?:\s+on)?|updated(?:\s+on)?|date\s+posted|released)\s*:?\s*"
    r"([A-Za-z0-9,\-/\s]{6,25})",
    re.IGNORECASE,
)
_URL_ARCHIVE_YEAR_RE = re.compile(r"/(20\d{2})/(?:\d{1,2}/)?")


def extract_posted_date(text: str, ref: Optional[date] = None) -> Optional[str]:
    """Extract an ISO YYYY-MM-DD posted date from relative or labeled date strings."""
    if not text:
        return None
    today = ref or date.today()
    sample = " ".join(text.split())[:2500]
    lower = sample.lower()

    if any(tok in lower for tok in ("just now", "posted today", "today", "few hours ago", "hour ago", "hours ago")):
        return today.isoformat()
    if "yesterday" in lower:
        return (today - timedelta(days=1)).isoformat()

    try:
        if m := _REL_YEARS_RE.search(lower):
            years = int(m.group(1))
            if 1 <= years <= 20:
                return (today - timedelta(days=365 * years)).isoformat()
        if m := _REL_MONTHS_RE.search(lower):
            months = int(m.group(1))
            if 1 <= months <= 120:
                return (today - timedelta(days=30 * months)).isoformat()
        if m := _REL_WEEKS_RE.search(lower):
            weeks = int(m.group(1))
            if 1 <= weeks <= 520:
                return (today - timedelta(weeks=weeks)).isoformat()
        if "30+ day" in lower or "30+ days" in lower:
            return (today - timedelta(days=31)).isoformat()
        if m := _REL_DAYS_RE.search(lower):
            days = int(m.group(1))
            if 0 <= days <= 3650:
                return (today - timedelta(days=days)).isoformat()
    except (OverflowError, ValueError):
        pass

    if m := _LABELED_DATE_RE.search(sample):
        if parsed := parse_date_to_iso(m.group(1)):
            return parsed
    return parse_date_to_iso(sample[:300])


def url_has_stale_year(url: str, ref: Optional[date] = None) -> bool:
    """Return True if a blog/article URL path clearly belongs to an older year (e.g. /2013/09/)."""
    today = ref or date.today()
    path = urlparse(url or "").path
    for match in _URL_ARCHIVE_YEAR_RE.finditer(path):
        year = int(match.group(1))
        if year < today.year:
            return True
    return False


class BaseSource(ABC):
    """Abstract base class for all job ingestion connectors."""

    name: str = "base"
    category: JobCategory = JobCategory.AGGREGATOR

    def __init__(self, client: Optional[httpx.Client] = None) -> None:
        self._external_client = client

    def _get_client(self) -> httpx.Client:
        return self._external_client or build_http_client()

    @abstractmethod
    def fetch(self, cfg: AppConfig) -> list[JobPosting]:
        """Fetch raw JobPosting items (unfiltered or lightly pre-filtered)."""
