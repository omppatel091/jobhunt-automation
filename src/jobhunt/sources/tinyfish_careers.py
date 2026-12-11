"""Company career page discovery and detail extraction using TinyFish Search & Fetch APIs."""

from __future__ import annotations

import html
import logging
import os
import re
from typing import Any
from urllib.parse import urlparse

import httpx

from jobhunt.config import AppConfig
from jobhunt.filters import _any_term
from jobhunt.models import JobCategory, JobPosting, canonicalize_url
from jobhunt.sources.base import BaseSource, extract_posted_date, url_has_stale_year

logger = logging.getLogger("jobhunt.sources.tinyfish")

TINYFISH_SEARCH_URL = "https://api.search.tinyfish.ai"
TINYFISH_FETCH_URL = "https://api.fetch.tinyfish.ai"

# Job boards / aggregators / noisy domains already covered elsewhere or not company career pages.
_EXCLUDED_DOMAINS = (
    "naukri.com",
    "glassdoor.co.in",
    "glassdoor.com",
    "indeed.com",
    "shine.com",
    "timesjobs.com",
    "ambitionbox.com",
    "foundit.in",
    "monsterindia.com",
    "freshersworld.com",
    "freshersnow.com",
    "internshala.com",
    "linkedin.com",
    "wellfound.com",
    "freejobalert.com",
    "indgovtjobs.in",
    "sarkariresult.com",
    "unstop.com",
    "adzuna.in",
    "remotive.com",
    "arbeitnow.com",
    "himalayas.app",
    "jobicy.com",
    "cutshort.io",
    "instahyre.com",
    "hirist.tech",
    "hirist.com",
    "builtin.com",
    "levels.fyi",
    "medium.com",
    "geeksforgeeks.org",
    "reddit.com",
    "quora.com",
    "youtube.com",
    "wikipedia.org",
    "github.com",
    "simplify.jobs",
    "michaelpage.co.in",
    "michaelpage.com",
    "monster.com",
    "ziprecruiter.com",
    "dice.com",
)

_LISTICLE_TITLE_RE = re.compile(
    r"^\s*(?:[\d,+]+\s+.*jobs\b|.*jobs\s+in\s+[a-z\s]+$|top\s+\d+|best\s+\d+|how\s+to\b)",
    re.IGNORECASE,
)

_SALARY_RE = re.compile(
    r"(?:₹\s*[\d,]+(?:\.\d+)?(?:\s*(?:-|to|–)\s*₹?\s*[\d,]+(?:\.\d+)?)?\s*(?:LPA|lac|lakhs?|L|K|/yr|/mo(?:nth)?)?|"
    r"\b\d+(?:\.\d+)?\s*(?:-|to|–)\s*\d+(?:\.\d+)?\s*LPA\b)",
    re.IGNORECASE,
)

_LOCATION_PRIORITY: tuple[tuple[str, str], ...] = (
    ("ahmedabad", "Ahmedabad, Gujarat"),
    ("gandhinagar", "Gandhinagar, Gujarat"),
    ("vadodara", "Vadodara, Gujarat"),
    ("baroda", "Vadodara, Gujarat"),
    ("surat", "Surat, Gujarat"),
    ("bharuch", "Bharuch, Gujarat"),
    ("ankleshwar", "Ankleshwar, Gujarat"),
    ("jamnagar", "Jamnagar, Gujarat"),
    ("rajkot", "Rajkot, Gujarat"),
    ("gujarat", "Gujarat, India"),
    ("bengaluru", "Bengaluru, India"),
    ("bangalore", "Bengaluru, India"),
    ("hyderabad", "Hyderabad, India"),
    ("pune", "Pune, India"),
    ("navi mumbai", "Navi Mumbai, India"),
    ("mumbai", "Mumbai, India"),
    ("thane", "Thane, India"),
    ("gurugram", "Gurugram, India"),
    ("gurgaon", "Gurugram, India"),
    ("noida", "Noida, India"),
    ("delhi", "Delhi NCR, India"),
    ("chennai", "Chennai, India"),
    ("kolkata", "Kolkata, India"),
)

_FOREIGN_ONLY_HINTS = (
    "united states",
    "usa",
    "san francisco",
    "new york",
    "seattle",
    "austin",
    "boston",
    "london",
    "united kingdom",
    "berlin",
    "munich",
    "toronto",
    "vancouver",
    "singapore",
    "sydney",
    "tokyo",
    "amsterdam",
)

_GENERIC_PAGE_TITLES = frozenset({
    "careers",
    "career",
    "jobs",
    "job application",
    "open positions",
    "current openings",
    "search for jobs",
    "job search",
})


def _host_matches(host: str, domain: str) -> bool:
    return host == domain or host.endswith(f".{domain}")


def _is_candidate_career_url(url: str, title: str, exclude_seniority: list[str]) -> bool:
    """Keep direct company/ATS job posting URLs and reject aggregators or senior-only roles."""
    parsed = urlparse((url or "").strip())
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return False

    host = parsed.netloc.lower()
    if any(_host_matches(host, dom) for dom in _EXCLUDED_DOMAINS):
        return False
    if "myworkdayjobs.com" in host and "/job/" not in parsed.path.lower():
        return False

    title_clean = (title or "").strip()
    if title_clean and _LISTICLE_TITLE_RE.search(title_clean):
        return False
    if title_clean and exclude_seniority and _any_term(title_clean.lower(), exclude_seniority):
        return False

    return True


def _clean_title_and_company(raw_title: str, markdown_text: str, url: str) -> tuple[str, str]:
    """Derive a clean job title and organization name from TinyFetch output and URL."""
    title = " ".join(html.unescape(raw_title or "").split())
    company = ""

    parsed = urlparse(url)
    host = parsed.netloc.lower()
    path_parts = [p for p in parsed.path.split("/") if p]
    ats_company = ""
    if any(dom in host for dom in ("greenhouse.io", "lever.co", "ashbyhq.com", "smartrecruiters.com", "workable.com")):
        if path_parts:
            ats_company = path_parts[0].replace("-", " ").replace("_", " ").title()
    elif "myworkdayjobs.com" in host:
        ats_company = host.split(".")[0].replace("-", " ").title()

    def _looks_like_role(segment: str) -> bool:
        return bool(re.search(r"\b(engineer|developer|sdet|scientist|analyst|intern|qa|ml|ai|architect|specialist)\b", segment, re.IGNORECASE))

    # Handle "<Company> - <Title>" (common on Lever/Ashby/Workday) vs "<Title> | <Company>"
    for sep in (" | ", " @ ", " — ", " - "):
        if sep not in title:
            continue
        parts = [p.strip() for p in title.split(sep) if p.strip()]
        if len(parts) < 2:
            continue
        head, tail = parts[0], parts[-1]
        tail_l = tail.lower()
        head_token = re.sub(r"[^a-z0-9]", "", head.lower())
        ats_token = re.sub(r"[^a-z0-9]", "", ats_company.lower())
        if ats_token and head_token and (ats_token in head_token or head_token in ats_token) and _looks_like_role(tail):
            company = head
            title = sep.join(parts[1:]).strip()
            break
        if _looks_like_role(tail) and not _looks_like_role(head) and len(head.split()) <= 4:
            company = head
            title = sep.join(parts[1:]).strip()
            break
        if (
            tail_l not in ("careers", "jobs", "remote", "india", "full time", "hybrid", "sdet")
            and not _looks_like_role(tail)
        ):
            company = tail
            title = sep.join(parts[:-1]).strip()
            break

    if not title or title.lower() in _GENERIC_PAGE_TITLES:
        for line in (markdown_text or "").splitlines():
            stripped = html.unescape(line.strip().lstrip("#").strip())
            if 4 <= len(stripped) <= 120 and stripped.lower() not in _GENERIC_PAGE_TITLES:
                title = stripped
                break

    if not company:
        if ats_company:
            company = ats_company
        else:
            labels = [lbl for lbl in host.split(".") if lbl not in ("www", "careers", "jobs", "apply", "in", "en", "co", "com", "org", "io", "ai", "net")]
            company = (labels[0] if labels else host).replace("-", " ").title()

    return title.strip(), company.strip()


def _extract_location(title: str, text: str) -> tuple[str, bool]:
    """Detect Indian/Gujarat/Remote location and reject explicitly non-India postings."""
    sample = f"{title}\n{(text or '')[:1500]}".lower()
    for needle, display in _LOCATION_PRIORITY:
        if re.search(rf"\b{re.escape(needle)}\b", sample):
            return display, True

    has_india = re.search(r"\bindia\b", sample) is not None
    has_remote = re.search(r"\bremote\b", sample) is not None
    if has_india:
        return ("Remote - India" if has_remote else "India"), True

    has_foreign = any(re.search(rf"\b{re.escape(h)}\b", sample) for h in _FOREIGN_ONLY_HINTS)
    if has_foreign:
        return "", False

    if has_remote:
        return "Remote", True

    return "India", True


def _extract_salary(text: str) -> str:
    m = _SALARY_RE.search((text or "")[:3000])
    return m.group(0).strip() if m else ""


def _chunked(items: list[dict[str, Any]], size: int = 10) -> list[list[dict[str, Any]]]:
    return [items[i : i + size] for i in range(0, len(items), size)]


class TinyFishCareersSource(BaseSource):
    """Discover company career page openings via TinyFish Search and extract JDs via TinyFish Fetch."""

    name = "tinyfish_careers"
    category = JobCategory.ATS_DIRECT

    def fetch(self, cfg: AppConfig) -> list[JobPosting]:
        tf_cfg = cfg.sources.get("portals", {}).get("tinyfish_careers", {})
        if not tf_cfg.get("enabled", True):
            return []

        api_key = os.getenv("TINYFISH_API_KEY", "").strip()
        if not api_key:
            logger.info("Skipping TinyFish careers search (TINYFISH_API_KEY not set)")
            return []

        headers = {"X-API-Key": api_key, "Content-Type": "application/json"}
        location_code = str(tf_cfg.get("location", "IN"))
        language_code = str(tf_cfg.get("language", "en"))
        max_per_query = int(tf_cfg.get("max_search_results_per_query", 10))
        max_fetch_urls = int(tf_cfg.get("max_fetch_urls", 30))
        ats_domains = [d.strip() for d in tf_cfg.get("ats_domains", []) if d and d.strip()]
        exclude_seniority = cfg.keywords.get("exclude_seniority_keywords", [])

        query_specs = tf_cfg.get("queries") or [
            {"query": q, "use_ats_domains": True} for q in cfg.sources.get("search_queries", [])
        ]

        candidates_by_url: dict[str, dict[str, Any]] = {}
        client = self._get_client()
        should_close = self._external_client is None
        try:
            for spec in query_specs:
                if isinstance(spec, str):
                    query_str, use_ats = spec, False
                else:
                    query_str = (spec.get("query") or "").strip()
                    use_ats = bool(spec.get("use_ats_domains", False))
                if not query_str:
                    continue

                params: dict[str, Any] = {
                    "query": query_str,
                    "location": location_code,
                    "language": language_code,
                }
                if use_ats and ats_domains:
                    params["include_domains"] = ",".join(ats_domains)

                try:
                    resp = client.get(TINYFISH_SEARCH_URL, params=params, headers=headers, timeout=30.0)
                    resp.raise_for_status()
                    results = resp.json().get("results", []) or []
                except Exception as exc:
                    logger.warning("TinyFish search failed for '%s': %s", query_str, exc)
                    continue

                for item in results[:max_per_query]:
                    raw_url = (item.get("url") or "").strip()
                    raw_title = (item.get("title") or "").strip()
                    if not _is_candidate_career_url(raw_url, raw_title, exclude_seniority):
                        continue
                    canon = canonicalize_url(raw_url)
                    if canon and canon not in candidates_by_url:
                        candidates_by_url[canon] = item

            candidate_list = list(candidates_by_url.values())[:max_fetch_urls]
            if not candidate_list:
                return []

            jobs: list[JobPosting] = []
            by_requested_url = {item["url"]: item for item in candidate_list}

            for batch in _chunked(candidate_list, size=10):
                batch_urls = [c["url"] for c in batch]
                try:
                    fetch_resp = client.post(
                        TINYFISH_FETCH_URL,
                        json={"urls": batch_urls, "format": "markdown"},
                        headers=headers,
                        timeout=45.0,
                    )
                    fetch_resp.raise_for_status()
                    payload = fetch_resp.json()
                except Exception as exc:
                    logger.warning("TinyFish fetch batch failed (%d urls): %s", len(batch_urls), exc)
                    continue

                for err in payload.get("errors", []) or []:
                    logger.debug("TinyFish fetch skipped %s: %s", err.get("url"), err.get("error"))

                for page in payload.get("results", []) or []:
                    req_url = page.get("url") or ""
                    final_url = (page.get("final_url") or req_url).strip()
                    search_meta = by_requested_url.get(req_url, {})

                    text = (page.get("text") or "").strip()
                    desc_meta = (page.get("description") or search_meta.get("snippet") or "").strip()
                    raw_title = (page.get("title") or search_meta.get("title") or "").strip()

                    clean_title, company = _clean_title_and_company(raw_title, text, final_url)
                    if not clean_title or url_has_stale_year(final_url):
                        continue

                    combined_desc = f"{desc_meta}\n\n{text}".strip()[:6000]
                    if len(combined_desc) < 120:
                        continue

                    location_str, is_india_match = _extract_location(clean_title, f"{desc_meta}\n{text}")
                    if not is_india_match:
                        continue

                    pub_raw = str(page.get("published_date") or "").strip()
                    posted_date = (
                        pub_raw[:10]
                        if len(pub_raw) >= 10 and pub_raw[:4].isdigit()
                        else extract_posted_date(f"{desc_meta}\n{text[:1500]}")
                    )

                    host = urlparse(final_url).netloc.lower().removeprefix("www.") or "careers"

                    jobs.append(
                        JobPosting(
                            title=clean_title,
                            company_or_org=company or host,
                            category=JobCategory.ATS_DIRECT,
                            source=f"tinyfish:{host}",
                            location=location_str,
                            salary_or_pay=_extract_salary(text),
                            posted_date=posted_date,
                            apply_url=final_url,
                            raw_description=combined_desc,
                        )
                    )
            return jobs
        finally:
            if should_close:
                client.close()
