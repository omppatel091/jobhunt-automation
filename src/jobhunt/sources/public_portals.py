"""Fast no-login HTTP connectors for public Indian portals (Shine, Internshala, FreshersWorld, FreshersNow)."""

from __future__ import annotations

import logging
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from urllib.parse import quote_plus, urljoin

import httpx
from bs4 import BeautifulSoup

from jobhunt.config import AppConfig
from jobhunt.models import JobCategory, JobPosting
from jobhunt.pdf_parser import parse_date_to_iso
from jobhunt.sources.base import BaseSource, html_to_text

logger = logging.getLogger("jobhunt.sources.public_portals")

_REL_DAYS_RE = re.compile(r"(\d+)\s+day", re.IGNORECASE)
_REL_WEEKS_RE = re.compile(r"(\d+)\s+week", re.IGNORECASE)
_REL_MONTHS_RE = re.compile(r"(\d+)\s+month", re.IGNORECASE)
_META_DATE_RE = re.compile(
    r'"(?:datePosted|datePublished|dateModified)"\s*:\s*"(20\d{2}-\d{2}-\d{2})',
    re.IGNORECASE,
)


def _parse_relative_posted_date(text: str, ref: date | None = None) -> str | None:
    today = ref or date.today()
    lower = (text or "").lower()
    if any(tok in lower for tok in ("just now", "today", "few hours", "hour ago", "hours ago")):
        return today.isoformat()
    if "yesterday" in lower:
        return (today - timedelta(days=1)).isoformat()
    try:
        if m := _REL_DAYS_RE.search(lower):
            days = int(m.group(1))
            if 0 <= days <= 3650:
                return (today - timedelta(days=days)).isoformat()
        if m := _REL_WEEKS_RE.search(lower):
            weeks = int(m.group(1))
            if 0 <= weeks <= 520:
                return (today - timedelta(weeks=weeks)).isoformat()
        if m := _REL_MONTHS_RE.search(lower):
            months = int(m.group(1))
            if 0 <= months <= 120:
                return (today - timedelta(days=30 * months)).isoformat()
    except (OverflowError, ValueError):
        return None
    return parse_date_to_iso(text)


def _extract_html_posted_date(raw_html: str, soup: BeautifulSoup) -> str | None:
    """Extract ISO posted_date from JSON-LD, meta tags, <time>, or relative text."""
    if m := _META_DATE_RE.search(raw_html):
        return m.group(1)
    for sel, attr in (
        ("meta[property='article:published_time']", "content"),
        ("meta[property='article:modified_time']", "content"),
        ("time[datetime]", "datetime"),
    ):
        el = soup.select_one(sel)
        if el and el.get(attr):
            val = str(el.get(attr))[:10]
            if re.match(r"20\d{2}-\d{2}-\d{2}", val):
                return val
    return _parse_relative_posted_date(soup.get_text(" ", strip=True)[:2000])


class PublicPortalsSource(BaseSource):
    """Fetches public, no-login Indian job portals over HTTP."""

    name = "public_portals"
    category = JobCategory.PRIVATE_PORTAL

    def fetch(self, cfg: AppConfig) -> list[JobPosting]:
        pub_cfg = cfg.sources.get("portals", {}).get("public_portals", {})
        if not pub_cfg.get("enabled", True):
            return []

        queries = cfg.sources.get("search_queries", [])
        jobs: list[JobPosting] = []
        client = self._get_client()
        should_close = self._external_client is None
        try:
            if pub_cfg.get("shine", {}).get("enabled", True):
                jobs.extend(self._fetch_shine(client, queries))
            if pub_cfg.get("internshala", {}).get("enabled", True):
                jobs.extend(self._fetch_internshala(client, queries))
            if pub_cfg.get("freshersworld", {}).get("enabled", True):
                jobs.extend(self._fetch_freshersworld(client, queries))
            if pub_cfg.get("freshersnow", {}).get("enabled", True):
                jobs.extend(self._fetch_freshersnow(client))
        finally:
            if should_close:
                client.close()
        return jobs

    def _fetch_shine(self, client: httpx.Client, queries: list[str]) -> list[JobPosting]:
        results: list[JobPosting] = []
        seen_urls: set[str] = set()
        search_urls: list[tuple[str, str]] = [
            (f"https://www.shine.com/job-search/{quote_plus(q).replace('+', '-')}-jobs", "India")
            for q in queries[:4]
        ] + [
            ("https://www.shine.com/job-search/qa-automation-jobs-in-ahmedabad", "Ahmedabad, Gujarat"),
            ("https://www.shine.com/job-search/ai-ml-jobs-in-ahmedabad", "Ahmedabad, Gujarat"),
            ("https://www.shine.com/job-search/qa-jobs-in-vadodara", "Vadodara, Gujarat"),
            ("https://www.shine.com/job-search/chemical-jobs-in-gujarat", "Gujarat"),
        ]
        candidates: list[tuple[str, str, str]] = []
        for url, default_loc in search_urls:
            try:
                resp = client.get(url)
                resp.raise_for_status()
            except Exception as exc:
                logger.debug("Shine fetch failed for '%s': %s", url, exc)
                continue

            soup = BeautifulSoup(resp.text, "lxml")
            for a in soup.select("a[href*='/jobs/']")[:10]:
                title = " ".join(a.get_text(" ", strip=True).split())
                href = urljoin("https://www.shine.com", a["href"])
                if len(title) < 4 or href in seen_urls:
                    continue
                seen_urls.add(href)
                candidates.append((title, href, default_loc))

        def _load_shine_detail(item: tuple[str, str, str]) -> JobPosting:
            title, href, default_loc = item
            desc = title
            posted_date = None
            try:
                d_resp = client.get(href)
                if d_resp.status_code == 200:
                    d_soup = BeautifulSoup(d_resp.text, "lxml")
                    jd_el = d_soup.select_one("div.jobDetailDesc, main, article") or d_soup
                    desc = html_to_text(str(jd_el))[:4000]
                    posted_date = _extract_html_posted_date(d_resp.text, d_soup)
            except Exception:
                pass
            return JobPosting(
                title=title,
                company_or_org="Shine Listing",
                category=JobCategory.PRIVATE_PORTAL,
                source="shine",
                location=default_loc,
                posted_date=posted_date,
                apply_url=href,
                raw_description=desc,
            )

        with ThreadPoolExecutor(max_workers=6) as pool:
            results.extend(pool.map(_load_shine_detail, candidates))
        return results

    def _fetch_internshala(self, client: httpx.Client, queries: list[str]) -> list[JobPosting]:
        results: list[JobPosting] = []
        seen_urls: set[str] = set()
        for query in queries[:4]:
            slug = quote_plus(query).replace("+", "-")
            url = f"https://internshala.com/jobs/{slug}-jobs/"
            try:
                resp = client.get(url)
                resp.raise_for_status()
            except Exception as exc:
                logger.debug("Internshala fetch failed for '%s': %s", query, exc)
                continue

            soup = BeautifulSoup(resp.text, "lxml")
            for card in soup.select("div.individual_internship")[:15]:
                title_a = card.select_one("a.job-title-href, h3.job-internship-name a")
                if not title_a or not title_a.get("href"):
                    continue
                href = urljoin("https://internshala.com", title_a["href"])
                if href in seen_urls:
                    continue
                seen_urls.add(href)
                comp_el = card.select_one("p.company-name")
                loc_el = card.select_one("div.locations a, p.locations")
                status_el = card.select_one("div.status-success, div.status-info, span.status")
                card_text = " ".join(card.get_text(" ", strip=True).split())
                results.append(
                    JobPosting(
                        title=title_a.get_text(" ", strip=True),
                        company_or_org=comp_el.get_text(" ", strip=True) if comp_el else "Unknown",
                        category=JobCategory.PRIVATE_PORTAL,
                        source="internshala",
                        location=loc_el.get_text(" ", strip=True) if loc_el else "India",
                        posted_date=_parse_relative_posted_date(status_el.get_text(" ", strip=True) if status_el else card_text),
                        apply_url=href,
                        raw_description=card_text[:4000],
                    )
                )
        return results

    def _fetch_freshersworld(self, client: httpx.Client, queries: list[str]) -> list[JobPosting]:
        results: list[JobPosting] = []
        seen_urls: set[str] = set()
        fw_urls = [
            f"https://www.freshersworld.com/jobs/jobsearch/{quote_plus(q).replace('+', '-')}-jobs"
            for q in queries[:4]
        ] + [
            "https://www.freshersworld.com/jobs/jobsearch/qa-jobs-in-ahmedabad",
            "https://www.freshersworld.com/jobs/jobsearch/ai-ml-jobs-in-ahmedabad",
            "https://www.freshersworld.com/jobs/jobsearch/chemical-engineer-jobs-in-gujarat",
        ]
        for url in fw_urls:
            try:
                resp = client.get(url)
                resp.raise_for_status()
            except Exception as exc:
                logger.debug("FreshersWorld fetch failed for '%s': %s", url, exc)
                continue

            soup = BeautifulSoup(resp.text, "lxml")
            for card in soup.select("div.job-container")[:15]:
                link = card.select_one("a[href]")
                if not link or not link.get("href"):
                    continue
                href = urljoin("https://www.freshersworld.com", link["href"])
                if href in seen_urls:
                    continue
                seen_urls.add(href)
                card_text = " ".join(card.get_text(" ", strip=True).split())
                title_el = card.select_one("span.wrap-title, h3, a[href]")
                comp_el = card.select_one("h3.latest-jobs-title, span.company-name, a.company-name")
                loc_el = card.select_one("span.job-location, span.location")
                title = title_el.get_text(" ", strip=True) if title_el else link.get_text(" ", strip=True)
                if not title:
                    continue
                results.append(
                    JobPosting(
                        title=title[:160],
                        company_or_org=comp_el.get_text(" ", strip=True) if comp_el else "FreshersWorld Listing",
                        category=JobCategory.PRIVATE_PORTAL,
                        source="freshersworld",
                        location=loc_el.get_text(" ", strip=True) if loc_el else "India",
                        posted_date=_parse_relative_posted_date(card_text),
                        apply_url=href,
                        raw_description=card_text[:4000],
                    )
                )
        return results

    def _fetch_freshersnow(self, client: httpx.Client) -> list[JobPosting]:
        results: list[JobPosting] = []
        seen_urls: set[str] = set()
        for page_url in (
            "https://www.freshersnow.com/it-jobs/",
            "https://www.freshersnow.com/off-campus-drives/",
            "https://www.freshersnow.com/gujarat-govt-jobs/",
        ):
            try:
                resp = client.get(page_url)
                resp.raise_for_status()
            except Exception as exc:
                logger.debug("FreshersNow fetch failed (%s): %s", page_url, exc)
                continue

            soup = BeautifulSoup(resp.text, "lxml")
            for row in soup.select("table tr"):
                row_text = " ".join(row.get_text(" ", strip=True).split())
                if len(row_text) < 15:
                    continue
                a = row.select_one("a[href*='freshersnow.com/']")
                if not a or not a.get("href"):
                    continue
                href = a["href"].strip()
                if href in seen_urls or any(x in href for x in ("t.me/", "whatsapp.com")):
                    continue
                seen_urls.add(href)

                desc = row_text
                posted_date = _parse_relative_posted_date(row_text)
                if len(results) < 35:
                    try:
                        d_resp = client.get(href)
                        if d_resp.status_code == 200:
                            d_soup = BeautifulSoup(d_resp.text, "lxml")
                            art = d_soup.select_one("article, div.td-post-content") or d_soup
                            desc = html_to_text(str(art))[:4000]
                            posted_date = _extract_html_posted_date(d_resp.text, d_soup) or posted_date
                    except Exception:
                        pass

                results.append(
                    JobPosting(
                        title=row_text[:140],
                        company_or_org="FreshersNow Alert",
                        category=JobCategory.PRIVATE_PORTAL,
                        source="freshersnow",
                        location="India",
                        posted_date=posted_date,
                        apply_url=href,
                        raw_description=desc,
                    )
                )
        return results
