"""Cross-portal job aggregators (Adzuna India, Remotive, Arbeitnow, Unstop, JSearch, SerpAPI)."""

from __future__ import annotations

import logging
import os
from datetime import datetime, timezone
from typing import Any

import httpx

from jobhunt.config import AppConfig
from jobhunt.models import JobCategory, JobPosting
from jobhunt.sources.base import BaseSource, html_to_text, is_india_or_remote

logger = logging.getLogger("jobhunt.sources.aggregators")


class AggregatorsSource(BaseSource):
    """Fetches listings across open tech boards and multi-portal search APIs."""

    name = "aggregators"
    category = JobCategory.AGGREGATOR

    def fetch(self, cfg: AppConfig) -> list[JobPosting]:
        agg_cfg = cfg.sources.get("portals", {}).get("aggregators", {})
        queries = cfg.sources.get("search_queries", [])
        jobs: list[JobPosting] = []

        client = self._get_client()
        should_close = self._external_client is None
        try:
            if agg_cfg.get("adzuna", {}).get("enabled", True):
                jobs.extend(self._fetch_adzuna(client, queries, agg_cfg.get("adzuna", {}).get("country", "in")))
            if agg_cfg.get("remotive", {}).get("enabled", True):
                jobs.extend(self._fetch_remotive(client))
            if agg_cfg.get("arbeitnow", {}).get("enabled", True):
                jobs.extend(self._fetch_arbeitnow(client))
            if agg_cfg.get("unstop", {}).get("enabled", True):
                jobs.extend(self._fetch_unstop(client, queries))
            if agg_cfg.get("himalayas", {}).get("enabled", True):
                jobs.extend(self._fetch_himalayas(client))
            if agg_cfg.get("jobicy", {}).get("enabled", True):
                jobs.extend(self._fetch_jobicy(client))
            if agg_cfg.get("jsearch_rapidapi", {}).get("enabled", False):
                jobs.extend(self._fetch_jsearch(client, queries))
            if agg_cfg.get("serpapi_google_jobs", {}).get("enabled", False):
                jobs.extend(self._fetch_serpapi(client, queries))
        finally:
            if should_close:
                client.close()
        return jobs

    def _fetch_adzuna(self, client: httpx.Client, queries: list[str], country: str) -> list[JobPosting]:
        app_id = os.getenv("ADZUNA_APP_ID", "").strip()
        app_key = os.getenv("ADZUNA_APP_KEY", "").strip()
        if not (app_id and app_key):
            return []

        results: list[JobPosting] = []
        for query in queries:
            url = f"https://api.adzuna.com/v1/api/jobs/{country}/search/1"
            try:
                resp = client.get(
                    url,
                    params={
                        "app_id": app_id,
                        "app_key": app_key,
                        "results_per_page": 20,
                        "what": query,
                    },
                )
                resp.raise_for_status()
                data = resp.json()
            except Exception as exc:
                logger.debug("Adzuna fetch failed for '%s': %s", query, exc)
                continue

            for item in data.get("results", []):
                sal_min = item.get("salary_min")
                sal_max = item.get("salary_max")
                salary = f"{sal_min}-{sal_max}" if sal_min and sal_max else ""
                results.append(
                    JobPosting(
                        title=item.get("title", "").strip(),
                        company_or_org=(item.get("company") or {}).get("display_name") or "Unknown",
                        category=JobCategory.AGGREGATOR,
                        source="adzuna_in",
                        location=(item.get("location") or {}).get("display_name") or "India",
                        salary_or_pay=salary,
                        posted_date=(item.get("created") or "")[:10] or None,
                        apply_url=item.get("redirect_url", ""),
                        raw_description=html_to_text(item.get("description", "")),
                    )
                )
        return results

    def _fetch_remotive(self, client: httpx.Client) -> list[JobPosting]:
        results: list[JobPosting] = []
        for category in ("qa", "software-dev", "data"):
            try:
                resp = client.get("https://remotive.com/api/remote-jobs", params={"category": category, "limit": 40})
                resp.raise_for_status()
                items = resp.json().get("jobs", [])
            except Exception as exc:
                logger.debug("Remotive fetch failed (%s): %s", category, exc)
                continue

            for item in items:
                loc = item.get("candidate_required_location") or "Remote"
                if not is_india_or_remote(loc) and "worldwide" not in loc.lower():
                    continue
                results.append(
                    JobPosting(
                        title=item.get("title", "").strip(),
                        company_or_org=item.get("company_name", "Unknown").strip(),
                        category=JobCategory.AGGREGATOR,
                        source="remotive",
                        location=loc,
                        salary_or_pay=item.get("salary") or "",
                        posted_date=(item.get("publication_date") or "")[:10] or None,
                        apply_url=item.get("url", ""),
                        skills=item.get("tags") or [],
                        raw_description=html_to_text(item.get("description", "")),
                    )
                )
        return results

    def _fetch_arbeitnow(self, client: httpx.Client) -> list[JobPosting]:
        try:
            resp = client.get("https://www.arbeitnow.com/api/job-board-api")
            resp.raise_for_status()
            items = resp.json().get("data", [])
        except Exception as exc:
            logger.debug("Arbeitnow fetch failed: %s", exc)
            return []

        results: list[JobPosting] = []
        for item in items:
            loc = item.get("location") or ("Remote" if item.get("remote") else "")
            if not (item.get("remote") or is_india_or_remote(loc)):
                continue
            created_ts = item.get("created_at")
            posted_date = None
            if isinstance(created_ts, (int, float)) and created_ts > 0:
                posted_date = datetime.fromtimestamp(created_ts, tz=timezone.utc).date().isoformat()
            results.append(
                JobPosting(
                    title=item.get("title", "").strip(),
                    company_or_org=item.get("company_name", "Unknown").strip(),
                    category=JobCategory.AGGREGATOR,
                    source="arbeitnow",
                    location=loc or "Remote",
                    posted_date=posted_date,
                    apply_url=item.get("url", ""),
                    skills=item.get("tags") or [],
                    raw_description=html_to_text(item.get("description", "")),
                )
            )
        return results

    def _fetch_unstop(self, client: httpx.Client, queries: list[str]) -> list[JobPosting]:
        results: list[JobPosting] = []
        for query in queries[:4]:
            try:
                resp = client.get(
                    "https://unstop.com/api/public/opportunity/search-result",
                    params={"opportunity": "jobs", "searchTerm": query, "per_page": 15},
                )
                resp.raise_for_status()
                items = (resp.json().get("data") or {}).get("data") or []
            except Exception as exc:
                logger.debug("Unstop fetch failed for '%s': %s", query, exc)
                continue

            for item in items:
                seo_url = (item.get("seo_url") or "").strip()
                if seo_url.startswith("http"):
                    apply_url = seo_url
                elif seo_url:
                    apply_url = f"https://unstop.com/{seo_url.lstrip('/')}"
                else:
                    apply_url = "https://unstop.com/jobs"
                org = (item.get("organisation") or {}).get("name") or "Unknown"
                posted_raw = str(item.get("start_date") or item.get("updated_at") or "").strip()
                posted_date = posted_raw[:10] if len(posted_raw) >= 10 and posted_raw[:4].isdigit() else None
                results.append(
                    JobPosting(
                        title=(item.get("title") or "").strip(),
                        company_or_org=org,
                        category=JobCategory.AGGREGATOR,
                        source="unstop",
                        location="India",
                        posted_date=posted_date,
                        deadline_date=(item.get("end_date") or "")[:10] or None,
                        apply_url=apply_url,
                        raw_description=html_to_text(item.get("details") or item.get("seo_description") or ""),
                    )
                )
        return results

    def _fetch_jsearch(self, client: httpx.Client, queries: list[str]) -> list[JobPosting]:
        key = os.getenv("RAPIDAPI_KEY", "").strip()
        if not key:
            return []
        results: list[JobPosting] = []
        headers = {"X-RapidAPI-Key": key, "X-RapidAPI-Host": "jsearch.p.rapidapi.com"}
        for query in queries:
            try:
                resp = client.get(
                    "https://jsearch.p.rapidapi.com/search",
                    headers=headers,
                    params={"query": f"{query} in India", "num_pages": "1", "date_posted": "week"},
                )
                resp.raise_for_status()
                items: list[dict[str, Any]] = resp.json().get("data", [])
            except Exception as exc:
                logger.debug("JSearch failed for '%s': %s", query, exc)
                continue

            for item in items:
                loc = ", ".join(filter(None, [item.get("job_city"), item.get("job_state"), item.get("job_country")]))
                results.append(
                    JobPosting(
                        title=(item.get("job_title") or "").strip(),
                        company_or_org=(item.get("employer_name") or "Unknown").strip(),
                        category=JobCategory.AGGREGATOR,
                        source=f"jsearch:{(item.get('job_publisher') or 'google_jobs').lower()}",
                        location=loc or "India",
                        posted_date=(item.get("job_posted_at_datetime_utc") or "")[:10] or None,
                        apply_url=item.get("job_apply_link") or "",
                        raw_description=item.get("job_description") or "",
                    )
                )
        return results

    def _fetch_serpapi(self, client: httpx.Client, queries: list[str]) -> list[JobPosting]:
        key = os.getenv("SERPAPI_KEY", "").strip()
        if not key:
            return []
        results: list[JobPosting] = []
        for query in queries:
            try:
                resp = client.get(
                    "https://serpapi.com/search.json",
                    params={"engine": "google_jobs", "q": f"{query} India", "api_key": key},
                )
                resp.raise_for_status()
                items = resp.json().get("jobs_results", [])
            except Exception as exc:
                logger.debug("SerpAPI Google Jobs failed for '%s': %s", query, exc)
                continue

            for item in items:
                apply_opts = item.get("apply_options") or []
                apply_url = apply_opts[0].get("link", "") if apply_opts else ""
                if not apply_url:
                    continue
                results.append(
                    JobPosting(
                        title=(item.get("title") or "").strip(),
                        company_or_org=(item.get("company_name") or "Unknown").strip(),
                        category=JobCategory.AGGREGATOR,
                        source=f"google_jobs:{(item.get('via') or 'aggregator').lower()}",
                        location=item.get("location") or "India",
                        apply_url=apply_url,
                        raw_description=item.get("description") or "",
                    )
                )
        return results

    def _fetch_himalayas(self, client: httpx.Client) -> list[JobPosting]:
        try:
            resp = client.get("https://himalayas.app/jobs/api", params={"limit": 50})
            resp.raise_for_status()
            items = resp.json().get("jobs", [])
        except Exception as exc:
            logger.debug("Himalayas fetch failed: %s", exc)
            return []

        results: list[JobPosting] = []
        for item in items:
            locs = item.get("locationRestrictions") or []
            loc_str = ", ".join(locs) if locs else "Worldwide Remote"
            if locs and not is_india_or_remote(loc_str):
                continue
            pub_ts = item.get("pubDate")
            posted = (
                datetime.fromtimestamp(int(pub_ts), tz=timezone.utc).date().isoformat()
                if isinstance(pub_ts, (int, float))
                else None
            )
            apply_url = item.get("applicationLink") or item.get("guid") or ""
            if not apply_url:
                continue
            results.append(
                JobPosting(
                    title=(item.get("title") or "").strip(),
                    company_or_org=(item.get("companyName") or "Unknown").strip(),
                    category=JobCategory.AGGREGATOR,
                    source="himalayas",
                    location=loc_str,
                    posted_date=posted,
                    apply_url=apply_url,
                    raw_description=html_to_text(item.get("description") or item.get("excerpt") or ""),
                )
            )
        return results

    def _fetch_jobicy(self, client: httpx.Client) -> list[JobPosting]:
        try:
            resp = client.get("https://jobicy.com/api/v2/remote-jobs", params={"count": 50})
            resp.raise_for_status()
            items = resp.json().get("jobs", [])
        except Exception as exc:
            logger.debug("Jobicy fetch failed: %s", exc)
            return []

        results: list[JobPosting] = []
        for item in items:
            geo = item.get("jobGeo") or "Anywhere"
            if not (
                any(k in geo.lower() for k in ("anywhere", "worldwide", "apac", "asia"))
                or is_india_or_remote(geo)
            ):
                continue
            results.append(
                JobPosting(
                    title=(item.get("jobTitle") or "").strip(),
                    company_or_org=(item.get("companyName") or "Unknown").strip(),
                    category=JobCategory.AGGREGATOR,
                    source="jobicy",
                    location=geo,
                    posted_date=(item.get("pubDate") or "")[:10] or None,
                    apply_url=item.get("url") or "",
                    raw_description=html_to_text(item.get("jobDescription") or item.get("jobExcerpt") or ""),
                )
            )
        return results
