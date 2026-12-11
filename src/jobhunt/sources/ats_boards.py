"""Direct company ATS board connectors (Greenhouse, Lever, Ashby, SmartRecruiters, Workday)."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

import httpx

from jobhunt.config import AppConfig
from jobhunt.models import JobCategory, JobPosting
from jobhunt.sources.base import BaseSource, extract_posted_date, html_to_text, is_india_or_remote

logger = logging.getLogger("jobhunt.sources.ats")


class ATSBoardsSource(BaseSource):
    """Fetches open roles directly from Greenhouse, Lever, Ashby, SmartRecruiters, and Workday."""

    name = "ats_boards"
    category = JobCategory.ATS_DIRECT

    def fetch(self, cfg: AppConfig) -> list[JobPosting]:
        ats_cfg = cfg.sources.get("portals", {}).get("ats_boards", {})
        if not ats_cfg.get("enabled", True):
            return []

        queries = cfg.sources.get("search_queries", [])
        results: list[JobPosting] = []
        client = self._get_client()
        should_close = self._external_client is None
        try:
            for slug in ats_cfg.get("greenhouse", []):
                results.extend(self._fetch_greenhouse(client, slug))
            for slug in ats_cfg.get("lever", []):
                results.extend(self._fetch_lever(client, slug))
            for slug in ats_cfg.get("ashby", []):
                results.extend(self._fetch_ashby(client, slug))
            for slug in ats_cfg.get("smartrecruiters", []):
                results.extend(self._fetch_smartrecruiters(client, slug))
            for entry in ats_cfg.get("workday", []):
                results.extend(self._fetch_workday(client, entry, queries))
        finally:
            if should_close:
                client.close()
        return results

    def _fetch_greenhouse(self, client: httpx.Client, slug: str) -> list[JobPosting]:
        url = f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true"
        try:
            resp = client.get(url)
            resp.raise_for_status()
            payload = resp.json()
        except Exception as exc:
            logger.debug("Greenhouse fetch failed for %s: %s", slug, exc)
            return []

        jobs: list[JobPosting] = []
        for item in payload.get("jobs", []):
            location = (item.get("location") or {}).get("name") or "India"
            if not is_india_or_remote(location):
                continue
            jobs.append(
                JobPosting(
                    title=item.get("title", "").strip(),
                    company_or_org=slug.replace("-", " ").title(),
                    category=JobCategory.ATS_DIRECT,
                    source=f"greenhouse:{slug}",
                    location=location,
                    posted_date=(item.get("updated_at") or "")[:10] or None,
                    apply_url=item.get("absolute_url", ""),
                    raw_description=html_to_text(item.get("content", "")),
                )
            )
        return jobs

    def _fetch_lever(self, client: httpx.Client, slug: str) -> list[JobPosting]:
        url = f"https://api.lever.co/v0/postings/{slug}?mode=json"
        try:
            resp = client.get(url)
            resp.raise_for_status()
            items: list[dict[str, Any]] = resp.json()
        except Exception as exc:
            logger.debug("Lever fetch failed for %s: %s", slug, exc)
            return []

        jobs: list[JobPosting] = []
        for item in items:
            cats = item.get("categories") or {}
            location = cats.get("location") or "India"
            if not is_india_or_remote(location):
                continue
            desc = html_to_text(item.get("description") or item.get("descriptionPlain") or "")
            created_ms = item.get("createdAt")
            posted_date = None
            if isinstance(created_ms, (int, float)) and created_ms > 0:
                posted_date = datetime.fromtimestamp(created_ms / 1000, tz=timezone.utc).date().isoformat()
            jobs.append(
                JobPosting(
                    title=(item.get("text") or "").strip(),
                    company_or_org=slug.replace("-", " ").title(),
                    category=JobCategory.ATS_DIRECT,
                    source=f"lever:{slug}",
                    location=location,
                    posted_date=posted_date,
                    apply_url=item.get("hostedUrl") or item.get("applyUrl") or "",
                    raw_description=desc,
                )
            )
        return jobs

    def _fetch_ashby(self, client: httpx.Client, slug: str) -> list[JobPosting]:
        url = f"https://api.ashbyhq.com/posting-api/job-board/{slug}"
        try:
            resp = client.get(url)
            resp.raise_for_status()
            payload = resp.json()
        except Exception as exc:
            logger.debug("Ashby fetch failed for %s: %s", slug, exc)
            return []

        jobs: list[JobPosting] = []
        for item in payload.get("jobs", []):
            location = item.get("location") or ("Remote" if item.get("isRemote") else "")
            if not is_india_or_remote(location):
                continue
            jobs.append(
                JobPosting(
                    title=(item.get("title") or "").strip(),
                    company_or_org=slug.replace("-", " ").title(),
                    category=JobCategory.ATS_DIRECT,
                    source=f"ashby:{slug}",
                    location=location or "Remote",
                    posted_date=(item.get("publishedAt") or "")[:10] or None,
                    apply_url=item.get("jobUrl") or item.get("applyUrl") or "",
                    raw_description=html_to_text(item.get("descriptionHtml") or item.get("descriptionPlain") or ""),
                )
            )
        return jobs

    def _fetch_smartrecruiters(self, client: httpx.Client, slug: str) -> list[JobPosting]:
        list_url = f"https://api.smartrecruiters.com/v1/companies/{slug}/postings"
        try:
            resp = client.get(list_url, params={"limit": 50})
            resp.raise_for_status()
            items = resp.json().get("content", [])
        except Exception as exc:
            logger.debug("SmartRecruiters fetch failed for %s: %s", slug, exc)
            return []

        jobs: list[JobPosting] = []
        for item in items:
            loc_obj = item.get("location") or {}
            loc_str = ", ".join(filter(None, [loc_obj.get("city"), loc_obj.get("region"), loc_obj.get("country")]))
            is_in = (loc_obj.get("country") or "").lower() in ("in", "india")
            if not (is_in or is_india_or_remote(loc_str)):
                continue

            posting_id = item.get("id", "")
            desc = ""
            apply_url = item.get("ref") or f"https://jobs.smartrecruiters.com/{slug}/{posting_id}"
            if posting_id:
                try:
                    detail = client.get(f"{list_url}/{posting_id}")
                    if detail.status_code == 200:
                        d_json = detail.json()
                        apply_url = d_json.get("applyUrl") or d_json.get("postingUrl") or apply_url
                        sections = (d_json.get("jobAd") or {}).get("sections") or {}
                        desc = html_to_text(
                            " ".join(
                                (sec or {}).get("text", "")
                                for sec in sections.values()
                                if isinstance(sec, dict)
                            )
                        )
                except Exception:
                    pass

            jobs.append(
                JobPosting(
                    title=(item.get("name") or "").strip(),
                    company_or_org=(item.get("company") or {}).get("name") or slug.replace("-", " ").title(),
                    category=JobCategory.ATS_DIRECT,
                    source=f"smartrecruiters:{slug}",
                    location=loc_str or "India",
                    posted_date=(item.get("releasedDate") or "")[:10] or None,
                    apply_url=apply_url,
                    raw_description=desc,
                )
            )
        return jobs

    def _fetch_workday(
        self, client: httpx.Client, entry: dict[str, str], queries: list[str]
    ) -> list[JobPosting]:
        """Fetch jobs from a company's Workday CXS JSON endpoint."""
        cxs_url = (entry.get("url") or "").strip()
        company_name = (entry.get("name") or "Workday Company").strip()
        if not cxs_url:
            return []

        parsed = urlparse(cxs_url)
        # Derive site root from .../wday/cxs/{tenant}/{site}/jobs -> https://host/{site}
        parts = [p for p in parsed.path.split("/") if p]
        site_slug = parts[3] if len(parts) >= 5 and parts[0] == "wday" else ""
        web_base = f"{parsed.scheme}://{parsed.netloc}/{site_slug}" if site_slug else f"{parsed.scheme}://{parsed.netloc}"
        cxs_base = cxs_url.rsplit("/jobs", 1)[0]

        seen_paths: set[str] = set()
        jobs: list[JobPosting] = []
        try:
            resp = client.post(
                cxs_url,
                json={"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": ""},
                headers={"Content-Type": "application/json"},
            )
            resp.raise_for_status()
            postings = resp.json().get("jobPostings", [])
        except Exception as exc:
            logger.debug("Workday fetch failed for %s: %s", company_name, exc)
            return []

        for item in postings:
            ext_path = item.get("externalPath") or ""
            if not ext_path or ext_path in seen_paths:
                continue
            location = item.get("locationsText") or "India"
            if not is_india_or_remote(location):
                continue
            seen_paths.add(ext_path)

            desc = ""
            posted_date = extract_posted_date(str(item.get("postedOn") or ""))
            try:
                detail = client.get(f"{cxs_base}{ext_path}")
                if detail.status_code == 200:
                    info = detail.json().get("jobPostingInfo") or {}
                    desc = html_to_text(info.get("jobDescription") or "")
                    if not posted_date and info.get("startDate"):
                        posted_date = str(info.get("startDate"))[:10]
            except Exception:
                pass

            jobs.append(
                JobPosting(
                    title=(item.get("title") or "").strip(),
                    company_or_org=company_name,
                    category=JobCategory.ATS_DIRECT,
                    source=f"workday:{company_name.lower().replace(' ', '_')}",
                    location=location,
                    posted_date=posted_date,
                    apply_url=f"{web_base}{ext_path}",
                    raw_description=desc,
                )
            )
        return jobs
