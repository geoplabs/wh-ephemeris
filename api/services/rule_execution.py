"""Common trace record for deterministic astrological rule decisions.

Rule execution is separate from narrative generation.  The statuses below
describe whether a configured symbolic rule fired; they never describe a
person's ability or whether a career is possible.
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional


RULE_EXECUTION_EVIDENCE_VERSION = "career-rule-execution-evidence-1.0.0"

_FIRED = {"formed", "matched", "fired", "supported"}
_DID_NOT_FIRE = {"not_formed", "non_prominent", "did_not_fire", "not_detected"}


def decision_for_status(status: Any, *, enabled: bool = True) -> str:
    """Map engine-specific result labels to the stable L2 decision contract."""
    normalized = str(status or "").casefold()
    if not enabled or normalized == "not_applicable":
        return "ambiguous"
    if normalized in _FIRED:
        return "fired"
    if normalized in _DID_NOT_FIRE:
        return "did_not_fire"
    return "ambiguous"


def _unique_strings(values: Iterable[Any]) -> List[str]:
    result: List[str] = []
    for value in values:
        if value is None:
            continue
        text = str(value).strip()
        if text and text not in result:
            result.append(text)
    return result


def rule_execution_evidence(
    *,
    rule_id: str,
    status: Any,
    tradition: str,
    rule_version: str,
    source_reference_ids: Optional[Iterable[Any]] = None,
    fact_ids: Optional[Iterable[Any]] = None,
    disqualifying_conditions: Optional[Iterable[Any]] = None,
    enabled: bool = True,
) -> Dict[str, Any]:
    """Return the required auditable execution fields for one deterministic rule."""
    sources = _unique_strings(source_reference_ids or [])
    return {
        "decision": decision_for_status(status, enabled=enabled),
        "rule_enabled": bool(enabled),
        "fact_ids_used": _unique_strings(fact_ids or []),
        # These describe only what prevents this rule from firing. They do not
        # disqualify a person, profession, or real-world career outcome.
        "disqualifying_conditions": _unique_strings(disqualifying_conditions or []),
        "tradition_source_or_rule_ref": {
            "rule_id": str(rule_id),
            "rule_version": str(rule_version),
            "evidence_contract_version": RULE_EXECUTION_EVIDENCE_VERSION,
            "tradition": str(tradition),
            "source_reference_ids": sources,
        },
    }


def fact_ids_from_evidence(evidence: Iterable[Any]) -> List[str]:
    """Extract stable fact identifiers from the engine's evidence records."""
    identifiers: List[str] = []
    for item in evidence:
        if not isinstance(item, dict):
            continue
        identifier = item.get("id") or item.get("calculation_reference")
        if identifier:
            identifiers.append(str(identifier))
    return _unique_strings(identifiers)
