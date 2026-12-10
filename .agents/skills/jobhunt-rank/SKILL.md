---
name: jobhunt-rank
description: Triage and rank collected job postings in JobHunt SQLite by profile fit, Gujarat priority, and direct ATS authenticity. Use when the user asks to shortlist, rank, or pick the best jobs to apply for today.
---

# JobHunt Rank & Shortlist

Triage matches from SQLite (`data/jobhunt.db`) without loading huge raw files into context.

## Steps
1. Run the shortlist CLI first:
   - Overall top matches (Gujarat prioritized): `python -m jobhunt shortlist --top 20`
   - Optional filters: `--track qa_sdet|ai_ml|chem_software`, `--gujarat-only`, or `--status new|shortlisted`.
2. For the strongest candidates, inspect sanitized job descriptions and skill gaps:
   `python -m jobhunt inspect <job_id>`
3. Summarize top 5–10 recommendations grouped cleanly with:
   - Role & Company + Location (highlight Gujarat hubs first)
   - Track & Match Score + matched/missing skills from [config/profile.yaml](../../config/profile.yaml)
   - Direct source (`freehire:*`, `tinyfish:*`, `greenhouse:*`, `gujarat_govt`, `psu`, etc.) and any integrity warnings from `security.py`
   - Direct Apply URL
4. Ask which `job_id` the user wants to research (`jobhunt-research`), prep for interviews (`jobhunt-interview`), or mark as `shortlisted` / `applied` via `python -m jobhunt status <job_id> shortlisted`.
