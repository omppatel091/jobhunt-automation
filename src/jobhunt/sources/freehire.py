"""Freehire keyless ATS aggregator & anti-ghost job connector (freehire.me)."""

from __future__ import annotations

import logging
import re
from typing import Any
from urllib.parse import urlparse

import httpx

from jobhunt.config import AppConfig
from jobhunt.models import JobCategory, JobPosting
from jobhunt.security import sanitize_posting_text
from jobhunt.sources.base import BaseSource, is_india_or_remote

logger = logging.getLogger("jobhunt.sources.freehire")

FREEHIRE_AGENT_SEARCH_URL = "https://freehire.me/api/v1/agent/jobs/search"
FREEHIRE_WEB_BASE = "https://freehire.me"

_DIRECT_CAREER_URL_RE = re.compile(r"https?://[^\s<>()\"'\]]+", re.IGNORECASE)
_ATS_SOURCE_NAMES = frozenset({
    "greenhouse",
    "lever",
    "ashby",
    "workday",
    "smartrecruiters",
    "workable",
    "ukg",
    "freshteam",
    "icims",
    "oracle",
    "successfactors",
    "bamboohr",
    "darwinbox",
    "keka",
    "zohorecruit",
})

_NON_DIRECT_HOSTS = (
    "freehire.me",
    "t.me",
    "telegram.me",
)

_NON_INDIA_LOCATION_HINTS = (
    "philippines",
    "united states",
    "usa",
    "united kingdom",
    "london",
    "germany",
    "berlin",
    "canada",
    "toronto",
    "singapore",
    "australia",
    "dubai",
    "uae",
)


def _resolve_apply_url(item: dict[str, Any]) -> str:
    """Resolve direct ATS/company URL without following freehire /api/v1/go/ redirects."""
    direct = (item.get("url") or "").strip()
    if direct and direct.startswith(("http://", "https://")):
        return direct

    desc = item.get("description") or ""
    for match in _DIRECT_CAREER_URL_RE.findall(desc):
        cleaned = match.rstrip(".,;:)")
        host = urlparse(cleaned).netloc.lower()
        if host and not any(host == nh or host.endswith(f".{nh}") for nh in _NON_DIRECT_HOSTS):
            return cleaned

    slug = (item.get("public_slug") or "").strip()
    if slug:
        return f"{FREEHIRE_WEB_BASE}/jobs/{slug}"
    return ""


def _is_ghost_or_stale(item: dict[str, Any], max_age_days: int) -> bool:
    """Check Freehire reality signals to drop stale reposts and fake freshness."""
    if item.get("closed_at"):
        return True
    reality = item.get("reality") or {}
    if not isinstance(reality, dict):
        return False
    if reality.get("fake_freshness"):
        return True
    if str(reality.get("class") or "").lower() == "stale":
        return True
    age_days = reality.get("age_days")
    if isinstance(age_days, (int, float)) and age_days > max_age_days:
        return True
    return False


def _is_valid_india_location(item: dict[str, Any], location: str) -> bool:
    countries = [str(c).lower() for c in (item.get("countries") or [])]
    if countries and "in" not in countries:
        return False
    loc_l = (location or "").lower()
    if any(bad in loc_l for bad in _NON_INDIA_LOCATION_HINTS):
        return False
    return is_india_or_remote(location)


class FreehireSource(BaseSource):
    """Fetches deduplicated direct-ATS and off-campus jobs via Freehire's public API."""

    name = "freehire"
    category = JobCategory.ATS_DIRECT

    def fetch(self, cfg: AppConfig) -> list[JobPosting]:
        fh_cfg = cfg.sources.get("portals", {}).get("freehire", {})
        if not fh_cfg.get("enabled", True):
            return []

        base_url = str(fh_cfg.get("base_url") or FREEHIRE_WEB_BASE).rstrip("/")
        search_url = f"{base_url}/api/v1/agent/jobs/search"
        countries = [str(c).lower() for c in fh_cfg.get("countries", ["in"])]
        posted_within_days = int(fh_cfg.get("posted_within_days", 2))
        max_reality_age_days = int(fh_cfg.get("max_reality_age_days", 7))
        limit = min(int(fh_cfg.get("limit_per_query", 25)), 50)
        queries: list[str] = fh_cfg.get("queries") or [
            "QA Automation OR SDET",
            "AI ML OR Machine Learning",
            "Chemical OR Process Simulation OR SCADA",
            "Ahmedabad OR Vadodara OR Gandhinagar OR Bharuch",
        ]

        seen_slugs: set[str] = set()
        jobs: list[JobPosting] = []
        headers = {
            "User-Agent": "JobHunt-Antigravity/1.0 (freehire-connector)",
            "Accept": "application/json",
        }

        client = self._get_client()
        should_close = self._external_client is None
        try:
            for query in queries:
                params: list[tuple[str, Any]] = [
                    ("q", query),
                    ("posted_within_days", posted_within_days),
                    ("description_format", "markdown"),
                    ("limit", limit),
                ]
                for code in countries:
                    params.append(("countries", code))

                try:
                    resp = client.get(search_url, params=params, headers=headers, timeout=20.0)
                    resp.raise_for_status()
                    payload = resp.json()
                except Exception as exc:
                    logger.warning("Freehire fetch failed for '%s': %s", query, exc)
                    continue

                for item in payload.get("data", []) or []:
                    slug = (item.get("public_slug") or "").strip()
                    if slug and slug in seen_slugs:
                        continue
                    if _is_ghost_or_stale(item, max_age_days=max_reality_age_days):
                        continue

                    location = (item.get("location") or "").strip() or ", ".join(item.get("cities") or []) or "India"
                    if not _is_valid_india_location(item, location):
                        continue

                    apply_url = _resolve_apply_url(item)
                    title = (item.get("title") or "").strip()
                    if not title or not apply_url:
                        continue

                    if slug:
                        seen_slugs.add(slug)

                    raw_desc, _ = sanitize_posting_text(item.get("description") or "")
                    orig_src = (item.get("source") or "board").strip().lower()
                    category = JobCategory.ATS_DIRECT if orig_src in _ATS_SOURCE_NAMES else JobCategory.AGGREGATOR

                    enr = item.get("enrichment") or {}
                    salary = ""
                    if isinstance(enr, dict) and enr.get("salary_min") and enr.get("salary_max"):
                        curr = enr.get("salary_currency") or ""
                        salary = f"{enr['salary_min']}-{enr['salary_max']} {curr}".strip()

                    posted_raw = str(item.get("posted_at") or "").strip()
                    posted_date = posted_raw[:10] if len(posted_raw) >= 10 and posted_raw[:4].isdigit() else None

                    jobs.append(
                        JobPosting(
                            title=title,
                            company_or_org=(item.get("company") or "Unknown").strip(),
                            category=category,
                            source=f"freehire:{orig_src}",
                            location=location,
                            salary_or_pay=salary,
                            posted_date=posted_date,
                            apply_url=apply_url,
                            skills=[str(s) for s in (item.get("skills") or []) if s],
                            raw_description=raw_desc[:6000],
                        )
                    )
            return jobs
        finally:
            if should_close:
                client.close()
