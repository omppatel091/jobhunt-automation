"""PDF circular parser for Central Govt, Gujarat Govt, and PSU notifications."""

from __future__ import annotations

import io
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Optional

from pypdf import PdfReader

_DATE_PATTERNS = [
    # DD/MM/YYYY or DD-MM-YYYY or DD.MM.YYYY
    (re.compile(r"\b(\d{1,2})[/\-.](\d{1,2})[/\-.](20\d{2})\b"), "dmy"),
    # YYYY-MM-DD
    (re.compile(r"\b(20\d{2})-(\d{2})-(\d{2})\b"), "ymd"),
    # 15 January 2027 / 15 Jan 2027
    (
        re.compile(
            r"\b(\d{1,2})\s+(January|February|March|April|May|June|July|August|September|October|November|December|"
            r"Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*,?\s+(20\d{2})\b",
            re.IGNORECASE,
        ),
        "dmony",
    ),
]

_DEADLINE_CONTEXT_RE = re.compile(
    r"(?:last\s+date|closing\s+date|apply\s+before|deadline|submission\s+of\s+online\s+application|on\s+or\s+before)"
    r"[^\n]{0,80}",
    re.IGNORECASE,
)
_AGE_RE = re.compile(
    r"(?:upper\s+age\s+limit|maximum\s+age|max\.?\s*age|age\s+limit)[^0-9]{0,25}(\d{2})\s*(?:years?|yrs?)",
    re.IGNORECASE,
)
_VACANCY_RE = re.compile(
    r"(?:total\s+vacancies|no\.?\s*of\s*posts?|vacancies|total\s+posts?)[^0-9]{0,20}(\d{1,4})",
    re.IGNORECASE,
)
_CONTRACT_RE = re.compile(
    r"\b(contractual|on\s+contract|fixed\s+term|purely\s+temporary|project\s+associate|outsourced)\b",
    re.IGNORECASE,
)


@dataclass(slots=True)
class ParsedCircularMetadata:
    deadline_date: Optional[str] = None
    gate_required: str = "unknown"
    age_limit: Optional[int] = None
    vacancies: Optional[int] = None
    qualification: str = ""
    is_contractual: bool = False
    raw_text: str = ""


def parse_date_to_iso(text: str) -> Optional[str]:
    """Extract the first valid date string and return ISO YYYY-MM-DD."""
    for regex, kind in _DATE_PATTERNS:
        m = regex.search(text)
        if not m:
            continue
        try:
            if kind == "dmy":
                d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
                return datetime(y, mo, d).date().isoformat()
            if kind == "ymd":
                y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
                return datetime(y, mo, d).date().isoformat()
            if kind == "dmony":
                day = int(m.group(1))
                mon_str = m.group(2)[:3].title()
                if mon_str == "Sep" and m.group(2).lower().startswith("sept"):
                    mon_str = "Sep"
                year = int(m.group(3))
                return datetime.strptime(f"{day} {mon_str} {year}", "%d %b %Y").date().isoformat()
        except ValueError:
            continue
    return None


def detect_gate_requirement(text: str) -> str:
    """Detect whether a notification requires GATE CH, CS, DA, or is Non-GATE."""
    lower = text.lower()
    if "without gate" in lower or "non-gate" in lower or "no gate" in lower:
        return "none"
    if "gate" not in lower:
        return "none" if "written test" in lower or "cbt" in lower else "unknown"
    if re.search(r"\bgate\b[^.\n]{0,40}\b(ch|chemical)\b", lower):
        return "gate_ch"
    if re.search(r"\bgate\b[^.\n]{0,40}\b(da|data science)\b", lower):
        return "gate_da"
    if re.search(r"\bgate\b[^.\n]{0,40}\b(cs|computer science|it)\b", lower):
        return "gate_cs"
    return "gate_any"


def extract_circular_metadata(text: str) -> ParsedCircularMetadata:
    """Parse deadline, GATE status, age limit, vacancies, and contract flag from notice text."""
    deadline: Optional[str] = None
    for ctx_match in _DEADLINE_CONTEXT_RE.finditer(text):
        deadline = parse_date_to_iso(ctx_match.group(0))
        if deadline:
            break
    if not deadline:
        deadline = parse_date_to_iso(text)

    age_match = _AGE_RE.search(text)
    vac_match = _VACANCY_RE.search(text)

    qual_hits = [
        label
        for pattern, label in [
            (r"\bDiploma\s+(?:in\s+)?Chemical\b", "Diploma Chemical"),
            (r"\bDiploma\s+(?:in\s+)?(?:Computer|IT)\b", "Diploma CS/IT"),
            (r"\bB\.?\s*E\.?\s*/?\s*B\.?\s*Tech\b", "B.E./B.Tech"),
            (r"\bChemical\s+Engineering\b", "Chemical Engineering"),
            (r"\bComputer\s+Science\b", "Computer Science"),
            (r"\bInformation\s+Technology\b", "Information Technology"),
            (r"\bMCA\b", "MCA"),
            (r"\bM\.?\s*Tech\b", "M.Tech"),
            (r"\bM\.?\s*Sc\b", "M.Sc"),
        ]
        if re.search(pattern, text, re.IGNORECASE)
    ]

    return ParsedCircularMetadata(
        deadline_date=deadline,
        gate_required=detect_gate_requirement(text),
        age_limit=int(age_match.group(1)) if age_match else None,
        vacancies=int(vac_match.group(1)) if vac_match else None,
        qualification=", ".join(qual_hits),
        is_contractual=bool(_CONTRACT_RE.search(text)),
        raw_text=text,
    )


def extract_pdf_bytes_metadata(pdf_bytes: bytes, max_pages: int = 8) -> ParsedCircularMetadata:
    """Extract text from PDF bytes and parse Govt/PSU circular metadata."""
    reader = PdfReader(io.BytesIO(pdf_bytes))
    chunks: list[str] = []
    for page in reader.pages[:max_pages]:
        chunks.append(page.extract_text() or "")
    return extract_circular_metadata("\n".join(chunks))
