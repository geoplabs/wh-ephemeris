"""Reusable, deterministic editorial checks for reader-facing report PDFs.

This module deliberately reports review findings instead of rewriting copy or
blocking PDF generation. Domain-specific accuracy checks belong to each report
type; this layer catches common presentation and prose defects across them.
"""

from __future__ import annotations

import logging
import re
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable, Optional, Tuple


logger = logging.getLogger(__name__)
_WORD = re.compile(r"\b\w+\b", re.UNICODE)
_SENTENCE = re.compile(r"[^.!?\n]+[.!?]?(?=\s|$)")
_ARTIFACT_PATTERNS = (
    ("HTML_ENTITY", re.compile(r"&#(?:x[0-9a-f]+|\d+);", re.IGNORECASE), "Unrendered HTML entity"),
    ("TEMPLATE_TOKEN", re.compile(r"\{\{.*?\}\}|\{%.*?%\}|\$\{.*?\}", re.DOTALL), "Unrendered template token"),
    ("OBJECT_ARTIFACT", re.compile(r"\[object Object\]", re.IGNORECASE), "Unrendered object placeholder"),
)


@dataclass(frozen=True)
class EditorialFinding:
    rule_id: str
    severity: str
    message: str
    page: Optional[int] = None
    excerpt: Optional[str] = None


@dataclass(frozen=True)
class EditorialAuditResult:
    report_type: str
    page_count: int
    word_count: int
    findings: Tuple[EditorialFinding, ...]

    @property
    def status(self) -> str:
        return "REVIEW" if self.findings else "PASS"

    def to_dict(self) -> dict:
        return {
            "report_type": self.report_type,
            "status": self.status,
            "page_count": self.page_count,
            "word_count": self.word_count,
            "finding_count": len(self.findings),
            "findings": [asdict(finding) for finding in self.findings],
        }


def _adjacent_duplicate_span(
    text: str, max_phrase_words: int = 4
) -> Optional[Tuple[int, int, int, int, str]]:
    words = list(_WORD.finditer(text))
    if len(words) < 2:
        return None
    for size in range(1, min(max_phrase_words, len(words) // 2) + 1):
        for start in range(0, len(words) - size * 2 + 1):
            first = words[start:start + size]
            second = words[start + size:start + size * 2]
            if [word.group().casefold() for word in first] != [word.group().casefold() for word in second]:
                continue
            spans = first + second
            if all(text[left.end():right.start()].isspace() for left, right in zip(spans, spans[1:])):
                return (
                    first[0].start(), first[-1].end(),
                    second[0].start(), second[-1].end(),
                    " ".join(word.group() for word in first),
                )
    return None


def find_adjacent_duplicate_phrase(text: str) -> Optional[str]:
    """Return an accidentally repeated adjacent phrase, when present."""
    match = _adjacent_duplicate_span(str(text or ""))
    return match[4] if match else None


def collapse_adjacent_duplicate_phrases(text: str) -> str:
    """Remove exact adjacent word/phrase duplication while preserving the copy."""
    cleaned = str(text or "")
    for _ in range(len(_WORD.findall(cleaned))):
        match = _adjacent_duplicate_span(cleaned)
        if not match:
            break
        _, _, duplicate_start, duplicate_end, _ = match
        cleaned = cleaned[:duplicate_start] + cleaned[duplicate_end:]
        cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    return cleaned


def sentence_quality_issues(text: str, *, max_sentence_words: int = 48) -> tuple[str, ...]:
    """Return conservative sentence-level copy defects for report generators.

    These checks catch mechanical grammar artifacts, malformed joins, and
    unreadably long sentences. They intentionally avoid judging astrological
    meaning; callers must validate all claims against their calculated source
    data before accepting a rewrite.
    """
    value = re.sub(r"\s+", " ", str(text or "")).strip()
    if not value:
        return ("empty_prose",)

    issues: list[str] = []
    if _adjacent_duplicate_span(value):
        issues.append("repeated_adjacent_phrase")
    if re.search(r"\b(the|a|an|is|are|was|were|in|to|of|and)\s+\1\b", value, re.IGNORECASE):
        issues.append("duplicated_function_word")
    if re.search(r"\bThe\s+(?:Mercury|Venus|Mars|Jupiter|Saturn|Uranus|Neptune|Pluto|Chiron)\b", value):
        issues.append("unneeded_article_before_planet")
    if re.search(r"\b(?:solar|lunar)\s+eclipse\s+your\s+natal\b|\b(?:in|to|with)\s+[,.!?;:]", value, re.IGNORECASE):
        issues.append("malformed_astrology_phrase")
    if re.search(r"[!?.,;:]{2,}|\s+[,.!?;:]|\(\s+[A-Za-z]|\[\s+[A-Za-z]", value):
        issues.append("punctuation_join")

    for sentence in _SENTENCE.finditer(value):
        words = _WORD.findall(sentence.group())
        if len(words) > max_sentence_words:
            issues.append("overlong_sentence")
            break
    return tuple(dict.fromkeys(issues))


def _clean_page_text(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _suppress_repeated_lines(pages: list[str]) -> list[str]:
    """Drop recurring headers/footers before checking cross-page repetition."""
    page_lines = [[re.sub(r"\s+", " ", line).strip() for line in page.splitlines()] for page in pages]
    counts = Counter(line.casefold() for lines in page_lines for line in set(lines) if len(line) > 2)
    threshold = max(3, (len(pages) + 1) // 2)
    recurring = {line for line, count in counts.items() if count >= threshold}
    return [
        "\n".join(line for line in lines if line.casefold() not in recurring)
        for lines in page_lines
    ]


def audit_editorial_texts(
    pages: Iterable[str], report_type: str = "report", *, long_sentence_words: int = 50
) -> EditorialAuditResult:
    """Audit extracted page text for generic, deterministic editorial issues.

    Findings are intentionally conservative. This catches common defects such
    as repeated phrases and leaked template syntax; it does not proofread facts,
    grammar, astrological calculations, or whether advice is appropriate.
    """
    raw_pages = [str(page or "") for page in pages]
    check_pages = _suppress_repeated_lines(raw_pages)
    findings: list[EditorialFinding] = []
    seen_duplicates: set[tuple[str, str]] = set()
    sentence_pages: dict[str, list[tuple[int, str]]] = {}

    for page_number, text in enumerate(check_pages, start=1):
        normalized = _clean_page_text(text)
        for rule_id, pattern, message in _ARTIFACT_PATTERNS:
            match = pattern.search(normalized)
            if match:
                findings.append(EditorialFinding(
                    rule_id, "error", message, page_number,
                    normalized[max(0, match.start() - 45):match.end() + 45],
                ))

        duplicate_scan = normalized
        for _ in range(len(_WORD.findall(normalized))):
            duplicate_span = _adjacent_duplicate_span(duplicate_scan)
            if not duplicate_span:
                break
            _, _, duplicate_start, duplicate_end, duplicate = duplicate_span
            key = ("ADJACENT_DUPLICATE", f"{page_number}:{duplicate.casefold()}")
            if key not in seen_duplicates:
                seen_duplicates.add(key)
                findings.append(EditorialFinding(
                    "ADJACENT_DUPLICATE", "error",
                    f"Adjacent phrase is repeated: {duplicate}", page_number,
                    normalized[:240],
                ))
            duplicate_scan = duplicate_scan[:duplicate_start] + duplicate_scan[duplicate_end:]

        for match in _SENTENCE.finditer(normalized):
            sentence = match.group().strip()
            words = _WORD.findall(sentence)
            if len(words) >= long_sentence_words:
                findings.append(EditorialFinding(
                    "LONG_SENTENCE", "warning",
                    f"Sentence contains {len(words)} words; consider checking readability.",
                    page_number, sentence[:240],
                ))
            if len(words) >= 12:
                key = re.sub(r"[^\w ]", "", sentence.casefold())
                key = re.sub(r"\s+", " ", key).strip()
                sentence_pages.setdefault(key, []).append((page_number, sentence))

    for occurrences in sentence_pages.values():
        if len(occurrences) < 2:
            continue
        pages_with_sentence = sorted({page for page, _ in occurrences})
        page_number, sentence = occurrences[1]
        page_list = ", ".join(map(str, pages_with_sentence))
        findings.append(EditorialFinding(
            "REPEATED_SENTENCE", "warning",
            f"The same substantive sentence appears more than once on page(s) {page_list}.",
            page_number, sentence[:240],
        ))

    word_count = sum(len(_WORD.findall(page)) for page in raw_pages)
    return EditorialAuditResult(
        report_type=str(report_type or "report"),
        page_count=len(raw_pages),
        word_count=word_count,
        findings=tuple(findings),
    )


def audit_pdf_editorial_quality(pdf_path: str | Path, report_type: str = "report") -> EditorialAuditResult:
    """Extract and audit an existing PDF; requires the project's ``pypdf``."""
    from pypdf import PdfReader

    reader = PdfReader(str(pdf_path))
    pages = [page.extract_text() or "" for page in reader.pages]
    return audit_editorial_texts(pages, report_type=report_type)


def audit_rendered_pdf_advisory(pdf_path: str | Path, report_type: str) -> None:
    """Log findings after rendering without affecting PDF delivery."""
    try:
        result = audit_pdf_editorial_quality(pdf_path, report_type)
        if result.findings:
            grouped: dict[str, set[int]] = {}
            for finding in result.findings:
                grouped.setdefault(finding.rule_id, set()).add(finding.page or 0)
            summary = ";".join(
                f"{rule}:{len(pages)}p({','.join(map(str, sorted(pages)[:8]))})"
                for rule, pages in sorted(grouped.items())
            )
            logger.warning(
                "REPORT_EDITORIAL_AUDIT report_type=%s status=%s pages=%d words=%d findings=%d rules=%s",
                result.report_type, result.status, result.page_count, result.word_count,
                len(result.findings), summary,
            )
        else:
            logger.info(
                "REPORT_EDITORIAL_AUDIT report_type=%s status=PASS pages=%d words=%d",
                result.report_type, result.page_count, result.word_count,
            )
    except Exception as exc:  # editorial QA must never make an otherwise valid PDF fail
        logger.warning(
            "REPORT_EDITORIAL_AUDIT_UNAVAILABLE report_type=%s error_type=%s",
            report_type, type(exc).__name__,
        )
