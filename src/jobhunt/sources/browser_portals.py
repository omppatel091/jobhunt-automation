"""Playwright persistent-session extractors for major Indian & global IT job portals.

Supports Naukri, Apna, LinkedIn, Foundit, Internshala, Indeed India, Hirist,
Instahyre, Cutshort, Wellfound, Glassdoor India, Shine, and TimesJobs.
Users authenticate interactively once via `python -m jobhunt login <portal>` so
credentials stay inside the local browser profile (`data/browser_profile/`) and
anti-bot/CAPTCHA gates are never bypassed programmatically.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote_plus, urljoin

from jobhunt.config import AppConfig
from jobhunt.models import JobCategory, JobPosting
from jobhunt.sources.base import BaseSource

logger = logging.getLogger("jobhunt.sources.browser")

PORTAL_LOGIN_URLS = {
    "naukri": "https://www.naukri.com/nlogin/login",
    "apna": "https://apna.co/",
    "linkedin": "https://www.linkedin.com/login",
    "foundit": "https://www.foundit.in/rio/login",
    "internshala": "https://internshala.com/login/user",
    "indeed": "https://secure.indeed.com/auth",
    "hirist": "https://www.hirist.tech/",
    "instahyre": "https://www.instahyre.com/login/",
    "cutshort": "https://cutshort.io/",
    "wellfound": "https://wellfound.com/login",
    "glassdoor": "https://www.glassdoor.co.in/profile/login_input.htm",
    "shine": "https://www.shine.com/myshine/login/",
    "timesjobs": "https://www.timesjobs.com/candidate/login.html",
}

_BLOCK_INDICATORS = (
    "verify you are human",
    "captcha",
    "unusual traffic",
    "are you a robot",
    "security verification",
    "access denied",
)


@dataclass(frozen=True, slots=True)
class _DetailPortalSpec:
    source: str
    base_url: str
    search_url_template: str
    link_selector: str
    jd_selector: str = "main, article, body"
    company_selector: str = ""
    fallback_company: str = ""


_DETAIL_PORTAL_SPECS: dict[str, _DetailPortalSpec] = {
    "apna": _DetailPortalSpec(
        source="apna",
        base_url="https://apna.co",
        search_url_template="https://apna.co/jobs?search={query}",
        link_selector="a[href*='/job/']",
        jd_selector="main",
        fallback_company="Apna Listing",
    ),
    "indeed": _DetailPortalSpec(
        source="indeed",
        base_url="https://in.indeed.com",
        search_url_template="https://in.indeed.com/jobs?q={query}&l=India",
        link_selector="a.jcs-JobTitle, a[href*='/viewjob'], a[href*='/rc/clk']",
        jd_selector="div#jobDescriptionText, main",
        company_selector="div[data-testid='inlineHeader-companyName'], span.companyName",
        fallback_company="Indeed India Listing",
    ),
    "hirist": _DetailPortalSpec(
        source="hirist",
        base_url="https://www.hirist.tech",
        search_url_template="https://www.hirist.tech/search?q={query}",
        link_selector="a[href*='/j/'], a[href*='/job/']",
        jd_selector="div.job-description, main",
        fallback_company="Hirist Listing",
    ),
    "instahyre": _DetailPortalSpec(
        source="instahyre",
        base_url="https://www.instahyre.com",
        search_url_template="https://www.instahyre.com/search-jobs/?job_functions=&skills={query}",
        link_selector="a[href*='/job-']",
        jd_selector="div.job-description, main",
        fallback_company="Instahyre Listing",
    ),
    "cutshort": _DetailPortalSpec(
        source="cutshort",
        base_url="https://cutshort.io",
        search_url_template="https://cutshort.io/jobs?search={query}",
        link_selector="a[href*='/job/']",
        jd_selector="main",
        fallback_company="Cutshort Listing",
    ),
    "wellfound": _DetailPortalSpec(
        source="wellfound",
        base_url="https://wellfound.com",
        search_url_template="https://wellfound.com/jobs?q={query}",
        link_selector="a[href*='/jobs/']",
        jd_selector="div[class*='description'], main",
        fallback_company="Wellfound Startup",
    ),
    "glassdoor": _DetailPortalSpec(
        source="glassdoor",
        base_url="https://www.glassdoor.co.in",
        search_url_template="https://www.glassdoor.co.in/Job/india-{slug}-jobs-SRCH_IL.0,5_IN115_KO6,30.htm",
        link_selector="a[data-test='job-title'], a[href*='/job-listing/']",
        jd_selector="div[class*='JobDetails_jobDescription'], main",
        fallback_company="Glassdoor India Listing",
    ),
    "shine": _DetailPortalSpec(
        source="shine",
        base_url="https://www.shine.com",
        search_url_template="https://www.shine.com/job-search/{slug}-jobs",
        link_selector="a[href*='/jobs/']",
        jd_selector="div.jobDetailDesc, main",
        fallback_company="Shine Listing",
    ),
    "timesjobs": _DetailPortalSpec(
        source="timesjobs",
        base_url="https://www.timesjobs.com",
        search_url_template="https://www.timesjobs.com/candidate/job-search.html?searchType=personalizedSearch&txtKeywords={query}",
        link_selector="a[href*='job-detail'], h2 a[href]",
        jd_selector="div.jd-desc, main",
        fallback_company="TimesJobs Listing",
    ),
}


@dataclass(slots=True)
class BrowserPortalStatus:
    jobs: list[JobPosting] = field(default_factory=list)
    needs_attention: list[str] = field(default_factory=list)


def _open_persistent_context(playwright: Any, profile_dir: Path, headless: bool) -> Any:
    profile_dir.mkdir(parents=True, exist_ok=True)
    for channel in ("chrome", "msedge", None):
        try:
            kwargs: dict[str, Any] = {
                "user_data_dir": str(profile_dir),
                "headless": headless,
                "viewport": {"width": 1366, "height": 900},
                "ignore_default_args": ["--enable-automation"],
                "args": ["--disable-blink-features=AutomationControlled"],
            }
            if channel:
                kwargs["channel"] = channel
            return playwright.chromium.launch_persistent_context(**kwargs)
        except Exception:
            continue
    raise RuntimeError(
        "No Playwright browser available. Install Chrome/Edge or run `playwright install chromium`."
    )


def interactive_login(portal: str, cfg: AppConfig) -> None:
    """Launch a visible persistent browser window for the user to log in manually."""
    key = portal.lower().strip()
    if key not in PORTAL_LOGIN_URLS:
        raise ValueError(f"Unsupported portal '{portal}'. Choose from: {', '.join(PORTAL_LOGIN_URLS)}")

    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        ctx = _open_persistent_context(p, cfg.browser_profile_dir, headless=False)
        page = ctx.new_page()
        page.goto(PORTAL_LOGIN_URLS[key], wait_until="domcontentloaded", timeout=30000)
        print(f"\nOpened {key} login page in persistent profile: {cfg.browser_profile_dir}")
        print("Complete sign-in / any verification in the browser window, then press ENTER here to save session...")
        try:
            input()
        finally:
            ctx.close()


def _page_is_blocked(html_lower: str) -> bool:
    return any(marker in html_lower for marker in _BLOCK_INDICATORS)


class BrowserPortalsSource(BaseSource):
    """Extracts full job details across Indian & global browser-rendered portals."""

    name = "browser_portals"
    category = JobCategory.PRIVATE_PORTAL

    def __init__(self) -> None:
        super().__init__()
        self.last_status = BrowserPortalStatus()

    def fetch(self, cfg: AppConfig) -> list[JobPosting]:
        bp_cfg = cfg.sources.get("portals", {}).get("browser_portals", {})
        if not bp_cfg.get("enabled", True):
            return []

        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            logger.warning("Playwright not installed; skipping browser_portals.")
            return []

        sites_cfg = bp_cfg.get("sites", {})
        queries = cfg.sources.get("search_queries", [])
        max_per_query = int(bp_cfg.get("max_jobs_per_query", 15))
        headless = bool(bp_cfg.get("headless", False))

        custom_extractors: dict[str, Callable[[Any, str, int], list[JobPosting]]] = {
            "naukri": self._extract_naukri,
            "linkedin": self._extract_linkedin,
            "foundit": self._extract_foundit,
            "internshala": self._extract_internshala,
        }

        status = BrowserPortalStatus()
        use_profile = bool(bp_cfg.get("use_login_profile", False))
        with sync_playwright() as p:
            if use_profile:
                ctx = _open_persistent_context(p, cfg.browser_profile_dir, headless=headless)
                browser = None
            else:
                browser = p.chromium.launch(
                    channel="chrome",
                    headless=headless,
                    args=["--disable-blink-features=AutomationControlled"],
                )
                ctx = browser.new_context(
                    viewport={"width": 1366, "height": 900},
                    user_agent=(
                        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
                    ),
                )
            page = ctx.new_page()
            try:
                all_sites = list(dict.fromkeys([*custom_extractors.keys(), *_DETAIL_PORTAL_SPECS.keys()]))
                for site_name in all_sites:
                    if not sites_cfg.get(site_name, {}).get("enabled", False):
                        continue
                    for query in queries:
                        try:
                            if site_name in custom_extractors:
                                extracted = custom_extractors[site_name](page, query, max_per_query)
                            else:
                                extracted = self._extract_detail_portal(
                                    page, _DETAIL_PORTAL_SPECS[site_name], query, max_per_query
                                )
                            status.jobs.extend(extracted)
                        except _PortalAttentionRequired as exc:
                            msg = f"{site_name}: {exc}"
                            if msg not in status.needs_attention:
                                status.needs_attention.append(msg)
                            break
                        except Exception as exc:
                            logger.warning("Browser extractor error on %s (%s): %s", site_name, query, exc)
            finally:
                ctx.close()
                if browser is not None:
                    browser.close()

        self.last_status = status
        return status.jobs

    def _safe_goto(self, page: Any, url: str) -> None:
        page.goto(url, wait_until="domcontentloaded", timeout=30000)
        page.wait_for_timeout(2000)
        if _page_is_blocked(page.content().lower()):
            raise _PortalAttentionRequired("Verification/CAPTCHA gate encountered; run manual login/refresh.")

    def _extract_detail_portal(
        self, page: Any, spec: _DetailPortalSpec, query: str, limit: int
    ) -> list[JobPosting]:
        """Shared link-and-detail extractor for portals with search cards linking to full JD pages."""
        slug = quote_plus(query).replace("+", "-")
        search_url = spec.search_url_template.format(query=quote_plus(query), slug=slug)
        self._safe_goto(page, search_url)

        anchors = page.locator(spec.link_selector).all()[:limit]
        seen: set[str] = set()
        urls: list[str] = []
        for a in anchors:
            href = (a.get_attribute("href") or "").strip()
            if not href or href.startswith("#") or href.lower().startswith("javascript:"):
                continue
            full = urljoin(spec.base_url, href)
            if full not in seen:
                seen.add(full)
                urls.append(full)

        results: list[JobPosting] = []
        for job_url in urls:
            try:
                self._safe_goto(page, job_url)
                h1 = page.locator("h1").first
                title = h1.inner_text().strip() if h1.count() else ""
                if not title:
                    continue
                company = spec.fallback_company or f"{spec.source.title()} Listing"
                if spec.company_selector:
                    comp_loc = page.locator(spec.company_selector).first
                    if comp_loc.count():
                        company = comp_loc.inner_text().strip() or company
                jd_loc = page.locator(spec.jd_selector).first
                body_text = jd_loc.inner_text().strip() if jd_loc.count() else ""
                results.append(
                    JobPosting(
                        title=title,
                        company_or_org=company,
                        category=JobCategory.PRIVATE_PORTAL,
                        source=spec.source,
                        location="India",
                        apply_url=job_url,
                        raw_description=body_text[:5000],
                    )
                )
            except _PortalAttentionRequired:
                raise
            except Exception:
                continue
        return results

    def _extract_naukri(self, page: Any, query: str, limit: int) -> list[JobPosting]:
        slug = quote_plus(query).replace("+", "-")
        url = f"https://www.naukri.com/{slug}-jobs?experience=1&jobAge=1"
        self._safe_goto(page, url)
        cards = page.locator("div.srp-jobtuple-wrapper, article.jobTuple").all()[:limit]
        links: list[dict[str, str]] = []
        for card in cards:
            a = card.locator("a.title").first
            if a.count() == 0:
                continue
            href = a.get_attribute("href") or ""
            comp = card.locator("a.comp-name").first
            loc = card.locator("span.locWdth").first
            exp = card.locator("span.expwdth").first
            sal = card.locator("span.sal-wrap span, span.salary").first
            age = card.locator("span.job-post-day").first
            links.append({
                "title": a.inner_text().strip(),
                "url": href,
                "company": comp.inner_text().strip() if comp.count() else "Unknown",
                "location": loc.inner_text().strip() if loc.count() else "India",
                "exp": exp.inner_text().strip() if exp.count() else "",
                "salary": sal.inner_text().strip() if sal.count() else "",
                "age": age.inner_text().strip().lower() if age.count() else "",
            })

        today = date.today()
        results: list[JobPosting] = []
        for item in links:
            if not item["url"]:
                continue
            posted_date: str | None = None
            age_txt = item["age"]
            if any(k in age_txt for k in ("just now", "today", "hour", "few")):
                posted_date = today.isoformat()
            elif m_day := re.search(r"(\d+)\s*\+?\s*day", age_txt):
                posted_date = (today - timedelta(days=int(m_day.group(1)))).isoformat()

            jd = ""
            try:
                self._safe_goto(page, item["url"])
                jd_loc = page.locator("section.styles_job-desc-container__txpYf, div.dang-inner-html").first
                if jd_loc.count():
                    jd = jd_loc.inner_text().strip()
            except _PortalAttentionRequired:
                raise
            except Exception:
                pass
            results.append(
                JobPosting(
                    title=item["title"],
                    company_or_org=item["company"],
                    category=JobCategory.PRIVATE_PORTAL,
                    source="naukri",
                    location=item["location"],
                    salary_or_pay=item["salary"],
                    posted_date=posted_date,
                    apply_url=item["url"],
                    raw_description=f"Experience: {item['exp']}\n{jd}".strip(),
                )
            )
        return results

    def _extract_linkedin(self, page: Any, query: str, limit: int) -> list[JobPosting]:
        url = f"https://www.linkedin.com/jobs/search/?keywords={quote_plus(query)}&location=India&f_E=1%2C2"
        self._safe_goto(page, url)
        if "authwall" in page.url.lower() or "linkedin.com/login" in page.url.lower():
            raise _PortalAttentionRequired("LinkedIn login required (`jobhunt login linkedin`).")

        cards = page.locator("li.jobs-search-results__list-item, div.job-card-container").all()[:limit]
        results: list[JobPosting] = []
        for card in cards:
            try:
                card.click()
                page.wait_for_timeout(1200)
                link = card.locator("a.job-card-list__title, a.job-card-container__link").first
                title = link.inner_text().strip() if link.count() else ""
                href = link.get_attribute("href") or "" if link.count() else ""
                if href.startswith("/"):
                    href = f"https://www.linkedin.com{href}"
                comp = card.locator(".job-card-container__primary-description, .artdeco-entity-lockup__subtitle").first
                loc = card.locator(".job-card-container__metadata-item").first
                jd = page.locator("div.jobs-description__content, div#job-details").first
                if not title or not href:
                    continue
                results.append(
                    JobPosting(
                        title=title,
                        company_or_org=comp.inner_text().strip() if comp.count() else "Unknown",
                        category=JobCategory.PRIVATE_PORTAL,
                        source="linkedin",
                        location=loc.inner_text().strip() if loc.count() else "India",
                        apply_url=href,
                        raw_description=jd.inner_text().strip() if jd.count() else "",
                    )
                )
            except Exception:
                continue
        return results

    def _extract_foundit(self, page: Any, query: str, limit: int) -> list[JobPosting]:
        url = f"https://www.foundit.in/srp/results?query={quote_plus(query)}&experienceRanges=0~3"
        self._safe_goto(page, url)
        cards = page.locator("div.srpResultCardContainer, div.cardContainer").all()[:limit]
        results: list[JobPosting] = []
        for card in cards:
            a = card.locator("a[href*='/job/']").first
            if a.count() == 0:
                continue
            href = a.get_attribute("href") or ""
            if href.startswith("/"):
                href = f"https://www.foundit.in{href}"
            results.append(
                JobPosting(
                    title=a.inner_text().strip(),
                    company_or_org="Foundit Listing",
                    category=JobCategory.PRIVATE_PORTAL,
                    source="foundit",
                    location="India",
                    apply_url=href,
                    raw_description=card.inner_text().strip(),
                )
            )
        return results

    def _extract_internshala(self, page: Any, query: str, limit: int) -> list[JobPosting]:
        slug = quote_plus(query).replace("+", "-")
        url = f"https://internshala.com/jobs/{slug}-jobs/"
        self._safe_goto(page, url)
        cards = page.locator("div.individual_internship").all()[:limit]
        results: list[JobPosting] = []
        for card in cards:
            title_a = card.locator("a.job-title-href, h3.job-internship-name a").first
            comp_el = card.locator("p.company-name").first
            loc_el = card.locator("div.locations a, p.locations").first
            if title_a.count() == 0:
                continue
            href = title_a.get_attribute("href") or ""
            if href.startswith("/"):
                href = f"https://internshala.com{href}"
            results.append(
                JobPosting(
                    title=title_a.inner_text().strip(),
                    company_or_org=comp_el.inner_text().strip() if comp_el.count() else "Unknown",
                    category=JobCategory.PRIVATE_PORTAL,
                    source="internshala",
                    location=loc_el.inner_text().strip() if loc_el.count() else "India",
                    apply_url=href,
                    raw_description=card.inner_text().strip(),
                )
            )
        return results


class _PortalAttentionRequired(Exception):
    """Raised when a portal presents a login wall or CAPTCHA requiring user interaction."""
