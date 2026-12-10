"""Optional Notion database sync via Notion REST API."""

from __future__ import annotations

import logging
import os
from typing import Optional

import httpx

from jobhunt.models import JobPosting

logger = logging.getLogger("jobhunt.sync.notion")


def sync_jobs_to_notion(
    jobs: list[JobPosting],
    token: Optional[str] = None,
    database_id: Optional[str] = None,
    client: Optional[httpx.Client] = None,
) -> int:
    """Create Notion database pages for newly matched jobs when configured."""
    api_token = (token or os.getenv("NOTION_TOKEN", "")).strip()
    db_id = (database_id or os.getenv("NOTION_DATABASE_ID", "")).strip()
    if not (api_token and db_id):
        return 0

    headers = {
        "Authorization": f"Bearer {api_token}",
        "Notion-Version": "2022-06-28",
        "Content-Type": "application/json",
    }
    own_client = client is None
    http = client or httpx.Client(timeout=15.0)
    synced = 0
    try:
        for job in jobs[:30]:
            payload = {
                "parent": {"database_id": db_id},
                "properties": {
                    "Name": {"title": [{"text": {"content": f"{job.title} — {job.company_or_org}"[:180]}}]},
                    "Apply URL": {"url": job.apply_url},
                    "Category": {"select": {"name": str(job.category)}},
                    "Track": {"select": {"name": str(job.role_track or "other")}},
                    "Status": {"select": {"name": str(job.status)}},
                },
            }
            resp = http.post("https://api.notion.com/v1/pages", headers=headers, json=payload)
            if resp.status_code in (200, 201):
                synced += 1
        return synced
    finally:
        if own_client:
            http.close()
