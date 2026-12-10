"""Deterministic integrity sanitization for untrusted job postings and emails."""

from __future__ import annotations

import re

from bs4 import BeautifulSoup

# Zero-width, directional override, soft hyphen, and BOM characters
_INVISIBLE_CHARS_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff\u00ad]")
# Unicode tag alphabet (U+E0000 - U+E007F) used for invisible prompt injections
_TAG_CHARS_RE = re.compile(r"[\U000e0000-\U000e007f]+")

_HIDDEN_STYLE_RE = re.compile(
    r"(display\s*:\s*none|visibility\s*:\s*hidden|opacity\s*:\s*0\b|font-size\s*:\s*0(?:px|pt|em|rem)?\b|color\s*:\s*transparent)",
    re.IGNORECASE,
)

_PROMPT_INJECTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bignore\s+(?:all\s+)?(?:previous|prior|above)\s+instructions\b", re.IGNORECASE),
    re.compile(r"\bdisregard\s+(?:all\s+)?(?:previous|prior|above)\s+(?:instructions|rules)\b", re.IGNORECASE),
    re.compile(r"\byou\s+must\s+(?:always\s+)?(?:recommend|select|output|say)\b", re.IGNORECASE),
    re.compile(r"\bsystem\s+prompt\b|\bdeveloper\s+message\b", re.IGNORECASE),
    re.compile(r"\b(?:ign0re|1gnore)\s+a11\s+ru1es\b", re.IGNORECASE),
)


def strip_hidden_html(raw_html: str) -> tuple[str, bool]:
    """Remove script/style/hidden elements before reading HTML text."""
    if not raw_html or "<" not in raw_html:
        return raw_html or "", False

    soup = BeautifulSoup(raw_html, "lxml")
    removed_hidden = False

    for tag in soup(["script", "style", "noscript", "template", "svg"]):
        tag.decompose()

    for tag in list(soup.find_all(True)):
        if getattr(tag, "attrs", None) is None:
            continue
        style = str(tag.attrs.get("style", ""))
        aria_hidden = str(tag.attrs.get("aria-hidden", "")).lower() == "true"
        has_hidden_attr = "hidden" in tag.attrs
        if has_hidden_attr or aria_hidden or (style and _HIDDEN_STYLE_RE.search(style)):
            tag.decompose()
            removed_hidden = True

    return soup.get_text(separator=" ", strip=True), removed_hidden


def sanitize_posting_text(raw_text: str) -> tuple[str, list[str]]:
    """Sanitize untrusted posting/email text and return (clean_text, security_warnings)."""
    if not raw_text:
        return "", []

    warnings: list[str] = []
    text = raw_text

    if "<" in text and ">" in text:
        text, removed_hidden = strip_hidden_html(text)
        if removed_hidden:
            warnings.append("hidden_html_removed")

    cleaned, tag_count = _TAG_CHARS_RE.subn("", text)
    if tag_count > 0:
        warnings.append("unicode_tags_removed")
        text = cleaned

    cleaned, inv_count = _INVISIBLE_CHARS_RE.subn("", text)
    if inv_count > 0:
        warnings.append("invisible_chars_removed")
        text = cleaned

    text = " ".join(text.split())

    for pattern in _PROMPT_INJECTION_PATTERNS:
        if pattern.search(text):
            warnings.append("prompt_injection_pattern")
            break

    return text, warnings
