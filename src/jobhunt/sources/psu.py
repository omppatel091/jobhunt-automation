"""Central PSU (Chemical, Energy, Defence, and Railway IT) connectors."""

from __future__ import annotations

from jobhunt.config import AppConfig
from jobhunt.models import JobCategory, JobPosting
from jobhunt.sources.base import BaseSource
from jobhunt.sources.govt_common import GovtPortalSpec, fetch_specs

_DEFAULT_PSU_SPECS = [
    GovtPortalSpec("ongc", "ONGC", "https://ongcindia.com/web/eng/career", "India"),
    GovtPortalSpec("iocl", "Indian Oil (IOCL)", "https://iocl.com/latest-job-opening", "India"),
    GovtPortalSpec("bpcl", "BPCL", "https://www.bharatpetroleum.in/careers/current-openings.aspx", "India"),
    GovtPortalSpec("hpcl", "HPCL", "https://jobs.hpcl.co.in/Recruit_New/", "India"),
    GovtPortalSpec("gail", "GAIL India", "https://gailonline.com/CRApplyingGail.html", "India"),
    GovtPortalSpec("eil", "Engineers India Ltd (EIL)", "https://recruitment.eil.co.in/", "India"),
    GovtPortalSpec("cris", "CRIS (Railway IT)", "https://cris.org.in/career", "India"),
    GovtPortalSpec("bel", "Bharat Electronics (BEL)", "https://bel-india.in/careers/", "India"),
    GovtPortalSpec("hal", "HAL", "https://hal-india.co.in/careers", "India"),
    GovtPortalSpec("ntpc", "NTPC", "https://careers.ntpc.co.in/", "India"),
    GovtPortalSpec("freejobalert_psu", "PSU Jobs Aggregator", "https://www.freejobalert.com/psu-jobs/", "India", fetch_pdfs=False),
]


class PSUSource(BaseSource):
    """Fetches Central PSU career circulars across Chemical, Energy, and IT domains."""

    name = "psu"
    category = JobCategory.PSU

    def fetch(self, cfg: AppConfig) -> list[JobPosting]:
        section = cfg.sources.get("portals", {}).get("psu", {})
        if not section.get("enabled", True):
            return []

        url_overrides = section.get("sources", {})
        specs = [
            GovtPortalSpec(
                source_id=s.source_id,
                org_name=s.org_name,
                url=url_overrides.get(s.source_id, s.url),
                location=s.location,
                fetch_pdfs=s.fetch_pdfs,
            )
            for s in _DEFAULT_PSU_SPECS
            if s.source_id in url_overrides or not url_overrides
        ]
        client = self._get_client()
        should_close = self._external_client is None
        try:
            return fetch_specs(specs, JobCategory.PSU, client)
        finally:
            if should_close:
                client.close()
