"""Polite public LinkedIn guest job search and JD detail extractor."""

from __future__ import annotations

import logging
import re
import time
from typing import Optional

import httpx
from bs4 import BeautifulSoup

from jobhunt.config import AppConfig
from jobhunt.models import JobCategory, JobPosting
from jobhunt.sources.base import BaseSource, html_to_text

logger = logging.getLogger("jobhunt.sources.linkedin_guest")

_JOB_ID_RE = re.compile(r"(?:view/|currentJobId=|-)(\d{8,12})(?:\b|/|\?)")


class LinkedInGuestSource(BaseSource):
    """Fetches public LinkedIn guest job cards and descriptions without login."""

    name = "linkedin_guest"
    category = JobCategory.PRIVATE_PORTAL

    def __init__(self, client: Optional[httpx.Client] = None, delay_seconds: float = 0.25) -> None:
        super().__init__(client=client)
        self.delay_seconds = delay_seconds

    def fetch(self, cfg: AppConfig) -> list[JobPosting]:
        li_cfg = cfg.sources.get("portals", {}).get("linkedin_guest", {})
        if not li_cfg.get("enabled", True):
            return []

        queries = cfg.sources.get("search_queries", [])
        locations = li_cfg.get("locations") or [li_cfg.get("location", "India")]
        max_results = int(li_cfg.get("max_results_per_query", 8))
        time_range = str(li_cfg.get("time_range", "r604800"))

        client = self._get_client()
        should_close = self._external_client is None
        seen_urls: set[str] = set()
        jobs: list[JobPosting] = []
        rate_limit_hits = 0

        try:
            for location in locations:
                for query in queries:
                    if rate_limit_hits >= 3:
                        break
                    cards, was_limited = self._search_cards(client, query, location, time_range=time_range)
                    if was_limited:
                        rate_limit_hits += 1
                        continue
                    for card in cards[:max_results]:
                        if card.apply_url in seen_urls:
                            continue
                        seen_urls.add(card.apply_url)
                        if rate_limit_hits < 3:
                            jd, jd_limited = self._fetch_detail_jd(client, card.apply_url)
                            if jd_limited:
                                rate_limit_hits += 1
                            elif jd:
                                card.raw_description = jd
                        if not card.raw_description:
                            card.raw_description = f"{card.title} at {card.company_or_org} ({card.location})."
                        jobs.append(card)
                        if self.delay_seconds > 0:
                            time.sleep(self.delay_seconds)
        finally:
            if should_close:
                client.close()
        return jobs

    def _search_cards(
        self,
        client: httpx.Client,
        query: str,
        location: str,
        time_range: str = "r604800",
    ) -> tuple[list[JobPosting], bool]:
        url = "https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search"
        params = {
            "keywords": query,
            "location": location,
            "f_E": "1,2",  # Internship + Entry level / Associate
            "f_TPR": time_range,
            "start": "0",
        }
        try:
            resp = client.get(url, params=params)
            if resp.status_code in (429, 999):
                logger.warning("LinkedIn guest rate-limited (%s) for query '%s'", resp.status_code, query)
                return [], True
            resp.raise_for_status()
        except Exception as exc:
            logger.debug("LinkedIn guest search failed for '%s': %s", query, exc)
            return [], False

        soup = BeautifulSoup(resp.text, "lxml")
        results: list[JobPosting] = []
        for li in soup.select("li"):
            title_el = li.select_one("h3.base-search-card__title")
            comp_el = li.select_one("h4.base-search-card__subtitle")
            loc_el = li.select_one("span.job-search-card__location")
            link_el = li.select_one("a.base-card__full-link")
            time_el = li.select_one("time")
            if not (title_el and comp_el and link_el):
                continue
            href = (link_el.get("href") or "").strip()
            results.append(
                JobPosting(
                    title=title_el.get_text(strip=True),
                    company_or_org=comp_el.get_text(strip=True),
                    category=JobCategory.PRIVATE_PORTAL,
                    source="linkedin_guest",
                    location=loc_el.get_text(strip=True) if loc_el else location,
                    posted_date=(time_el.get("datetime") or "")[:10] if time_el else None,
                    apply_url=href,
                )
            )
        return results, False

    def _fetch_detail_jd(self, client: httpx.Client, job_url: str) -> tuple[str, bool]:
        m = _JOB_ID_RE.search(job_url)
        if not m:
            return "", False
        detail_url = f"https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{m.group(1)}"
        try:
            resp = client.get(detail_url)
            if resp.status_code in (429, 999):
                return "", True
            if resp.status_code != 200:
                return "", False
            soup = BeautifulSoup(resp.text, "lxml")
            desc_el = soup.select_one("div.show-more-less-html__markup, div.description__text")
            return (html_to_text(str(desc_el)) if desc_el else ""), False
        except Exception:
            return "", False
