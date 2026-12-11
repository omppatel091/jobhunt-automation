"""Shared HTML notice scraper and PDF circular enricher for Govt & PSU portals."""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Iterable, Optional
from urllib.parse import urljoin

import httpx
from bs4 import BeautifulSoup

from jobhunt.models import JobCategory, JobPosting
from jobhunt.pdf_parser import extract_circular_metadata, extract_pdf_bytes_metadata, parse_date_to_iso
from jobhunt.sources.base import extract_posted_date, url_has_stale_year

logger = logging.getLogger("jobhunt.sources.govt")

_GOVT_PREFILTER_TERMS = (
    "chemical",
    "petrochemical",
    "polymer",
    "information technology",
    "computer",
    "software",
    "ai",
    "artificial intelligence",
    "machine learning",
    "data science",
    "qa",
    "testing",
    "automation",
    "scientist",
    "scientific",
    "programmer",
    "project associate",
    "project engineer",
    "trainee",
    "technical officer",
    "assistant",
    "engineer",
    "diploma",
    "b.tech",
    "b.e",
    "it officer",
)


@dataclass(frozen=True, slots=True)
class GovtPortalSpec:
    source_id: str
    org_name: str
    url: str
    location: str = "India"
    default_qualification: str = ""
    fetch_pdfs: bool = True


_GOVT_NON_VACANCY_TERMS = (
    "shortlisted",
    "shortlist",
    "waiting list",
    "answer key",
    "provisional result",
    "final result",
    "admit card",
    "call letter",
    "skill / proficiency test",
    "yourdolphin",
    "freedomscientific",
    "click here to get in mail",
    "fake interview",
    "annual general meeting",
    "voting results",
    "scrutinizer",
    "niveshak",
)


def _looks_relevant_notice(text: str) -> bool:
    lower = text.lower()
    if any(bad in lower for bad in _GOVT_NON_VACANCY_TERMS):
        return False
    return any(term in lower for term in _GOVT_PREFILTER_TERMS)


def extract_notices_from_html(
    html: str,
    spec: GovtPortalSpec,
    category: JobCategory,
    client: Optional[httpx.Client] = None,
    max_pdfs: int = 8,
) -> list[JobPosting]:
    """Extract Govt/PSU job notices from HTML tables and PDF/recruitment links."""
    soup = BeautifulSoup(html, "lxml")
    candidates: list[tuple[str, str, str, Optional[str]]] = []
    seen_urls: set[str] = set()

    # 1. Table rows (common on OJAS, GPSC, FreeJobAlert, IndGovtJobs, PSU career pages)
    for row in soup.select("table tr"):
        row_text = " ".join(row.get_text(" ", strip=True).split())
        if len(row_text) < 12 or not _looks_relevant_notice(row_text):
            continue
        link_el = row.select_one("a[href]")
        raw_href = (link_el["href"] or "").strip() if link_el else ""
        if not raw_href or raw_href.startswith("#") or raw_href.lower().startswith("javascript:"):
            href = spec.url
        else:
            href = urljoin(spec.url, raw_href)
        if href in seen_urls:
            continue
        seen_urls.add(href)
        pdf_el = row.select_one("a[href$='.pdf'], a[href*='.pdf?']")
        pdf_raw = (pdf_el["href"] or "").strip() if pdf_el else ""
        pdf_url = (
            urljoin(spec.url, pdf_raw)
            if pdf_raw and not pdf_raw.lower().startswith("javascript:")
            else (href if href.lower().endswith(".pdf") else "")
        )
        deadline = extract_circular_metadata(row_text).deadline_date if any(
            k in row_text.lower() for k in ("last date", "closing", "deadline", "before")
        ) else None
        link_text = link_el.get_text(" ", strip=True) if link_el else ""
        generic_link = link_text.lower() in {"get details", "click here", "view details", "apply online", "details", "notification"}
        title = link_text if len(link_text) > 8 and not generic_link else row_text[:140]
        candidates.append((title, href, pdf_url, deadline))

    # 2. Direct links & notice lists
    for a in soup.select("a[href]"):
        link_text = " ".join(a.get_text(" ", strip=True).split())
        href_raw = a.get("href", "").strip()
        if not href_raw or href_raw.startswith("#") or href_raw.lower().startswith("javascript:"):
            continue
        href = urljoin(spec.url, href_raw)
        if href in seen_urls:
            continue
        combined = f"{link_text} {href_raw}"
        if len(link_text) < 10 or not _looks_relevant_notice(combined):
            continue
        if not (
            href.lower().endswith(".pdf")
            or any(k in href.lower() for k in ("recruit", "career", "advt", "job", "vacancy", "opening", "notification"))
        ):
            continue
        seen_urls.add(href)
        pdf_url = href if href.lower().endswith(".pdf") else ""
        candidates.append((link_text[:160], href, pdf_url, None))

    postings: list[JobPosting] = []
    pdfs_fetched = 0
    details_fetched = 0
    is_aggregator = (
        spec.source_id.startswith("freejobalert")
        or spec.source_id in {"indgovtjobs", "sarkariresult"}
    )

    for title, apply_url, pdf_url, inline_deadline in candidates[:30]:
        if url_has_stale_year(apply_url):
            continue
        title_l = title.lower()
        if is_aggregator and title_l.startswith(("govt jobs for ", "diploma govt jobs", "latest govt jobs")):
            continue

        meta = extract_circular_metadata(title)
        posted_date: Optional[str] = None
        if pdf_url and spec.fetch_pdfs and client is not None and pdfs_fetched < max_pdfs:
            try:
                pdf_resp = client.get(pdf_url, timeout=10.0)
                if pdf_resp.status_code == 200 and b"%PDF" in pdf_resp.content[:16]:
                    meta = extract_pdf_bytes_metadata(pdf_resp.content)
                    pdfs_fetched += 1
            except Exception as exc:
                logger.debug("PDF fetch failed (%s): %s", pdf_url, exc)
        elif is_aggregator and apply_url != spec.url and client is not None and details_fetched < 12:
            try:
                detail_resp = client.get(apply_url, timeout=10.0)
                if detail_resp.status_code == 200:
                    detail_soup = BeautifulSoup(detail_resp.text, "lxml")
                    for sel, attr in (
                        ("meta[property='article:published_time']", "content"),
                        ("meta[property='article:modified_time']", "content"),
                        ("time[datetime]", "datetime"),
                    ):
                        el = detail_soup.select_one(sel)
                        if el and el.get(attr):
                            posted_date = parse_date_to_iso(str(el.get(attr))[:10]) or posted_date
                            if posted_date:
                                break
                    for tag in detail_soup(["script", "style", "nav", "footer", "aside"]):
                        tag.decompose()
                    main_node = detail_soup.select_one("article, main, div.entry-content, div.post-content") or detail_soup
                    detail_text = " ".join(main_node.get_text(" ", strip=True).split())
                    meta = extract_circular_metadata(detail_text[:8000])
                    if not posted_date:
                        posted_date = extract_posted_date(detail_text[:1500])
                    details_fetched += 1
            except Exception as exc:
                logger.debug("Aggregator detail fetch failed (%s): %s", apply_url, exc)

        postings.append(
            JobPosting(
                title=title,
                company_or_org=spec.org_name,
                category=category,
                source=spec.source_id,
                location=spec.location,
                qualification=meta.qualification or spec.default_qualification,
                gate_required=meta.gate_required,
                is_contractual=meta.is_contractual,
                vacancies=meta.vacancies,
                age_limit=meta.age_limit,
                posted_date=posted_date,
                deadline_date=meta.deadline_date or inline_deadline,
                apply_url=apply_url,
                notification_pdf_url=pdf_url,
                raw_description=meta.raw_text[:6000] if meta.raw_text else title,
            )
        )
    return postings


def _fetch_one_spec(
    spec: GovtPortalSpec,
    category: JobCategory,
    client: httpx.Client,
) -> list[JobPosting]:
    try:
        resp = client.get(spec.url)
        resp.raise_for_status()
        return extract_notices_from_html(resp.text, spec, category, client=client)
    except Exception as exc:
        logger.debug("Govt/PSU fetch failed for %s (%s): %s", spec.source_id, spec.url, exc)
        return []


def fetch_specs(
    specs: Iterable[GovtPortalSpec],
    category: JobCategory,
    client: httpx.Client,
) -> list[JobPosting]:
    """Fetch and parse Govt/PSU portal specs concurrently."""
    spec_list = list(specs)
    if len(spec_list) <= 1:
        return [j for s in spec_list for j in _fetch_one_spec(s, category, client)]

    all_jobs: list[JobPosting] = []
    with ThreadPoolExecutor(max_workers=min(6, len(spec_list))) as pool:
        for batch in pool.map(lambda s: _fetch_one_spec(s, category, client), spec_list):
            all_jobs.extend(batch)
    return all_jobs
