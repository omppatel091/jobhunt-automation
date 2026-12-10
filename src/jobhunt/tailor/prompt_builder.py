"""Baseline profile fit scoring and tailored resume/cover-letter packet generator."""

from __future__ import annotations

from pathlib import Path

from jobhunt.config import AppConfig
from jobhunt.models import JobPosting, RoleTrack

_TRACK_VALUE_PROPS = {
    RoleTrack.QA_SDET: "automated testing, API validation, and reliable CI/CD quality pipelines",
    RoleTrack.AI_ML: "machine learning engineering, LLM/RAG workflows, and data-driven modeling",
    RoleTrack.CHEM_SOFTWARE: (
        "bridging Chemical Engineering fundamentals with Python/simulation software and process automation"
    ),
}


def score_job_against_profile(job: JobPosting, cfg: AppConfig) -> tuple[int, str, list[str], list[str]]:
    """Compute a deterministic 0-100 baseline fit score plus matched/missing skill lists."""
    profile = cfg.profile
    track_key = str(job.role_track) if job.role_track else ""
    track_skills = [s.lower() for s in profile.get("skills", {}).get(track_key, [])]
    text_l = f"{job.title} {job.raw_description} {' '.join(job.skills)}".lower()

    matched: list[str] = []
    missing: list[str] = []
    for skill in profile.get("skills", {}).get(track_key, []):
        tokens = [t.strip().lower() for t in skill.replace("/", " ").split() if len(t.strip()) > 1]
        if any(tok in text_l for tok in tokens):
            matched.append(skill)
        else:
            missing.append(skill)

    score = 45
    if track_skills:
        score += int(35 * (len(matched) / len(track_skills)))

    gujarat_locs = ("ahmedabad", "gandhinagar", "vadodara", "baroda", "bharuch", "surat", "ankleshwar", "halol", "dahej", "vapi", "hazira", "jamnagar", "bhavnagar", "rajkot", "gujarat")
    loc_l = (job.location or "").lower()
    pref_locs = [loc.lower() for loc in profile.get("candidate", {}).get("preferred_locations", [])]
    if any(gl in loc_l for gl in gujarat_locs):
        score += 15
    elif any(loc in loc_l for loc in pref_locs):
        score += 8

    if job.experience_min is None or job.experience_min <= 1.0:
        score += 10
    elif job.experience_min <= 3.0:
        score += 5

    score = max(0, min(100, score))

    gate_cfg = profile.get("gate", {})
    if job.gate_required.startswith("gate_") and not gate_cfg.get("appeared", False):
        verdict = f"Check GATE ({job.gate_required.upper()})"
    elif job.is_contractual:
        verdict = "Eligible (Contractual)"
    else:
        verdict = "Eligible"

    return score, verdict, matched, missing


def generate_tailored_package(job: JobPosting, cfg: AppConfig) -> Path:
    """Write resume notes, cover letter draft, and AI tailoring prompt for a shortlisted job."""
    out_dir = cfg.tailored_dir / job.job_id
    out_dir.mkdir(parents=True, exist_ok=True)

    score, verdict, matched, missing = score_job_against_profile(job, cfg)
    candidate = cfg.profile.get("candidate", {})
    degrees = ", ".join(cfg.profile.get("education", {}).get("degrees", []))
    master_resume = (
        cfg.master_resume_path.read_text(encoding="utf-8")
        if cfg.master_resume_path.exists()
        else ""
    )
    cl_template = (
        cfg.cover_letter_base_path.read_text(encoding="utf-8")
        if cfg.cover_letter_base_path.exists()
        else ""
    )

    track_prop = _TRACK_VALUE_PROPS.get(
        job.role_track,  # type: ignore[arg-type]
        "software quality, applied AI, and interdisciplinary engineering execution",
    )
    matched_str = ", ".join(matched) if matched else "Python, engineering problem-solving, and automation"
    alignment_para = (
        f"In particular, my background aligns closely with {job.title} requirements around {matched_str}. "
        "My combined foundation in Chemical Engineering (Diploma, 2022) and Information Technology (B.E., 2025) "
        "enables me to work effectively across both software automation/AI systems and industrial/process domains."
    )

    cover_letter = (
        cl_template.replace("{{company}}", job.company_or_org)
        .replace("{{title}}", job.title)
        .replace("{{role_track}}", str(job.role_track or "Technical"))
        .replace("{{degrees}}", degrees or "B.E. Information Technology & Diploma Chemical Engineering")
        .replace("{{matched_skills}}", matched_str)
        .replace("{{track_value_proposition}}", track_prop)
        .replace("{{custom_alignment_paragraph}}", alignment_para)
        .replace("{{candidate_name}}", candidate.get("name", "Candidate"))
        .replace("{{candidate_email}}", candidate.get("email", ""))
    )

    resume_notes = "\n".join([
        f"# Resume Tailoring Notes — {job.title} @ {job.company_or_org}",
        "",
        f"- **Job ID**: `{job.job_id}`",
        f"- **Track**: `{job.role_track}`",
        f"- **Baseline Fit Score**: `{score}/100` ({verdict})",
        f"- **Apply URL**: {job.apply_url}",
        "",
        "## Matched Keywords (Highlight Prominently)",
        *(f"- {s}" for s in (matched or ["Add core track keywords from JD"])),
        "",
        "## Gap / Keywords to Verify or Study",
        *(f"- {s}" for s in (missing or ["No major keyword gaps detected from profile skill list"])),
        "",
        "## JD Excerpt",
        job.raw_description[:2500] or "(No JD body extracted)",
        "",
    ])

    ai_prompt = "\n".join([
        f"# AI Resume & Cover Letter Tailoring Prompt ({job.job_id})",
        "",
        "Tailor ONLY existing facts/projects from the Master Resume below (do not invent experience):",
        "",
        f"## Target Role\n- Title: {job.title}\n- Org: {job.company_or_org}\n- Track: {job.role_track}\n",
        f"## Job Description\n{job.raw_description[:4000]}\n",
        f"## Master Resume\n{master_resume}\n",
    ])

    (out_dir / "cover_letter.md").write_text(cover_letter, encoding="utf-8")
    (out_dir / "resume_notes.md").write_text(resume_notes, encoding="utf-8")
    (out_dir / "ai_prompt.md").write_text(ai_prompt, encoding="utf-8")
    return out_dir
