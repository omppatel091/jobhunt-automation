"""Gujarat Government (OJAS, GPSC, GSSSB, GIL, BISAG-N) & State Chemical/Energy PSU connectors."""

from __future__ import annotations

from jobhunt.config import AppConfig
from jobhunt.models import JobCategory, JobPosting
from jobhunt.sources.base import BaseSource
from jobhunt.sources.govt_common import GovtPortalSpec, fetch_specs

_DEFAULT_GUJARAT_SPECS = [
    GovtPortalSpec("ojas", "OJAS Gujarat", "https://ojas.gujarat.gov.in/AdvtList.aspx?type=lbnCurrentAdvertisement", "Gujarat"),
    GovtPortalSpec("gpsc", "GPSC Gujarat", "https://gpsc.gujarat.gov.in/", "Gujarat"),
    GovtPortalSpec("gsssb", "GSSSB Gujarat", "https://gsssb.gujarat.gov.in/", "Gujarat"),
    GovtPortalSpec("gil", "Gujarat Informatics Ltd (GIL)", "https://gil.gujarat.gov.in/", "Gandhinagar, Gujarat"),
    GovtPortalSpec("bisag_n", "BISAG-N", "https://bisag-n.gov.in/", "Gandhinagar, Gujarat"),
    GovtPortalSpec("gsfc", "GSFC Ltd", "https://www.gsfclimited.com/", "Vadodara, Gujarat"),
    GovtPortalSpec("gnfc", "GNFC Ltd", "https://www.gnfc.in/career/", "Bharuch, Gujarat"),
    GovtPortalSpec("gacl", "GACL Ltd", "https://www.gacl.com/career/", "Vadodara / Dahej, Gujarat"),
    GovtPortalSpec("guvnl", "GUVNL Gujarat", "https://www.guvnl.com/", "Gujarat"),
    GovtPortalSpec("freejobalert_gujarat", "Gujarat Govt Aggregator", "https://www.freejobalert.com/gujarat-government-jobs/", "Gujarat", fetch_pdfs=False),
]


class GujaratGovtSource(BaseSource):
    """Fetches Gujarat state government, GIL, BISAG-N, and Gujarat PSU notices."""

    name = "gujarat_govt"
    category = JobCategory.GUJARAT_GOVT

    def fetch(self, cfg: AppConfig) -> list[JobPosting]:
        section = cfg.sources.get("portals", {}).get("gujarat_govt", {})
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
            for s in _DEFAULT_GUJARAT_SPECS
            if s.source_id in url_overrides or not url_overrides
        ]
        client = self._get_client()
        should_close = self._external_client is None
        try:
            return fetch_specs(specs, JobCategory.GUJARAT_GOVT, client)
        finally:
            if should_close:
                client.close()
