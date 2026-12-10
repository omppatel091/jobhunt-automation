"""Shared connector interface and polite HTTP / HTML utilities."""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from typing import Optional

import httpx
from bs4 import BeautifulSoup

from jobhunt.config import AppConfig
from jobhunt.models import JobCategory, JobPosting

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
    """Convert HTML snippets to normalized readable plain text."""
    if not raw_html:
        return ""
    soup = BeautifulSoup(raw_html, "lxml")
    for tag in soup(["script", "style"]):
        tag.decompose()
    text = soup.get_text(separator=" ", strip=True)
    return " ".join(text.split())


def is_india_or_remote(location: str) -> bool:
    """Check whether a location string targets India or Remote."""
    loc_l = (location or "").lower().strip()
    if not loc_l:
        return True
    return any(hint in loc_l for hint in _INDIA_LOCATION_HINTS)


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
