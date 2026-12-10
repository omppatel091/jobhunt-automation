---
name: jobhunt-interview
description: Prepare role-specific and company-specific interview coaching (QA/SDET, AI/ML, Chemical+Software) for a tracked JobHunt application. Use when the user asks to prepare for an interview, practice mock questions, or study for an OA/technical round.
---

# JobHunt Interview Prep & Mock Coaching

Deliver stage-specific preparation calibrated strictly to the user's background (Diploma in Chemical Engineering 2022 + B.E. Information Technology 2025) and the actual posting.

## Steps
1. Identify the application (`job_id` or company search via `python -m jobhunt shortlist --status exam_interview` or `--status applied`) and inspect it with `python -m jobhunt inspect <job_id>`.
2. If `output/applications/<job_id>/company_research.md` does not exist yet, run `jobhunt-research` first so questions reflect the company's real products and engineering stack.
3. Build a focused prep pack in `output/applications/<job_id>/interview_prep.md`:
   - **Matched Strengths & Gaps**: concrete talking points tying real Diploma Chem + B.E. IT skills to the JD (never invent unverified experience).
   - **Track-Specific Technical Topics**:
     - `qa_sdet`: Playwright/Selenium, Pytest, API testing, CI/CD, flaky-test isolation, test strategy.
     - `ai_ml`: Python/PyTorch, RAG/LLM evaluation, SQL/vector pipelines, model debugging & latency/accuracy trade-offs.
     - `chem_software`: Python + process simulation/Aspen/HYSYS/DWSIM, SCADA/PLC telemetry, mass/energy balance validation, scientific QA.
   - **Behavioral / STAR Prompts**: tailored questions on handling tight deadlines, debugging production/lab issues, and cross-domain Chemical + IT problem solving.
   - **Questions to Ask the Interviewer**: 3–5 sharp technical/team questions derived from company research.
4. Offer a live interactive mock round (one question at a time with structured feedback).
