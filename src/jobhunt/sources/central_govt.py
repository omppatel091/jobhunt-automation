"""Central Government IT, AI/ML, QA, R&D (ISRO/DRDO/CSIR/NIC/CDAC) connectors."""

from __future__ import annotations

from jobhunt.config import AppConfig
from jobhunt.models import JobCategory, JobPosting
from jobhunt.sources.base import BaseSource
from jobhunt.sources.govt_common import GovtPortalSpec, fetch_specs

_DEFAULT_CENTRAL_SPECS = [
    GovtPortalSpec("ncs", "National Career Service (NCS)", "https://www.ncs.gov.in/", "India"),
    GovtPortalSpec("cdac", "C-DAC", "https://www.cdac.in/index.aspx?id=ca_current_openings", "India"),
    GovtPortalSpec("nic", "National Informatics Centre (NIC)", "https://www.nic.in/recruitment/", "India"),
    GovtPortalSpec("nielit", "NIELIT", "https://www.nielit.gov.in/recruitments", "India"),
    GovtPortalSpec("isro", "ISRO", "https://www.isro.gov.in/Careers.html", "India"),
    GovtPortalSpec("drdo_rac", "DRDO RAC", "https://rac.gov.in/", "India"),
    GovtPortalSpec("csir_csmcri", "CSIR-CSMCRI Bhavnagar", "https://www.csmcri.res.in/jobs", "Bhavnagar, Gujarat"),
    GovtPortalSpec("csir_ncl", "CSIR-NCL Pune", "https://jobs.ncl.res.in/", "Pune, Maharashtra"),
    GovtPortalSpec("freejobalert_central", "Central Govt Aggregator", "https://www.freejobalert.com/government-jobs/", "India", fetch_pdfs=False),
    GovtPortalSpec("indgovtjobs", "IndGovtJobs", "https://www.indgovtjobs.in/", "India", fetch_pdfs=False),
    GovtPortalSpec("sarkariresult", "SarkariResult", "https://www.sarkariresult.com/latestjob.php", "India", fetch_pdfs=False),
]


class CentralGovtSource(BaseSource):
    """Fetches Central Government technical, R&D, CSIR, and IT recruitment notices."""

    name = "central_govt"
    category = JobCategory.CENTRAL_GOVT

    def fetch(self, cfg: AppConfig) -> list[JobPosting]:
        section = cfg.sources.get("portals", {}).get("central_govt", {})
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
            for s in _DEFAULT_CENTRAL_SPECS
            if s.source_id in url_overrides or not url_overrides
        ]
        client = self._get_client()
        should_close = self._external_client is None
        try:
            return fetch_specs(specs, JobCategory.CENTRAL_GOVT, client)
        finally:
            if should_close:
                client.close()
