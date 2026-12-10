---
name: jobhunt-outcome
description: Record job application milestones (applied, exam/interview, rejected, closed), track follow-ups, and maintain per-application notes. Use when the user reports applying to a job, getting an interview/offer/rejection, or wants to review quiet applications.
---

# JobHunt Application Outcome & Follow-Up Tracker

Keep `data/jobhunt.db` and `output/applications/` in sync so daily digests and interview prep always reflect real progress.

## Steps
1. Check existing tracked jobs if needed:
   - `python -m jobhunt shortlist --status applied --top 30`
   - `python -m jobhunt shortlist --status exam_interview --top 30`
2. Update status cleanly in SQLite using `ApplicationStatus` (`new`, `shortlisted`, `applied`, `exam_interview`, `rejected`, `closed`):
   `python -m jobhunt status <job_id> <new_status>`
3. Append a dated entry to `output/applications/<job_id>/outcome.md` recording:
   - Date, stage, channel/portal applied through, contact/recruiter if known, feedback or assessment details, and next follow-up target date (+10 days for silent `applied` roles).
4. If updating to `applied` and the user wants a follow-up reminder, offer to use `/schedule` cleanly rather than letting quiet applications slip.
