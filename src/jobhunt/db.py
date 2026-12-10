"""SQLite persistence, cross-portal deduplication, and deadline queries."""

from __future__ import annotations

import json
import sqlite3
from datetime import date, timedelta
from pathlib import Path
from typing import Iterable, Optional

from jobhunt.models import ApplicationStatus, JobPosting, utc_now_iso

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS jobs (
    job_id TEXT PRIMARY KEY,
    content_hash TEXT NOT NULL,
    title TEXT NOT NULL,
    company_or_org TEXT NOT NULL,
    category TEXT NOT NULL,
    role_track TEXT,
    source TEXT NOT NULL,
    alternate_sources TEXT NOT NULL DEFAULT '[]',
    location TEXT NOT NULL,
    experience_min REAL,
    experience_max REAL,
    salary_or_pay TEXT NOT NULL DEFAULT '',
    qualification TEXT NOT NULL DEFAULT '',
    gate_required TEXT NOT NULL DEFAULT 'unknown',
    is_contractual INTEGER NOT NULL DEFAULT 0,
    vacancies INTEGER,
    age_limit INTEGER,
    posted_date TEXT,
    deadline_date TEXT,
    apply_url TEXT NOT NULL,
    notification_pdf_url TEXT NOT NULL DEFAULT '',
    skills TEXT NOT NULL DEFAULT '[]',
    raw_description TEXT NOT NULL DEFAULT '',
    match_score INTEGER,
    eligibility_verdict TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'new',
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    emailed_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_jobs_content_hash ON jobs(content_hash);
CREATE INDEX IF NOT EXISTS idx_jobs_deadline ON jobs(deadline_date);
CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status);
CREATE INDEX IF NOT EXISTS idx_jobs_category ON jobs(category);

CREATE TABLE IF NOT EXISTS fetch_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL,
    fetched_count INTEGER NOT NULL DEFAULT 0,
    new_count INTEGER NOT NULL DEFAULT 0,
    error_message TEXT NOT NULL DEFAULT ''
);
"""


class JobDatabase:
    """Manages SQLite storage and deduplication for collected job postings."""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.db_path)
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(_SCHEMA_SQL)
        cols = {r[1] for r in self._conn.execute("PRAGMA table_info(jobs)").fetchall()}
        if "emailed_at" not in cols:
            self._conn.execute("ALTER TABLE jobs ADD COLUMN emailed_at TEXT")
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> "JobDatabase":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def upsert_job(self, job: JobPosting) -> tuple[str, bool]:
        """Insert a new job or merge with an existing cross-portal duplicate.

        Returns (canonical_job_id, is_new).
        """
        existing = self._conn.execute(
            """
            SELECT * FROM jobs
            WHERE job_id = ? OR content_hash = ? OR apply_url = ?
            LIMIT 1
            """,
            (job.job_id, job.content_hash, job.apply_url),
        ).fetchone()

        now = utc_now_iso()
        if existing is None:
            self._conn.execute(
                """
                INSERT INTO jobs (
                    job_id, content_hash, title, company_or_org, category, role_track,
                    source, alternate_sources, location, experience_min, experience_max,
                    salary_or_pay, qualification, gate_required, is_contractual,
                    vacancies, age_limit, posted_date, deadline_date, apply_url,
                    notification_pdf_url, skills, raw_description, match_score,
                    eligibility_verdict, status, first_seen_at, last_seen_at
                ) VALUES (
                    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
                )
                """,
                (
                    job.job_id,
                    job.content_hash,
                    job.title,
                    job.company_or_org,
                    str(job.category),
                    str(job.role_track) if job.role_track else None,
                    job.source,
                    json.dumps(job.alternate_sources),
                    job.location,
                    job.experience_min,
                    job.experience_max,
                    job.salary_or_pay,
                    job.qualification,
                    job.gate_required,
                    1 if job.is_contractual else 0,
                    job.vacancies,
                    job.age_limit,
                    job.posted_date,
                    job.deadline_date,
                    job.apply_url,
                    job.notification_pdf_url,
                    json.dumps(job.skills),
                    job.raw_description,
                    job.match_score,
                    job.eligibility_verdict,
                    str(job.status),
                    job.first_seen_at or now,
                    now,
                ),
            )
            self._conn.commit()
            return job.job_id, True

        merged_sources = list(dict.fromkeys([
            *json.loads(existing["alternate_sources"] or "[]"),
            job.source,
            *job.alternate_sources,
        ]))
        merged_skills = list(dict.fromkeys([
            *json.loads(existing["skills"] or "[]"),
            *job.skills,
        ]))
        best_desc = (
            job.raw_description
            if len(job.raw_description) > len(existing["raw_description"] or "")
            else existing["raw_description"]
        )
        self._conn.execute(
            """
            UPDATE jobs SET
                alternate_sources = ?,
                skills = ?,
                raw_description = ?,
                salary_or_pay = COALESCE(NULLIF(?, ''), salary_or_pay),
                qualification = COALESCE(NULLIF(?, ''), qualification),
                gate_required = CASE WHEN gate_required = 'unknown' AND ? != 'unknown' THEN ? ELSE gate_required END,
                deadline_date = COALESCE(deadline_date, ?),
                notification_pdf_url = COALESCE(NULLIF(notification_pdf_url, ''), ?),
                vacancies = COALESCE(vacancies, ?),
                age_limit = COALESCE(age_limit, ?),
                last_seen_at = ?
            WHERE job_id = ?
            """,
            (
                json.dumps(merged_sources),
                json.dumps(merged_skills),
                best_desc,
                job.salary_or_pay,
                job.qualification,
                job.gate_required,
                job.gate_required,
                job.deadline_date,
                job.notification_pdf_url,
                job.vacancies,
                job.age_limit,
                now,
                existing["job_id"],
            ),
        )
        self._conn.commit()
        return existing["job_id"], False

    def upsert_many(self, jobs: Iterable[JobPosting]) -> tuple[int, int]:
        """Upsert multiple jobs and return (total_processed, newly_inserted)."""
        total = 0
        inserted = 0
        for job in jobs:
            total += 1
            _, is_new = self.upsert_job(job)
            if is_new:
                inserted += 1
        return total, inserted

    def record_fetch_run(
        self,
        source: str,
        status: str,
        fetched_count: int = 0,
        new_count: int = 0,
        error_message: str = "",
        started_at: Optional[str] = None,
    ) -> None:
        now = utc_now_iso()
        self._conn.execute(
            """
            INSERT INTO fetch_runs (source, started_at, finished_at, status, fetched_count, new_count, error_message)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (source, started_at or now, now, status, fetched_count, new_count, error_message),
        )
        self._conn.commit()

    def query_jobs(
        self,
        category: Optional[str] = None,
        role_track: Optional[str] = None,
        status: Optional[str] = None,
        min_score: Optional[int] = None,
        since_iso: Optional[str] = None,
        only_unemailed: bool = False,
        limit: int = 200,
    ) -> list[JobPosting]:
        clauses: list[str] = []
        params: list[object] = []
        if category:
            clauses.append("category = ?")
            params.append(category)
        if role_track:
            clauses.append("role_track = ?")
            params.append(role_track)
        if status:
            clauses.append("status = ?")
            params.append(status)
        if min_score is not None:
            clauses.append("match_score >= ?")
            params.append(min_score)
        if since_iso:
            clauses.append("first_seen_at >= ?")
            params.append(since_iso)
        if only_unemailed:
            clauses.append("emailed_at IS NULL")

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"""
            SELECT * FROM jobs
            {where_sql}
            ORDER BY COALESCE(match_score, -1) DESC, first_seen_at DESC
            LIMIT ?
        """
        params.append(limit)
        rows = self._conn.execute(sql, params).fetchall()
        return [self._row_to_model(r) for r in rows]

    def get_job(self, job_id: str) -> Optional[JobPosting]:
        row = self._conn.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
        return self._row_to_model(row) if row else None

    def get_upcoming_deadlines(
        self,
        days_ahead: int = 7,
        today: Optional[date] = None,
        govt_only: bool = False,
    ) -> list[JobPosting]:
        """Return non-closed jobs whose deadline falls between today and today + days_ahead."""
        ref = today or date.today()
        end = ref + timedelta(days=days_ahead)
        govt_clause = (
            "AND category IN ('central_govt', 'gujarat_govt', 'psu')"
            if govt_only
            else ""
        )
        rows = self._conn.execute(
            f"""
            SELECT * FROM jobs
            WHERE deadline_date IS NOT NULL
              AND deadline_date >= ?
              AND deadline_date <= ?
              AND status NOT IN ('applied', 'rejected', 'closed')
              {govt_clause}
            ORDER BY deadline_date ASC
            """,
            (ref.isoformat(), end.isoformat()),
        ).fetchall()
        return [self._row_to_model(r) for r in rows]

    def update_status(self, job_id: str, status: ApplicationStatus | str) -> bool:
        cur = self._conn.execute(
            "UPDATE jobs SET status = ?, last_seen_at = ? WHERE job_id = ?",
            (str(status), utc_now_iso(), job_id),
        )
        self._conn.commit()
        return cur.rowcount > 0

    def update_score(self, job_id: str, match_score: int, eligibility_verdict: str = "") -> bool:
        cur = self._conn.execute(
            "UPDATE jobs SET match_score = ?, eligibility_verdict = ? WHERE job_id = ?",
            (match_score, eligibility_verdict, job_id),
        )
        self._conn.commit()
        return cur.rowcount > 0

    def mark_emailed(self, job_ids: Iterable[str]) -> int:
        """Record emailed_at timestamp so sent jobs are not repeated in future daily emails."""
        ids = list(job_ids)
        if not ids:
            return 0
        now = utc_now_iso()
        placeholders = ",".join("?" for _ in ids)
        cur = self._conn.execute(
            f"UPDATE jobs SET emailed_at = ? WHERE job_id IN ({placeholders})",
            [now, *ids],
        )
        self._conn.commit()
        return cur.rowcount

    def stats(self) -> dict[str, int]:
        total = self._conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
        by_cat = {
            row["category"]: row["cnt"]
            for row in self._conn.execute("SELECT category, COUNT(*) AS cnt FROM jobs GROUP BY category")
        }
        return {"total": total, **by_cat}

    @staticmethod
    def _row_to_model(row: sqlite3.Row) -> JobPosting:
        return JobPosting(
            job_id=row["job_id"],
            content_hash=row["content_hash"],
            title=row["title"],
            company_or_org=row["company_or_org"],
            category=row["category"],
            role_track=row["role_track"],
            source=row["source"],
            alternate_sources=json.loads(row["alternate_sources"] or "[]"),
            location=row["location"],
            experience_min=row["experience_min"],
            experience_max=row["experience_max"],
            salary_or_pay=row["salary_or_pay"],
            qualification=row["qualification"],
            gate_required=row["gate_required"],
            is_contractual=bool(row["is_contractual"]),
            vacancies=row["vacancies"],
            age_limit=row["age_limit"],
            posted_date=row["posted_date"],
            deadline_date=row["deadline_date"],
            apply_url=row["apply_url"],
            notification_pdf_url=row["notification_pdf_url"],
            skills=json.loads(row["skills"] or "[]"),
            raw_description=row["raw_description"],
            match_score=row["match_score"],
            eligibility_verdict=row["eligibility_verdict"],
            status=row["status"],
            first_seen_at=row["first_seen_at"],
            last_seen_at=row["last_seen_at"],
        )
