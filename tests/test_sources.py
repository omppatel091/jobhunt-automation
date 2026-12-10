"""Tests for ATS, LinkedIn guest, Aggregator, and Govt/PSU HTML connectors."""

from pathlib import Path

import httpx
from pytest_httpx import HTTPXMock

from jobhunt.config import load_config
from jobhunt.models import JobCategory
from jobhunt.sources.aggregators import AggregatorsSource
from jobhunt.sources.ats_boards import ATSBoardsSource
from jobhunt.sources.browser_portals import PORTAL_LOGIN_URLS
from jobhunt.sources.govt_common import GovtPortalSpec, extract_notices_from_html
from jobhunt.sources.linkedin_guest import LinkedInGuestSource

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def test_ats_boards_greenhouse_fetch(httpx_mock: HTTPXMock) -> None:
    cfg = load_config(PROJECT_ROOT)
    cfg.sources["portals"]["ats_boards"] = {
        "enabled": True,
        "greenhouse": ["postman"],
        "lever": [],
        "ashby": [],
    }
    httpx_mock.add_response(
        url="https://boards-api.greenhouse.io/v1/boards/postman/jobs?content=true",
        json={
            "jobs": [
                {
                    "title": "SDET - Automation Testing",
                    "location": {"name": "Bengaluru, India"},
                    "updated_at": "2026-12-08T10:00:00Z",
                    "absolute_url": "https://boards.greenhouse.io/postman/jobs/101",
                    "content": "<p>0-2 years experience with Playwright and Pytest.</p>",
                },
                {
                    "title": "QA Engineer",
                    "location": {"name": "San Francisco, US"},
                    "absolute_url": "https://boards.greenhouse.io/postman/jobs/102",
                    "content": "<p>US only</p>",
                },
            ]
        },
    )

    with httpx.Client() as client:
        jobs = ATSBoardsSource(client=client).fetch(cfg)

    assert len(jobs) == 1
    assert jobs[0].title == "SDET - Automation Testing"
    assert "Playwright" in jobs[0].raw_description


def test_linkedin_guest_extracts_cards_and_jd(httpx_mock: HTTPXMock) -> None:
    cfg = load_config(PROJECT_ROOT)
    cfg.sources["search_queries"] = ["AI ML Engineer"]
    cfg.sources["portals"]["linkedin_guest"] = {"enabled": True, "location": "India"}
    httpx_mock.add_response(
        url="https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search?keywords=AI+ML+Engineer&location=India&f_E=1%2C2&f_TPR=r604800&start=0",
        text="""
        <ul>
          <li>
            <h3 class="base-search-card__title">Junior AI/ML Engineer</h3>
            <h4 class="base-search-card__subtitle">Sarvam AI</h4>
            <span class="job-search-card__location">Bengaluru, India</span>
            <a class="base-card__full-link" href="https://in.linkedin.com/jobs/view/junior-ai-ml-123456789?trk=public">Apply</a>
            <time datetime="2026-12-07"></time>
          </li>
        </ul>
        """,
    )
    httpx_mock.add_response(
        url="https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/123456789",
        text='<div class="show-more-less-html__markup">Build LLM evaluation pipelines in Python and PyTorch.</div>',
    )

    with httpx.Client() as client:
        jobs = LinkedInGuestSource(client=client, delay_seconds=0.0).fetch(cfg)

    assert len(jobs) == 1
    assert jobs[0].company_or_org == "Sarvam AI"
    assert "LLM evaluation pipelines" in jobs[0].raw_description


def test_govt_html_table_extractor() -> None:
    html = """
    <table>
      <tr>
        <td>1</td>
        <td><a href="/notices/chem_ai_2027.pdf">Project Associate - Chemical Process Simulation & AI</a></td>
        <td>Last Date: 18/01/2027</td>
      </tr>
      <tr>
        <td>2</td>
        <td><a href="/notices/clerk.pdf">Junior Clerk Accounts</a></td>
        <td>Last Date: 10/01/2027</td>
      </tr>
    </table>
    """
    spec = GovtPortalSpec("gil", "GIL Gujarat", "https://gil.gujarat.gov.in/recruitment", "Gandhinagar", fetch_pdfs=False)
    jobs = extract_notices_from_html(html, spec, JobCategory.GUJARAT_GOVT)
    assert len(jobs) == 1
    assert jobs[0].deadline_date == "2027-01-18"
    assert jobs[0].notification_pdf_url == "https://gil.gujarat.gov.in/notices/chem_ai_2027.pdf"


def test_smartrecruiters_and_workday_ats_fetch(httpx_mock: HTTPXMock) -> None:
    cfg = load_config(PROJECT_ROOT)
    cfg.sources["search_queries"] = ["Process Simulation"]
    cfg.sources["portals"]["ats_boards"] = {
        "enabled": True,
        "greenhouse": [],
        "lever": [],
        "ashby": [],
        "smartrecruiters": ["Siemens"],
        "workday": [
            {
                "name": "Honeywell",
                "url": "https://honeywell.wd5.myworkdayjobs.com/wday/cxs/honeywell/Honeywell/jobs",
            }
        ],
    }

    httpx_mock.add_response(
        url="https://api.smartrecruiters.com/v1/companies/Siemens/postings?limit=50",
        json={
            "content": [
                {
                    "id": "sr-1",
                    "name": "QA Automation Engineer",
                    "company": {"name": "Siemens"},
                    "location": {"city": "Pune", "country": "in"},
                    "releasedDate": "2026-12-07T00:00:00Z",
                }
            ]
        },
    )
    httpx_mock.add_response(
        url="https://api.smartrecruiters.com/v1/companies/Siemens/postings/sr-1",
        json={
            "applyUrl": "https://jobs.smartrecruiters.com/Siemens/sr-1",
            "jobAd": {"sections": {"jobDescription": {"text": "<p>Playwright and Pytest automation.</p>"}}},
        },
    )

    httpx_mock.add_response(
        method="POST",
        url="https://honeywell.wd5.myworkdayjobs.com/wday/cxs/honeywell/Honeywell/jobs",
        json={
            "jobPostings": [
                {
                    "title": "Chemical Process Simulation Software Engineer",
                    "locationsText": "Bengaluru, India",
                    "externalPath": "/job/Bengaluru/Chem-Sim_123",
                }
            ]
        },
    )
    httpx_mock.add_response(
        url="https://honeywell.wd5.myworkdayjobs.com/wday/cxs/honeywell/Honeywell/job/Bengaluru/Chem-Sim_123",
        json={"jobPostingInfo": {"jobDescription": "<p>Aspen HYSYS and Python digital twin.</p>"}},
    )

    with httpx.Client() as client:
        jobs = ATSBoardsSource(client=client).fetch(cfg)

    assert len(jobs) == 2
    assert {j.source for j in jobs} == {"smartrecruiters:Siemens", "workday:honeywell"}
    assert any("Aspen HYSYS" in j.raw_description for j in jobs)


def test_major_indian_portals_registered() -> None:
    expected = {
        "naukri",
        "apna",
        "linkedin",
        "foundit",
        "internshala",
        "indeed",
        "hirist",
        "instahyre",
        "cutshort",
        "wellfound",
        "glassdoor",
        "shine",
        "timesjobs",
    }
    assert expected.issubset(set(PORTAL_LOGIN_URLS.keys()))


def test_unstop_full_url_not_doubled(httpx_mock: HTTPXMock) -> None:
    cfg = load_config(PROJECT_ROOT)
    cfg.sources["search_queries"] = ["SDET"]
    cfg.sources["portals"]["aggregators"] = {
        "adzuna": {"enabled": False},
        "remotive": {"enabled": False},
        "arbeitnow": {"enabled": False},
        "unstop": {"enabled": True},
        "himalayas": {"enabled": False},
        "jobicy": {"enabled": False},
        "jsearch_rapidapi": {"enabled": False},
        "serpapi_google_jobs": {"enabled": False},
    }
    httpx_mock.add_response(
        url="https://unstop.com/api/public/opportunity/search-result?opportunity=jobs&searchTerm=SDET&per_page=15",
        json={
            "data": {
                "data": [
                    {
                        "title": "SDET",
                        "seo_url": "https://unstop.com/jobs/sdet-test-123",
                        "organisation": {"name": "TestCorp"},
                        "details": "<p>Playwright</p>",
                    }
                ]
            }
        },
    )
    with httpx.Client() as client:
        jobs = AggregatorsSource(client=client).fetch(cfg)
    assert len(jobs) == 1
    assert jobs[0].apply_url == "https://unstop.com/jobs/sdet-test-123"


def test_govt_filters_out_shortlists_and_javascript_links() -> None:
    html = """
    <table>
      <tr>
        <td><a href="javascript:__doPostBack('ctl00','')">Project Associate - Chemical Process AI</a></td>
        <td>Last Date: 25/01/2027</td>
      </tr>
      <tr>
        <td><a href="/shortlist.pdf">Click here to view list of candidates shortlisted for skill test</a></td>
      </tr>
    </table>
    """
    spec = GovtPortalSpec("ncl", "CSIR-NCL", "https://jobs.ncl.res.in/", "Pune", fetch_pdfs=False)
    jobs = extract_notices_from_html(html, spec, JobCategory.CENTRAL_GOVT)
    assert len(jobs) == 1
    assert jobs[0].apply_url == "https://jobs.ncl.res.in/"
