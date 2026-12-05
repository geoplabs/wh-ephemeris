"""Deterministic QA pass for LLM-authored natal-report prose.

The natal pipeline uses the same editorial polish step as the yearly/monthly
forecast reports, then rechecks the polished copy against its field-level
calculated source. It never changes chart calculations or replaces prose with
new astrological claims.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from .natal_report_llm import _text_validation_issue
from .yearly_interpretation_layer import strip_internal_ids_recursive
from .yearly_qa_editor import polish_narrative_text

logger = logging.getLogger(__name__)


def qa_edit_natal_narratives(
    narratives: dict[str, dict[str, str]],
    source_fields: list[dict[str, Any]],
    *,
    language: str = "en",
) -> dict[str, dict[str, str]]:
    """Polish customer prose, preserve evidence validity, and strip prompt IDs."""
    edited = strip_internal_ids_recursive(narratives)
    by_id = {
        f"{field['section']}.{field['id']}": field
        for field in source_fields
    }
    originals: dict[str, str] = {}
    polished: dict[str, str] = {}

    for key, field in by_id.items():
        section, field_id = key.split(".", 1)
        raw = str((edited.get(section) or {}).get(field_id) or "").strip()
        if not raw:
            raise ValueError(f"Natal report QA received empty LLM prose for {key}")
        originals[key] = raw
        candidate = polish_narrative_text(raw, area="general")
        candidate = str(strip_internal_ids_recursive(candidate) or "").strip()
        issue = _text_validation_issue(candidate, field, language)
        if issue:
            logger.warning("Natal report QA retained validated source prose for %s: %s", key, issue)
            candidate = raw
        polished[key] = candidate

    duplicates: dict[str, list[str]] = {}
    for key, text in polished.items():
        normalized = re.sub(r"\W+", " ", text.casefold()).strip()
        if normalized:
            duplicates.setdefault(normalized, []).append(key)
    for keys in duplicates.values():
        if len(keys) > 1:
            logger.warning("Natal report QA retained original prose after duplicate polish: %s", ", ".join(keys))
            for key in keys:
                polished[key] = originals[key]

    result: dict[str, dict[str, str]] = {}
    for key, text in polished.items():
        issue = _text_validation_issue(text, by_id[key], language)
        if issue:
            raise ValueError(f"Natal report QA rejected validated source prose for {key}: {issue}")
        section, field_id = key.split(".", 1)
        result.setdefault(section, {})[field_id] = text
    return result
