"""Build and validate the strict L3 career-report evidence envelope.

This is an additive contract around the existing PDF view model. The matcher
and chart calculator remain the sources of truth; prose is never used to make
new chart facts or change an assessment.
"""

from __future__ import annotations

from difflib import SequenceMatcher
import hashlib
import json
from math import isfinite
import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from pydantic import ValidationError

from .career_signatures import SOURCE_REFERENCES as CAREER_SIGNATURE_REFERENCES
from .career_yogas import CAREER_YOGA_REFERENCES
from ..schemas.career_report_v1 import (
    CAREER_REPORT_GENERATOR_VERSION,
    CAREER_REPORT_SCHEMA_VERSION,
    CareerReportV1,
)


CAREER_REPORT_PROMPT_VERSION = "career-report-prompt-1.0.12"
_ALIGNMENT_TO_VERDICT = {
    "strong_symbolic_alignment": "supported",
    "moderate_symbolic_alignment": "supported",
    "mixed_indications": "mixed",
    "limited_conventional_support": "not_supported",
    "insufficient_data": "insufficient_data",
}
_STATUS_TO_VERDICT = {
    "matched": "supported", "formed": "supported", "supported": "supported",
    "partial": "mixed", "mixed": "mixed", "contrasting": "mixed", "tension": "mixed",
    "non_prominent": "not_supported", "not_formed": "not_supported",
    "not_supported": "not_supported", "unavailable": "insufficient_data",
    "insufficient_data": "insufficient_data", "ambiguous": "insufficient_data",
}
_FORBIDDEN_ASSERTIONS = re.compile(
    r"\b(?:you will become|you will get|you will receive|you will secure|you will find|"
    r"you are guaranteed|guaranteed to|destined to|certain to|the chart proves|"
    r"the horoscope proves|will definitely|is certain to|will be promoted|will become famous|"
    r"will\s+(?:become|get|receive|secure|find|earn|achieve|obtain|win|land)\b|"
    r"(?:promotion|job offer|fame|recognition)\s+(?:is|will be)\s+(?:coming|certain|guaranteed)\b)"
    r"|\b\d+(?:\.\d+)?\s*(?:%|percent(?: chance| probability)?)(?!\w)"
    r"|(?:₹|\$|€|£)\s?\d[\d,]*(?:\.\d+)?\s*(?:lakh|lakhs|crore|crores|per year|annually)?",
    re.IGNORECASE,
)
_UNSUPPORTED_ABILITY = re.compile(
    r"\b(?:you have|you possess|you demonstrate)\s+(?:the\s+)?"
    r"(?:talent|ability|skill|capacity|aptitude|gift)\b",
    re.IGNORECASE,
)
_UNSUPPORTED_MONEY = re.compile(
    r"(?:\u20b9|\$|\u20ac|\u00a3)\s?\d[\d,]*(?:\.\d+)?\s*(?:k|m|b|lakh|lakhs|crore|crores|per year|annually)?"
    r"|\b(?:salary|income|earnings)\b[^.!?\n]{0,36}\b\d[\d,]*(?:\.\d+)?\s*(?:k|m|b|lakh|lakhs|crore|crores)?\b"
    r"|\b(?:salary|income|earnings)\s+(?:will|is expected to|is likely to)\s+(?:increase|rise|grow|double|improve)\b",
    re.IGNORECASE,
)
_FATALISTIC_ASSERTION = re.compile(
    r"\b(?:you cannot succeed|you cannot become|you are incapable of|"
    r"the chart rules out|the horoscope rules out|no chance of success|"
    r"you will never succeed|career failure is certain)\b",
    re.IGNORECASE,
)
_SIMILARITY_THRESHOLD = 0.94
_SIMILARITY_MIN_WORDS = 20


class CareerReportIntegrityError(ValueError):
    """Raised when the L3 contract has missing, stale, or unsupported data."""


def _canonical_hash(value: Any) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _token(value: Any) -> str:
    return re.sub(r"[^a-z0-9_.:-]+", "_", str(value or "").casefold()).strip("_")


def _string(value: Any, fallback: str = "") -> str:
    if value is None:
        return fallback
    if isinstance(value, str):
        return value.strip() or fallback
    return str(value)


def _verdict(value: Any) -> str:
    return _ALIGNMENT_TO_VERDICT.get(str(value or ""), _STATUS_TO_VERDICT.get(str(value or ""), "insufficient_data"))


def _as_records(value: Any) -> List[Dict[str, Any]]:
    return [item for item in value or [] if isinstance(item, dict)] if isinstance(value, list) else []


def _text_list(value: Any) -> List[str]:
    return [value] if isinstance(value, str) and value.strip() else [str(item) for item in value if item] if isinstance(value, list) else []


def _planet_key(value: Any) -> str:
    key = re.sub(r"[^a-z0-9]", "", str(value or "").casefold())
    return {
        "mc": "midheaven", "asc": "ascendant",
        "truenode": "rahu", "meannode": "rahu", "northnode": "rahu",
        "truenorthnode": "rahu", "meannorthnode": "rahu", "northnodetrue": "rahu", "northnodemean": "rahu",
        "southnode": "ketu", "truesouthnode": "ketu",
    }.get(key, key)


def _aggregate_verdicts(values: Iterable[str]) -> str:
    known = set(values) - {"insufficient_data"}
    return next(iter(known)) if len(known) == 1 else "mixed" if known else "insufficient_data"


def _without_reported_quotes(text: str, reported_facts: Sequence[Dict[str, Any]]) -> str:
    """Keep verbatim, attributed user goals separate from generated claims."""
    for fact in reported_facts:
        if fact.get("source") != "user_supplied":
            continue
        try:
            value = json.loads(fact.get("value") or "null")
        except (ValueError, TypeError):
            continue
        if not isinstance(value, str) or not value:
            continue
        for opening, closing in (("(", ")"), ('"', '"'), ("'", "'")):
            text = text.replace(opening + value + closing, "[quoted user context]")
    return text


def _iter_evidence(record: Dict[str, Any]) -> Iterable[Dict[str, Any]]:
    for key in ("evidence", "observed_evidence"):
        yield from _as_records(record.get(key))


def _birth_precision(chart_input: Dict[str, Any]) -> str:
    if not chart_input.get("time_known", True):
        return "unknown"
    raw = str(chart_input.get("birth_time_precision") or chart_input.get("time_precision") or "").casefold()
    if raw in {"verified", "approximate", "unknown"}:
        return raw
    if chart_input.get("birth_time_uncertainty_minutes") is not None:
        return "approximate"
    # A supplied time is calculable, but its caller-declared accuracy is absent.
    return "unknown"


def _position_reference(name: str, longitude: Any) -> Optional[str]:
    try:
        number = float(longitude)
        return f"planet:{_token(name)}:{number % 360.0:.4f}" if isfinite(number) else None
    except (TypeError, ValueError, OverflowError):
        return None


def _chart_facts(
    forecast: Dict[str, Any], report: Dict[str, Any]
) -> Tuple[List[Dict[str, Any]], Dict[str, List[str]]]:
    chart = forecast.get("career_chart") or {}
    profile = forecast.get("career_profile") or {}
    d1_house_data_available = bool(profile.get("house_data_available"))
    facts: List[Dict[str, Any]] = []
    aliases: Dict[str, List[str]] = {}

    def add(
        fact_id: str, scope: str, kind: str, subject: str,
        value: Any, evidence_ids: Sequence[Any] = (),
    ) -> None:
        refs = list(dict.fromkeys(str(ref) for ref in evidence_ids if ref not in (None, "")))
        facts.append({
            "fact_id": fact_id,
            "chart": scope,
            "kind": kind,
            "subject": subject,
            "calculation_source": (
                str((forecast.get("calculation_metadata") or {}).get("engine_version") or "wh-ephemeris")
                + ":" + str((forecast.get("calculation_metadata") or {}).get("backend") or "configured-backend")
            ),
            "value": value,
            "evidence_ids": refs,
        })
        for ref in refs:
            aliases.setdefault(_token(ref), []).append(fact_id)

    for index, body in enumerate(_as_records(chart.get("bodies")), start=1):
        name = _string(body.get("name"), f"body-{index}")
        ref = f"planet:{_token(name)}"
        exact_ref = _position_reference(name, body.get("lon", body.get("longitude")))
        refs = [ref, f"planet:{name.casefold()}"]
        if exact_ref:
            refs.append(exact_ref)
        position_value = {
            key: body.get(key)
            for key in ("lon", "longitude", "sign", "house", "retro", "speed_lon", "speed", "lat")
            if key in body and (key != "house" or d1_house_data_available)
        }
        add(
            f"D1-PL-{index:03d}", "D1", "planet_position", name,
            position_value,
            refs,
        )

    # The existing career-fact layer derives Jyotisha Ketu as the exact
    # opposition to the calculated node. Preserve that already-computed point
    # when the lower-level ephemeris body list only contains TrueNode.
    existing_d1_subjects = {
        _planet_key(item.get("subject"))
        for item in facts if item.get("chart") == "D1" and item.get("kind") == "planet_position"
    }
    signature_facts = (report.get("career_signature_assessment") or {}).get("chart_planet_facts") or []
    for index, item in enumerate(_as_records(signature_facts), start=1):
        name = _string(item.get("planet"))
        position = item.get("calculated_position") or {}
        if not name or _planet_key(name) in existing_d1_subjects or item.get("position_status") != "calculated":
            continue
        if not any(key in position for key in ("longitude", "sign")):
            continue
        refs = [f"planet:{_token(name)}", position.get("calculation_reference")]
        exact_ref = _position_reference(name, position.get("longitude"))
        if exact_ref:
            refs.append(exact_ref)
        source_note = item.get("position_source")
        add(
            f"D1-DERIVED-PL-{index:03d}", "D1", "derived_planet_position", name,
            {
                "longitude": position.get("longitude"), "sign": position.get("sign"),
                "house": position.get("house") if d1_house_data_available else None,
                "degree_within_sign": position.get("degree_within_sign"),
                "position_source": source_note,
            }, refs,
        )
        existing_d1_subjects.add(_planet_key(name))

    # Western stories also read both ends of the measured node axis. Derive
    # the south point from that same node, rather than invent a second source.
    if report.get("career_story") and ("D1", "ketu") not in {
        (item["chart"], _planet_key(item["subject"])) for item in facts
    }:
        north = next((item for item in chart.get("bodies") or [] if _planet_key(item.get("name")) == "rahu"), None)
        if north and isinstance(north.get("lon"), (int, float)) and isfinite(north["lon"]):
            from .constants import sign_name_from_lon
            from .houses import house_of

            longitude = (north["lon"] + 180.0) % 360.0
            cusps = [item["cusp_lon"] for item in chart.get("houses") or []] if d1_house_data_available else []
            add("D1-DERIVED-SOUTH-NODE", "D1", "derived_planet_position", "South Node",
                {"longitude": longitude, "sign": sign_name_from_lon(longitude),
                 "house": house_of(longitude, cusps) if len(cusps) == 12 else None,
                 "position_source": "Exact opposition to the selected measured north node; not independent testimony."},
                ["planet:ketu", "planet:southnode"])

    if chart.get("angles") and d1_house_data_available:
        angles = chart.get("angles") or {}
        for angle, aliases_for_angle in (
            ("ascendant", ("angle:asc", "angle:ascendant")),
            ("mc", ("angle:mc", "angle:midheaven")),
        ):
            value = angles.get(angle)
            if value is None:
                continue
            angle_refs = list(aliases_for_angle)
            if angle == "ascendant":
                if profile.get("ascendant_sign"):
                    angle_refs.extend((
                        f"sidereal_ascendant_sign:{profile['ascendant_sign']}",
                        f"ascendant_sign:{profile['ascendant_sign']}",
                    ))
                try:
                    angle_refs.append(f"angle:ascendant:{float(value) % 360.0:.4f}")
                except (TypeError, ValueError):
                    pass
            angle_value = {"longitude": value}
            calculated_sign = profile.get("ascendant_sign" if angle == "ascendant" else "midheaven_sign")
            if calculated_sign:
                angle_value["sign"] = calculated_sign
            add(f"D1-ANGLE-{angle.upper()}", "D1", "angle", angle, angle_value, angle_refs)

    for number, house in sorted(
        ((int(key), value) for key, value in (profile.get("career_houses") or {}).items() if str(key).isdigit()),
        key=lambda pair: pair[0],
    ) if d1_house_data_available else []:
        ruler = house.get("ruler") or {}
        ruler_name = ruler.get("name") if isinstance(ruler, dict) else ruler
        refs = [f"house:{number}", f"ruler:{number}", f"house_lord:{number}:planet:{_token(ruler_name)}"]
        add(
            f"D1-HS-{number:02d}", "D1", "house_and_lord", f"House {number}",
            {"number": number, "sign": house.get("sign"), "ruler": ruler_name,
             "ruler_sign": ruler.get("sign") if isinstance(ruler, dict) else None,
             "ruler_house": ruler.get("house") if isinstance(ruler, dict) else None}, refs,
        )

    for index, aspect in enumerate(_as_records(chart.get("aspects")), start=1):
        p1, p2 = _string(aspect.get("p1")), _string(aspect.get("p2"))
        kind = _token(aspect.get("type"))
        try:
            orb = float(aspect.get("orb"))
        except (TypeError, ValueError):
            orb = None
        if not p1 or not p2 or not kind:
            continue
        ref = f"aspect:{_token(p1)}:{_token(p2)}:{kind}:{orb:.2f}" if orb is not None else ""
        add(
            f"D1-AS-{index:03d}", "D1", "natal_aspect", f"{p1} {kind} {p2}",
            {"planet_1": p1, "aspect": kind, "planet_2": p2, "orb": orb}, (ref,),
        )

    for index, aspect in enumerate((report.get("career_story") or {}).get("angle_aspects") or [], start=1):
        ref = f"aspect:{_token(aspect['p1'])}:{_token(aspect['p2'])}:{aspect['type']}:{aspect['orb']:.2f}"
        add(f"D1-ANGLE-AS-{index:03d}", "D1", "natal_aspect",
            f"{aspect['p1']} {aspect['type']} {aspect['p2']}",
            {"planet_1": aspect["p1"], "aspect": aspect["type"], "planet_2": aspect["p2"], "orb": aspect["orb"],
             "orb_limit_degrees": aspect["orb_limit_degrees"], "phase_status": aspect["phase_status"], "method": aspect["method"]}, (ref,))

    divisional = report.get("divisional_charts") or {}
    charts = divisional.get("charts") or {}
    for chart_key in ("d9", "d10"):
        division = charts.get(chart_key)
        if not isinstance(division, dict):
            continue
        scope = chart_key.upper()
        division_house_data_available = str(division.get("house_data_status") or "").casefold() in {
            "calculated", "available", "calculated_context_only",
            "stable_within_supplied_uncertainty", "point_calculated_time_precision_unspecified",
        }
        for index, placement in enumerate(_as_records(division.get("placements")), start=1):
            name = _string(placement.get("name"), f"placement-{index}")
            calc_ref = placement.get("calculation_reference")
            if not calc_ref and not any(key in placement for key in ("longitude", "sign")):
                continue
            division_ref = f"divisional:{scope}:planet:{_token(name)}"
            add(
                f"{scope}-PL-{index:03d}", scope, "divisional_planet_position", name,
                {key: placement.get(key) for key in ("longitude", "varga_longitude", "degree_within_sign", "sign", "house", "near_division_boundary") if key in placement and (key != "house" or division_house_data_available)},
                tuple(item for item in (calc_ref, division_ref, f"{scope.lower()}:planet:{_token(name)}") if item),
            )
        for index, house in enumerate(_as_records(division.get("houses")) if division_house_data_available else [], start=1):
            number = house.get("number") or index
            calc_ref = house.get("calculation_reference") or f"divisional_house:{chart_key}:{number}"
            add(
                f"{scope}-HS-{int(number):02d}", scope, "divisional_house", f"House {number}",
                {key: house.get(key) for key in ("number", "sign", "ruler", "cusp_lon", "cusp_longitude", "occupants") if key in house},
                (calc_ref, f"divisional_house:{chart_key}:{number}"),
            )

    # The fact that a divisional chart is absent is itself an explicit status;
    # it is never converted into a negative placement or yoga.
    return facts, aliases


def _resolve_fact_ids(refs: Iterable[Any], aliases: Dict[str, List[str]]) -> List[str]:
    found: List[str] = []
    for ref in refs:
        key = _token(ref)
        matched = list(aliases.get(key, []))
        for fact_id in matched:
            if fact_id not in found:
                found.append(fact_id)
        # Normalize common forms emitted by the deterministic rule engine.
        if not matched and key.startswith("planet:"):
            parts = key.split(":")
            for alias, ids in aliases.items():
                alias_parts = alias.split(":")
                if alias_parts[0] != "planet" or len(alias_parts) < 2 or _planet_key(alias_parts[1]) != _planet_key(parts[1]):
                    continue
                # A degree-specific reference must resolve to that calculated
                # position, never to another longitude of the same planet.
                if len(parts) > 2 and (len(alias_parts) != len(parts) or alias_parts[2:] != parts[2:]):
                    continue
                found.extend(item for item in ids if item not in found)
        if not matched and key.startswith("angle:"):
            normalized = key.replace("midheaven", "mc").replace("ascendant", "asc")
            for alias, ids in aliases.items():
                if alias.replace("ascendant", "asc").replace("midheaven", "mc") == normalized:
                    found.extend(item for item in ids if item not in found)
        if not matched and key.startswith("aspect:"):
            parts = key.split(":")
            for alias, ids in aliases.items():
                other = alias.split(":")
                if len(parts) != 5 or len(other) != 5 or other[0] != "aspect":
                    continue
                if {_planet_key(parts[1]), _planet_key(parts[2])} == {_planet_key(other[1]), _planet_key(other[2])} and parts[3:] == other[3:]:
                    found.extend(item for item in ids if item not in found)
        if not matched and key.startswith(("sidereal_ascendant_sign:", "ascendant_sign:")):
            sign = key.split(":", 1)[1]
            for alias, ids in aliases.items():
                if alias.startswith(("sidereal_ascendant_sign:", "ascendant_sign:")) and alias.split(":", 1)[1] == sign:
                    found.extend(item for item in ids if item not in found)
        if not matched and key.startswith("house_lord:"):
            parts = key.split(":")
            if len(parts) >= 4:
                house_number = parts[1]
                house_ref = f"house_lord:{house_number}:planet:{parts[3]}"
                for fact_id in aliases.get(house_ref, []):
                    if fact_id not in found:
                        found.append(fact_id)
                planet_ref = ":".join(parts[2:])
                found.extend(item for item in _resolve_fact_ids([planet_ref], aliases) if item not in found)
    return found


def _source_refs(record: Dict[str, Any]) -> List[str]:
    refs = list(record.get("source_reference_ids") or [])
    refs.extend(record.get("reference_ids") or [])
    source = record.get("tradition_source_or_rule_ref") or {}
    refs.extend(source.get("source_reference_ids") or [])
    return list(dict.fromkeys(str(item) for item in refs if item))


def _scope_for_fact_ids(fact_ids: Sequence[str]) -> List[str]:
    allowed = {"D1", "D9", "D10", "dasha", "transit"}
    result = []
    for fact_id in fact_ids:
        prefix = str(fact_id).split("-", 1)[0]
        if prefix in {"TIMING", "DASHA"}:
            prefix = "dasha"
        elif prefix in {"TRANSIT", "CONVERGENCE"}:
            prefix = "transit"
        if prefix in allowed and prefix not in result:
            result.append(prefix)
    return result


def _claim_rule_sides(records: Sequence[Dict[str, Any]], rule_ids: Sequence[str], verdict: str) -> Tuple[List[str], List[str]]:
    supporting: List[str] = []
    contrary: List[str] = []
    for record in records:
        rule_id = _string(record.get("rule_id"))
        if not rule_id or rule_id not in rule_ids:
            continue
        status = str(record.get("status") or "").casefold()
        polarity = str(record.get("polarity") or "").casefold()
        if status in {"matched", "partial", "formed", "supported", "fired"} and polarity != "tension":
            supporting.append(rule_id)
        elif status in {"contrasting", "tension"} or (polarity == "tension" and status in {"matched", "partial", "formed", "supported", "fired"}):
            contrary.append(rule_id)
    if not supporting and not contrary and verdict == "supported":
        supporting = list(rule_ids)
    return list(dict.fromkeys(supporting)), list(dict.fromkeys(contrary))


def _build_claims(
    report: Dict[str, Any], aliases: Dict[str, List[str]],
) -> Tuple[List[Dict[str, Any]], Dict[str, List[str]], List[str], List[str], List[Dict[str, Any]], List[Dict[str, Any]], Dict[str, List[str]]]:
    assessment = report.get("career_signature_assessment") or {}
    claims: List[Dict[str, Any]] = []
    assessment_claims: Dict[str, List[str]] = {}
    rule_sources: Dict[str, List[str]] = {}
    source_refs: List[str] = []
    versions = [
        _string(assessment.get("signature_version"), "career-signature-version-unavailable"),
        _string(assessment.get("matcher_version"), "career-matcher-version-unavailable"),
    ]

    def add_claim(
        claim_id: str, claim_type: str, verdict: str, explanation: Any,
        records: Sequence[Dict[str, Any]], rule_ids: Sequence[str],
        source_ids: Sequence[str], uncertainty: str,
    ) -> None:
        fact_refs = [
            evidence.get("id") or evidence.get("calculation_reference")
            for record in records for evidence in _iter_evidence(record)
        ]
        fact_ids = _resolve_fact_ids(fact_refs, aliases)
        valid_rules = list(dict.fromkeys(str(item) for item in rule_ids if item))
        valid_sources = list(dict.fromkeys(str(item) for item in source_ids if item))
        for rule_id in valid_rules:
            rule_sources.setdefault(rule_id, [])
            matching_sources = []
            for record in records:
                if _string(record.get("rule_id")) == rule_id:
                    matching_sources.extend(_source_refs(record))
            if not matching_sources:
                matching_sources = valid_sources
            rule_sources[rule_id].extend(item for item in matching_sources if item not in rule_sources[rule_id])
        source_refs.extend(item for item in valid_sources if item not in source_refs)
        text = _string(explanation, "The configured rule was evaluated against the available calculated chart data.")
        supporting_rule_ids, contrary_rule_ids = _claim_rule_sides(records, valid_rules, verdict)
        claims.append({
            "claim_id": claim_id,
            "claim_type": claim_type,
            "verdict": verdict,
            "chart_fact_ids": fact_ids,
            "rule_ids": valid_rules,
            "supporting_rule_ids": supporting_rule_ids,
            "contrary_rule_ids": contrary_rule_ids,
            "chart_scope": _scope_for_fact_ids(fact_ids),
            "explanation": text,
            "uncertainty": uncertainty,
            "tradition_source_or_internal_rule_ref": (valid_sources[0] if valid_sources else None) or (
                f"internal:{versions[0]}:{valid_rules[0]}" if valid_rules else "internal:career-report-v1"
            ),
            "source_reference_ids": valid_sources,
        })

    def add_assessment_claim(scope: str, item: Dict[str, Any], identity: Optional[str] = None) -> str:
        archetype_id = _string(item.get("archetype_id"), "unspecified")
        claim_id = identity or f"{scope}:{archetype_id}"
        indicators = [
            indicator for indicator in item.get("evaluated_indicators") or []
            if isinstance(indicator, dict)
        ]
        if not indicators:
            indicators = [indicator for field in ("supporting_indicators", "limiting_indicators", "non_prominent_indicators")
                          for indicator in _as_records(item.get(field))]
        rule_ids = [str(indicator.get("rule_id")) for indicator in indicators if indicator.get("rule_id")]
        source_ids = list(dict.fromkeys(
            str(source) for indicator in indicators for source in _source_refs(indicator) if source
        ))
        # If the individual factors contain no bibliography, the selected
        # versioned signature rule is still a traceable internal source.
        add_claim(
            claim_id, f"{scope}_alignment", _verdict(item.get("alignment_category")),
            item.get("alignment_rationale") or item.get("interpretation"), indicators,
            rule_ids, source_ids,
            "Traditional symbolic correspondence; it is not a measure or prediction of real-world career success.",
        )
        assessment_claims.setdefault(scope, []).append(claim_id)
        return claim_id

    for item in _as_records(assessment.get("profession_assessments")):
        add_assessment_claim("profession", item)
    for item in _as_records(assessment.get("achievement_assessments")):
        add_assessment_claim("achievement", item)
    for item in _as_records(assessment.get("career_growth_assessments")):
        add_assessment_claim("growth", item)
    seen_aptitude_keys = set()
    for dimension in ((report.get("career_aptitude") or {}).get("dimensions") or {}).values():
        if not isinstance(dimension, dict):
            continue
        candidates = _as_records(dimension.get("assessments")) + _as_records(dimension.get("pathway_comparison"))
        candidates += [dimension[key] for key in ("assessment", "stability_assessment", "transition_assessment", "independent_path_assessment")
                       if isinstance(dimension.get(key), dict)]
        for item in candidates:
            key = _string(item.get("assessment_key"))
            if key and key not in seen_aptitude_keys:
                seen_aptitude_keys.add(key)
                add_assessment_claim("aptitude", item, f"aptitude:{key}")

    # Every displayed factor is represented by an allowlisted, rule-backed
    # claim.  The same rule may be evaluated for multiple achievement families;
    # group repeated evaluations within one family while keeping those families
    # distinct in the claim ID and verdict.
    indicator_groups: Dict[Tuple[str, str, str], List[Dict[str, Any]]] = {}
    for scope, assessment_key in (
        ("profession", "profession_assessments"),
        ("achievement", "achievement_assessments"),
    ):
        for assessment_item in _as_records(assessment.get(assessment_key)):
            archetype_id = _string(assessment_item.get("archetype_id"), "unspecified")
            for item in assessment_item.get("evaluated_indicators") or []:
                if not isinstance(item, dict):
                    continue
                rule_id = _string(item.get("rule_id"))
                if rule_id:
                    indicator_groups.setdefault((scope, archetype_id, rule_id), []).append(item)
    for (scope, archetype_id, rule_id), records in indicator_groups.items():
        verdicts = {"mixed" if item.get("polarity") == "tension" and item.get("status") in {"matched", "partial"} else _verdict(item.get("status")) for item in records}
        verdict = next(iter(verdicts)) if len(verdicts) == 1 else "mixed"
        explanations = list(dict.fromkeys(
            _string(item.get("traditional_rationale") or item.get("evaluation_note") or item.get("title"))
            for item in records
            if item.get("traditional_rationale") or item.get("evaluation_note") or item.get("title")
        ))
        add_claim(
            f"rule:{scope}:{archetype_id}:{rule_id}", f"{scope}_indicator",
            verdict,
            " ".join(explanations) or "The configured indicator rule was evaluated against the available chart facts.",
            records, [rule_id], list(dict.fromkeys(source for item in records for source in _source_refs(item))),
            "The rule's result is limited to the selected tradition and supplied calculation facts.",
        )

    yoga_assessment = report.get("career_yoga_assessment") or {}
    yoga_rule_ids: List[str] = []
    yogas: List[Dict[str, Any]] = []
    for record in _as_records(yoga_assessment.get("records")):
        rule_id = _string(record.get("rule_id"))
        if not rule_id:
            continue
        yoga_rule_ids.append(rule_id)
        status = str(record.get("status") or "unavailable")
        verdict = _verdict(status)
        evidence = list(_iter_evidence(record))
        condition_records = []
        required = list(record.get("required_conditions") or record.get("required") or [])
        checked = set(str(item) for item in record.get("checked_conditions") or record.get("checked") or [])
        unmet = set(str(item) for item in record.get("unmet_conditions") or record.get("unmet") or [])
        for index, condition in enumerate(required):
            condition_text = str(condition)
            if status == "formed":
                condition_status = "met"
            elif status == "not_formed" and condition_text in unmet:
                condition_status = "not_met"
            elif condition_text in checked:
                condition_status = "met"
            elif condition_text in unmet:
                condition_status = "not_met"
            else:
                condition_status = "unavailable"
            condition_records.append({
                "condition_id": f"{rule_id}:condition:{index + 1}",
                "status": condition_status,
                "chart_fact_ids": _resolve_fact_ids(
                    [e.get("id") or e.get("calculation_reference") for e in evidence], aliases
                ),
            })
        if status in {"not_formed", "partial"}:
            for condition in sorted(unmet - set(map(str, required))):
                condition_records.append({
                    "condition_id": f"{rule_id}:condition:{len(condition_records) + 1}",
                    "status": "not_met",
                    "chart_fact_ids": _resolve_fact_ids([e.get("id") or e.get("calculation_reference") for e in evidence], aliases),
                })
        yoga_fact_ids = _resolve_fact_ids(
            [item.get("id") or item.get("calculation_reference") for item in evidence], aliases
        )
        yoga_status = "present" if status == "formed" else "absent" if status == "not_formed" else "uncertain"
        yogas.append({
            "yoga_id": rule_id,
            "status": yoga_status,
            "rule_ids": [rule_id],
            "chart_fact_ids": yoga_fact_ids,
            "conditions": condition_records,
        })
        add_claim(
            f"yoga:{rule_id}", "yoga_assessment", verdict,
            record.get("summary") or record.get("note") or record.get("title"),
            [record], [rule_id], list(record.get("source_reference_ids") or []),
            "Yoga presence is limited to the complete conditions in the versioned Jyotisha rule; it does not predict an outcome.",
        )

    # Each timing result, including unavailability or no-window, is traceable.
    timing = report.get("executive_reading", {}).get("timing_assessment") or {}
    timing_windows: List[Dict[str, Any]] = []
    for index, event in enumerate(_as_records(timing.get("event_assessments")), start=1):
        event_id = _string(event.get("event_id"), f"event-{index}")
        rule_id = f"timing.event.{_token(event_id)}"
        status = str(event.get("timing_result_status") or "unavailable")
        verdict = "supported" if status == "convergent_symbolic_timing" else "mixed" if status in {"dasha_only_context", "transit_only_context", "separate_contacts_no_convergence"} else "insufficient_data" if "unavailable" in status else "not_supported"
        event_fact_id = f"TIMING-EVENT-{_token(event_id).upper()}"
        event_value = {
            "status": status,
            "candidate_houses": event.get("candidate_houses") or [],
            "period_links": event.get("period_links") or [],
            "transit_windows": (event.get("transit_assessment") or {}).get("windows") or [],
            "convergence": (event.get("dasha_transit_convergence") or {}).get("windows") or [],
        }
        timing_fact_refs = [f"event:{event_id}"]
        timing_fact_refs.extend(
            f"convergence:{event_id}:{window.get('start_date')}:{window.get('end_date')}"
            for window in (event.get("dasha_transit_convergence") or {}).get("windows") or []
        )
        facts_for_event = [{"evidence": [{"id": ref} for ref in timing_fact_refs]}]
        explanation = event.get("timing_result_summary") or event.get("assessment_note") or "No calculated event-specific timing result is available."
        add_claim(
            f"timing:{event_id}", "event_timing", verdict, explanation,
            facts_for_event, [rule_id], [
                f"internal:{event.get('house_rule_version') or timing.get('event_timing_version') or 'timing-method'}:{rule_id}"
            ],
            "A timing association is symbolic and cannot establish an event or real-world outcome.",
        )
        matching_claim_id = f"timing:{event_id}"
        convergence_windows = (event.get("dasha_transit_convergence") or {}).get("windows") or []
        if status == "convergent_symbolic_timing" and convergence_windows:
            for window in convergence_windows:
                timing_windows.append({
                    "status": "calculated",
                    "window_start": window.get("start_date"),
                    "window_end": window.get("end_date"),
                    "evidence_claim_ids": [matching_claim_id],
                    "limitations": [str(window.get("limitations") or "Symbolic timing overlap only; no event is predicted.")],
                })
        elif "unavailable" in status:
            timing_windows.append({
                "status": "unavailable", "window_start": None, "window_end": None,
                "evidence_claim_ids": [matching_claim_id],
                "limitations": [str(event.get("timing_result_summary") or "Required timing calculation is unavailable.")],
            })
        else:
            timing_windows.append({
                "status": "no_window", "window_start": None, "window_end": None,
                "evidence_claim_ids": [matching_claim_id],
                "limitations": [str(event.get("timing_result_summary") or "No event-specific window was calculated.")],
            })

    contacts = _as_records(timing.get("all_items") if isinstance(timing.get("all_items"), list) else timing.get("items"))
    for index, contact in enumerate(contacts, start=1):
        if not contact.get("start_date") or not contact.get("end_date"):
            continue
        claim_id = f"timing-contact:{index}"
        rule_id = f"timing.contact.{index}"
        source = f"internal:{timing.get('timing_method_id') or 'career-timing-engine'}:{rule_id}"
        add_claim(
            claim_id, "timing_contact", "mixed",
            contact.get("plain_interpretation") or "A calculated timing contact is recorded as symbolic context; it does not predict a career event.",
            [{"evidence": [{"id": ref} for ref in [claim_id, *(contact.get("calculation_references") or [])]]}], [rule_id], [source],
            str(contact.get("limitations") or "Calculated contact dates are not event predictions."),
        )
        timing_windows.append({
            "status": "calculated", "window_start": contact["start_date"], "window_end": contact["end_date"],
            "evidence_claim_ids": [claim_id],
            "limitations": _text_list(contact.get("limitations")) or ["A calculated contact is not a prediction of an event."],
        })
    if not timing_windows:
        timing_windows.append({
            "status": "no_window" if str(timing.get("calculation_status") or "").startswith("calculated") else "unavailable",
            "window_start": None, "window_end": None, "evidence_claim_ids": [],
            "limitations": [_string(timing.get("unavailable_reason"), "No relevant timing contact was calculated for the selected horizon.")],
        })

    inference_bundle = report.get("career_inferences") or {}
    for group_name, entries in (inference_bundle.get("groups") or {}).items():
        for inference in entries:
            identity = "inference:" + str(inference["id"])
            rule_id = "career.inference." + str(inference["id"])
            source_id = "internal:" + str(inference_bundle.get("version")) + ":" + rule_id
            record = {
                "rule_id": rule_id, "polarity": "context", "source_reference_ids": [source_id],
                "evidence": [{"id": reference} for reference in inference.get("calculation_references") or []],
            }
            add_claim(
                identity, "career_context_inference",
                "insufficient_data" if inference.get("status") == "unavailable" else
                "mixed" if inference.get("status") == "partial" else "supported",
                inference.get("interpretation"), [record], [rule_id], [source_id],
                "Supported means the contextual reading is linked to calculated evidence; it is not support for a career outcome. "
                + str(inference.get("tradition") or "Selected interpretive method") + ".",
            )
            assessment_claims.setdefault("inference:" + group_name, []).append(identity)

    monthly = report.get("monthly_forecast") or {}
    if not report.get("career_story"):
        for month in monthly.get("months") or []:
            if not month.get("interpretation_paragraphs"):
                continue
            identity = "monthly:month-" + str(month["index"])
            rule_id = "career.monthly.moon_tone"
            source_id = "internal:" + str(monthly.get("label_method_version")) + ":" + rule_id
            text = (month.get("label_heading") or "Career inference") + ": " + month["career_inference_label"] + ". " + month["career_inference_reason"] + " " + " ".join(month["interpretation_paragraphs"])
            refs = ["month:" + str(month["index"]), *(month.get("evidence_ids") or [])]
            record = {"rule_id": rule_id, "polarity": "context", "source_reference_ids": [source_id],
                      "evidence": [{"id": ref} for ref in refs]}
            add_claim(identity, "career_context_monthly", "supported", text, [record], [rule_id], [source_id],
                      "The label summarizes a limited transit check, not a complete career or event verdict.")
            assessment_claims.setdefault("monthly", []).append(identity)

    story = report.get("career_story") or {}
    story_groups = {chapter["id"]: chapter.get("paragraphs") or [] for chapter in story.get("chapters") or []}
    if story:
        story_groups["timing"] = list(story.get("timing_paragraphs") or []) + list(story.get("months") or [])
        story_groups["conclusion"] = [story["conclusion"]]
        story_groups["development_arc"] = story.get("development_arc") or []
        story_groups["work_implications"] = story.get("work_implications") or []
    for group_name, entries in story_groups.items():
        from .career_story import career_story_entry_text

        for entry in entries:
            identity = entry["id"]
            rule_id = "career.story." + identity.removeprefix("story:")
            source_id = "internal:" + str(story["version"]) + ":" + rule_id
            refs = entry.get("calculation_references") or []
            record = {"rule_id": rule_id, "polarity": "context", "source_reference_ids": [source_id],
                      "evidence": [{"id": ref} for ref in refs]}
            add_claim(identity, "career_context_story", "supported" if _resolve_fact_ids(refs, aliases) else "insufficient_data",
                      career_story_entry_text(entry), [record], [rule_id], [source_id],
                      "Connected symbolic interpretation of the cited factors. Coverage is not confirmation of a career outcome.")
            assessment_claims.setdefault("story:" + group_name, []).append(identity)

    event_forecast = report.get("event_forecast") or {}
    for event in event_forecast.get("events") or []:
        for window in event["windows"]:
            rule_id = "career.events." + event["event_id"]
            source_id = "internal:" + event_forecast["version"] + ":" + rule_id
            record = {"rule_id": rule_id, "polarity": "context", "source_reference_ids": [source_id],
                      "evidence": [{"id": window["id"]}, *[{"id": ref} for ref in window["calculation"]["evidence_ids"]]]}
            add_claim(window["id"], "career_event_activation", "insufficient_data" if window["calculation"]["activation"] == "insufficient_data" else "supported",
                      window["calculation"]["label"] + ". " + window["calculation"]["reason"], [record], [rule_id], [source_id],
                      "A calculated astrological activation; no event probability, employer decision or monetary amount is inferred.")
            assessment_claims.setdefault("career_events", []).append(window["id"])
    for reading in event_forecast.get("reading") or []:
        from .career_event_forecast import EVENTS
        rule_id = "career.events.reading." + reading["event_id"]
        source_id = "internal:" + event_forecast["version"] + ":" + rule_id
        refs = ["ruler:" + str(h) for h in EVENTS[reading["event_id"]]["houses"]]
        refs += [item["window_id"] for item in reading["highlights"]]
        refs += [ref for item in reading["highlights"] for ref in (item.get("card") or {}).get("source_evidence_ids", [])]
        record = {"rule_id": rule_id, "polarity": "context", "source_reference_ids": [source_id], "evidence": [{"id": ref} for ref in refs]}
        text = reading["summary"] + " " + " ".join(reading["natal_basis"]) + " " + " ".join(item["label"] + ". " + " ".join(item["paragraphs"]) for item in reading["highlights"])
        identity = "events:reading:" + reading["event_id"]
        add_claim(identity, "career_event_activation", "supported" if _resolve_fact_ids(refs, aliases) else "insufficient_data",
                  text, [record], [rule_id], [source_id], "These are simultaneous symbolic factors, not a guaranteed career outcome.")
        assessment_claims.setdefault("career_events", []).append(identity)

    reader = report.get("reader_content") or {}
    if reader:
        from .career_reader_content import reader_records
        for entry in reader_records(reader):
            identity = entry["id"]
            rule_id = "career.reader." + identity.removeprefix("reader:")
            source_id = "internal:" + reader["version"] + ":" + rule_id
            record = {"rule_id": rule_id, "polarity": "context", "source_reference_ids": [source_id],
                      "evidence": [{"id": ref} for ref in entry["calculation_references"]]}
            add_claim(identity, "career_reader_interpretation", "insufficient_data" if entry["status"] == "unavailable" else "supported",
                      entry["title"] + ". " + " ".join(entry["paragraphs"]), [record], [rule_id], [source_id],
                      "A synthesis of existing chart and timing evidence, with no new success score or event prediction.")
            assessment_claims.setdefault("reader", []).append(identity)
    from .career_monthly_remedies import DEVOTIONAL_REFERENCE
    for month in monthly.get("months") or []:
        for remedy in month.get("remedies") or []:
            rule_id = "career.monthly.optional_remedy"
            source_id = "internal:" + str(monthly.get("remedy_method_version")) + ":" + rule_id
            record = {"rule_id": rule_id, "polarity": "context", "source_reference_ids": [source_id],
                      "evidence": [{"id": ref} for ref in remedy["evidence_ids"]]}
            add_claim(remedy["id"], "optional_symbolic_practice", "supported",
                      remedy["reason"] + " " + remedy["practice"] + " " + remedy["alternative"], [record], [rule_id], [source_id],
                      "An optional editorial practice selected by dated transit pressure, not a calculated treatment or promised result. "
                      + ("Traditional devotional names: " + DEVOTIONAL_REFERENCE if monthly.get("system") == "vedic" else ""))
            assessment_claims.setdefault("monthly_remedies", []).append(remedy["id"])

    rules = list(dict.fromkeys(
        [claim_rule for claim in claims for claim_rule in claim["rule_ids"]]
        + yoga_rule_ids
    ))
    # Preserve only allowlisted rule IDs with a documented bibliography or a
    # concrete versioned internal rule source. No invented verse citation.
    allowed_sources = list(dict.fromkeys(source_refs))
    for rule_id in rules:
        if rule_sources.get(rule_id):
            continue
        if rule_id.startswith("timing.event."):
            rule_sources[rule_id] = [f"internal:{timing.get('event_timing_version') or 'timing-method'}:{rule_id}"]
        elif rule_id in yoga_rule_ids:
            rule_sources[rule_id] = [f"internal:{yoga_assessment.get('version') or 'career-yoga-method'}:{rule_id}"]
        else:
            rule_sources[rule_id] = [f"internal:{versions[0]}:{rule_id}"]
    for rule_id in rules:
        if not rule_sources.get(rule_id):
            if rule_id.startswith("timing.event."):
                rule_sources[rule_id] = [f"internal:{timing.get('event_timing_version') or 'timing-method'}:{rule_id}"]
            elif rule_id in yoga_rule_ids:
                rule_sources[rule_id] = [f"internal:{yoga_assessment.get('version') or 'career-yoga-method'}:{rule_id}"]
            else:
                rule_sources[rule_id] = [f"internal:{versions[0]}:{rule_id}"]
        if not any(item.startswith("internal:") for item in rule_sources[rule_id]):
            # The rule ID is still traceable to its own stable reference list.
            pass
    allowed_sources = list(dict.fromkeys(allowed_sources + [
        item for sources in rule_sources.values() for item in sources if item.startswith("internal:")
    ]))
    return claims, assessment_claims, rules, allowed_sources, yogas, timing_windows, rule_sources


def _assessment_for(report: Dict[str, Any], scope: str, archetype_id: str) -> Optional[Dict[str, Any]]:
    assessment = report.get("career_signature_assessment") or {}
    key = "profession_assessments" if scope == "profession" else "achievement_assessments"
    return next((item for item in _as_records(assessment.get(key)) if item.get("archetype_id") == archetype_id), None)


def _clean_text(value: Any, fallback: str) -> str:
    text = _string(value, fallback)
    return text if text.strip() else fallback


def _section(
    section_id: str, title: str, body: str, source_kind: str,
    refs: Sequence[str], claims: Sequence[str] = (), disclaimer: Optional[str] = None,
) -> Dict[str, Any]:
    return {
        "section_id": section_id,
        "title": title,
        "body": _clean_text(body, f"{title} information is unavailable for this report."),
        "source_kind": source_kind,
        "technical_evidence_refs": list(dict.fromkeys(str(ref) for ref in refs if ref)),
        "claims": list(dict.fromkeys(str(claim) for claim in claims if claim)),
        "disclaimer": disclaimer,
    }


def _context_facts(context: Dict[str, Any], report: Dict[str, Any]) -> List[Dict[str, Any]]:
    values = []
    for key, value in (context or {}).items():
        if value in (None, "", [], {}):
            continue
        try:
            safe_value = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
        except (TypeError, ValueError):
            safe_value = str(value)
        values.append({
            "fact_id": f"CTX-{_token(key).upper()}", "field": str(key),
            "value": safe_value[:2000], "source": "user_supplied",
        })
    if not values:
        values.append({
            "fact_id": "CTX-NO-PROFESSIONAL-CONTEXT", "field": "professional_context",
            "value": "No professional context was supplied in this request.", "source": "system_observation",
        })
    return values


def _report_sections(
    forecast: Dict[str, Any], report: Dict[str, Any], context_facts: List[Dict[str, Any]],
    chart_facts: List[Dict[str, Any]], claims: List[Dict[str, Any]],
    assessment_claims: Dict[str, List[str]],
) -> List[Dict[str, Any]]:
    reading = report.get("executive_reading") or {}
    context_ids = [item["fact_id"] for item in context_facts]
    chart_ids = [item["fact_id"] for item in chart_facts]
    claim_ids = [item["claim_id"] for item in claims]
    astro_refs = chart_ids or ["REPORT-CHART-STATUS"]
    if not chart_ids:
        chart_facts.append({
            "fact_id": "REPORT-CHART-STATUS", "chart": "D1", "kind": "availability",
            "subject": "D1 chart data", "calculation_source": "chart-pipeline-status",
            "value": {"status": "unavailable"}, "evidence_ids": [],
        })
        astro_refs = ["REPORT-CHART-STATUS"]

    goal_claims = assessment_claims.get("profession", []) + assessment_claims.get("achievement", [])
    timing_claims = [item["claim_id"] for item in claims if item["claim_type"] in {"event_timing", "timing_contact"}]
    yoga_claims = [item["claim_id"] for item in claims if item["claim_type"] == "yoga_assessment"]
    sections = [
        _section(
            "01_executive_reading", "Executive Career Reading",
            _clean_text(reading.get("conclusion") or reading.get("executive_answer"), report.get("executive_summary") or "No executive interpretation is available."),
            "astrological", astro_refs + goal_claims, goal_claims,
        ),
        _section(
            "02_natal_foundations", "Natal Foundations",
            f"The listed D1 positions and house placements are copied from the configured chart calculation. {len([fact for fact in chart_facts if fact.get('chart') == 'D1'])} calculated chart facts are available for this report.",
            "astrological", astro_refs,
        ),
        _section(
            "03_professional_identity", "Professional Identity",
            " ".join(filter(None, [
                _string(report.get("work_style")),
                " ".join(str(item.get("strength") or "") for item in _as_records(report.get("top_strengths"))),
                " ".join(str(item.get("challenge") or "") for item in _as_records(report.get("blind_spots"))),
            ])) or "The available chart factors are shown with their selected traditional interpretations.",
            "astrological", astro_refs + goal_claims, goal_claims,
        ),
        _section(
            "04_career_astrology", "Career Astrology and Timing",
            " ".join(filter(None, [
                _string(reading.get("alignment_rationale")),
                _string((reading.get("timing_assessment") or {}).get("unavailable_reason")),
                " ".join(str(item.get("timing_result_summary") or "") for item in _as_records((reading.get("timing_assessment") or {}).get("event_assessments"))),
            ])) or "No calculated career timing result is available for the selected horizon.",
            "astrological", astro_refs + timing_claims + yoga_claims, timing_claims + yoga_claims,
        ),
        _section(
            "05_career_pathways", "Career Pathways",
            " ".join(
                f"{item.get('title', 'Path')}: {item.get('description', '')} {item.get('decision_check', '')}"
                for item in _as_records(report.get("choices"))
            ) or "No career-path comparison content is available.",
            "self_reported", context_ids + astro_refs, goal_claims,
        ),
        _section(
            "06_career_capital", "Career Capital and Mobility",
            " ".join(str(value) for value in (report.get("advancement") or {}).values() if isinstance(value, str))
            or "Career and resource themes are presented only where the calculated chart data supports them.",
            "astrological", astro_refs + claim_ids, claim_ids,
        ),
        _section(
            "07_planning_horizon", "Planning Horizon",
            " ".join(str(item.get("quarter") or item.get("range") or "") + ": " + str(item.get("action") or "") for item in _as_records((report.get("visuals") or {}).get("roadmap")))
            or _string(report.get("near_term_focus"), "No planning horizon was supplied; no dated career plan is assigned."),
            "self_reported", context_ids, (),
        ),
        _section(
            "08_personalized_action_plan", "Personalized Action Plan",
            " ".join(str(value) for key, value in (report.get("plan") or {}).items() if isinstance(value, str))
            or "No practical action plan was supplied for this report.",
            "self_reported", context_ids, (),
        ),
        _section(
            "09_career_aptitude", "Career Aptitude Synthesis",
            _string((report.get("career_aptitude") or {}).get("summary") or report.get("executive_summary"), "The aptitude assessment is unavailable."),
            "astrological", astro_refs + goal_claims + claim_ids, goal_claims + claim_ids,
        ),
        _section(
            "10_methodology_appendix", "Methodology and Appendix",
            " ".join(filter(None, [
                _string(report.get("methodology_limit")),
                _string(reading.get("methodology_limit")),
                _string(report.get("professional_context_note")),
            ])) or "This report uses the configured chart calculation and selected interpretation rules.",
            "methodology", astro_refs + context_ids,
            (),
            "Astrological associations are symbolic interpretations, not scientifically validated career predictions.",
        ),
    ]
    return sections


def build_career_report_v1(
    forecast: Dict[str, Any], report: Dict[str, Any], chart_input: Dict[str, Any],
    professional_context: Optional[Dict[str, Any]] = None, narrative_model: Optional[str] = None,
    narrative_temperature: Optional[float] = None,
) -> Dict[str, Any]:
    """Build a strict report envelope from the already-calculated report data."""
    if (report.get("monthly_forecast") or {}).get("system") == "vedic":
        from .career_vedic_english import validate_vedic_months
        validate_vedic_months(report["monthly_forecast"], forecast.get("career_profile") or {}, forecast.get("career_chart") or {})
    chart_facts, aliases = _chart_facts(forecast, report)
    # Alias normalization uses actual chart facts only. A timing record is
    # attached below as a calculated record, not inferred from the goal text.
    timing_record = (report.get("executive_reading") or {}).get("timing_assessment") or {}
    contacts = _as_records(timing_record.get("all_items") if isinstance(timing_record.get("all_items"), list) else timing_record.get("items"))
    for index, contact in enumerate(contacts, start=1):
        if not contact.get("start_date") or not contact.get("end_date"):
            continue
        is_transit = "transit" in str(contact.get("technique") or timing_record.get("technique") or "").casefold() and contact.get("period_level") is None
        fact_id = f"{'TRANSIT' if is_transit else 'DASHA'}-CONTACT-{index:03d}"
        ref = f"timing-contact:{index}"
        chart_facts.append({
            "fact_id": fact_id, "chart": "transit" if is_transit else "dasha",
            "kind": "calculated_transit_window" if is_transit else "vimshottari_period",
            "subject": _string(contact.get("planet_or_point"), "calculated timing contact"),
            "calculation_source": _string(contact.get("technique") or timing_record.get("technique"), "career-timing-engine"),
            "value": {key: contact[key] for key in ("start_date", "end_date", "start_utc", "end_utc", "transit_body", "natal_factor", "aspect", "orb", "exact_calculation", "period_level", "planet_or_point", "limitations") if key in contact},
            "evidence_ids": [ref],
        })
        aliases.setdefault(_token(ref), []).append(fact_id)
    for index, event in enumerate(_as_records(timing_record.get("event_assessments")), start=1):
        event_id = _string(event.get("event_id"), str(index))
        chart_facts.append({
            "fact_id": f"TIMING-EVENT-{_token(event_id).upper()}", "chart": "dasha",
            "kind": "event_timing_result", "subject": event_id,
            "calculation_source": _string(timing_record.get("event_timing_version"), "career-timing-engine"),
            "value": {"status": event.get("timing_result_status"), "candidate_houses": event.get("candidate_houses") or [],
                      "window_start": timing_record.get("window_start"), "window_end": timing_record.get("window_end")},
            "evidence_ids": [f"event:{event_id}"],
        })
        aliases.setdefault(_token(f"event:{event_id}"), []).append(f"TIMING-EVENT-{_token(event_id).upper()}")
        for period_index, period in enumerate(_as_records(event.get("period_links")), start=1):
            calc = period.get("period_calculation_reference")
            if not calc:
                continue
            fact_id = f"DASHA-{index:02d}-{int(period.get('level') or 0):02d}-{period_index:03d}-{_token(period.get('lord')).upper()}"
            chart_facts.append({
                "fact_id": fact_id, "chart": "dasha", "kind": "vimshottari_period",
                "subject": _string(period.get("lord"), "period lord"),
                "calculation_source": _string(timing_record.get("event_timing_version"), "career-timing-engine"),
                "value": {key: period.get(key) for key in ("level", "mahadasha", "antardasha", "pratyantardasha", "start_date", "end_date", "start_utc", "end_utc", "period_relevance") if key in period},
                "evidence_ids": [str(calc)],
            })
            aliases.setdefault(_token(calc), []).append(fact_id)
        for trans_index, window in enumerate(_as_records((event.get("transit_assessment") or {}).get("windows")), start=1):
            references = list(window.get("calculation_references") or [])
            fact_id = f"TRANSIT-{index:02d}-{trans_index:02d}-{_token(window.get('transit_body')).upper()}"
            chart_facts.append({
                "fact_id": fact_id, "chart": "transit", "kind": "calculated_transit_window",
                "subject": _string(window.get("transit_body"), "transit"),
                "calculation_source": _string(window.get("technique"), "configured-transit-method"),
                "value": {key: window.get(key) for key in ("start_date", "end_date", "transit_body", "target", "relation", "exact_calculation", "limitations") if key in window},
                "evidence_ids": references,
            })
            for reference in references:
                if str(reference).startswith("transit:"):
                    aliases.setdefault(_token(reference), []).append(fact_id)
        for convergence_index, window in enumerate(_as_records((event.get("dasha_transit_convergence") or {}).get("windows")), start=1):
            convergence_ref = f"convergence:{event_id}:{window.get('start_date')}:{window.get('end_date')}"
            fact_id = f"CONVERGENCE-{index:02d}-{convergence_index:02d}"
            chart_facts.append({
                "fact_id": fact_id, "chart": "transit", "kind": "dasha_transit_convergence_window",
                "subject": event_id,
                "calculation_source": _string(window.get("method") or timing_record.get("timing_method_id"), "configured-timing-method"),
                "value": {key: window.get(key) for key in ("start_date", "end_date", "period_links", "transit_windows", "limitations") if key in window},
                "evidence_ids": [convergence_ref],
            })
            aliases.setdefault(_token(convergence_ref), []).append(fact_id)

    if report.get("monthly_forecast"):
        # The selected-horizon story retains every calculated monthly contact and
        # interval, including contacts absent from the executive selection.
        monthly = report.get("monthly_forecast") or {}
        for index, contact in enumerate(_as_records(monthly.get("evidence")), start=1):
            fact_id = f"TRANSIT-MONTHLY-{index:03d}"
            # A natal planet reference must still resolve to the natal planet,
            # not every future window that happens to involve it.
            refs = [contact["id"], *(ref for ref in contact.get("calculation_references") or [] if str(ref).startswith("transit:"))]
            is_period = contact.get("theme") == "period_context"
            chart_facts.append({
                "fact_id": fact_id, "chart": "dasha" if is_period else "transit",
                "kind": "vimshottari_period" if is_period else "calculated_transit_window",
                "subject": (str(contact.get("lord")) + " period" if contact.get("theme") == "period_context" else
                            str(contact.get("transit_body")) + " " + str(contact.get("relation")) + " natal " + str(contact.get("target"))),
                "calculation_source": _string(contact.get("technique"), "career-monthly-engine"),
                "value": {**contact, "natal_factor": contact.get("target"), "aspect": contact.get("relation")},
                "evidence_ids": refs,
            })
            for ref in refs:
                aliases.setdefault(_token(ref), []).append(fact_id)
        for month in _as_records(monthly.get("months")):
            fact_id = f"TRANSIT-MONTH-{month['index']:02d}"
            chart_facts.append({"fact_id": fact_id, "chart": "transit", "kind": "monthly_interval",
                                "subject": "Month " + str(month["index"]), "calculation_source": _string(monthly.get("version")),
                                "value": {key: month[key] for key in ("start_date", "end_date", "status", "evidence_ids", "career_inference_label", "career_inference_reason", "label_heading", "transit_day_breakdown") if key in month},
                                "evidence_ids": ["month:" + str(month["index"])]})
            aliases.setdefault(_token("month:" + str(month["index"])), []).append(fact_id)

    event_forecast = report.get("event_forecast") or {}
    for prefix, values in (("TRANSIT-EVENT", event_forecast.get("contacts") or []), ("DASHA-EVENT", event_forecast.get("periods") or [])):
        for i, value in enumerate(values, 1):
            fact_id = prefix + "-" + str(i)
            chart_facts.append({"fact_id": fact_id, "chart": "transit" if prefix.startswith("TRANSIT") else "dasha",
                                "kind": "calculated_transit_window" if prefix.startswith("TRANSIT") else "vimshottari_period",
                                "subject": value.get("transit_body") or value.get("lord"),
                                "calculation_source": event_forecast["version"],
                                "value": {**value, "natal_factor": value.get("target"), "aspect": value.get("relation")},
                                "evidence_ids": [value["id"]]})
            aliases.setdefault(_token(value["id"]), []).append(fact_id)
    complementary_methods = (event_forecast.get("complementary_timing") or {}).get("methods") or {}
    complementary_kinds = {
        "secondary_progressions": ("PROGRESSION", "secondary_progression_contact"),
        "solar_arcs": ("SOLAR-ARC", "solar_arc_contact"),
    }
    for method_key, (prefix, kind) in complementary_kinds.items():
        evidence = complementary_methods.get(method_key) or {}
        for index, value in enumerate(evidence.get("contacts") or [], 1):
            fact_id = f"CAREER-{prefix}-{index:03d}"
            chart_facts.append({"fact_id": fact_id, "chart": "transit", "kind": kind,
                                "subject": str(value.get("moving_point")) + " " + str(value.get("aspect")) + " natal " + str(value.get("natal_target")),
                                "calculation_source": _string(event_forecast.get("complementary_timing", {}).get("version"), "career-complementary-timing"),
                                "value": value, "evidence_ids": [value.get("id")] if value.get("id") else []})
            if value.get("id"):
                aliases.setdefault(_token(value["id"]), []).append(fact_id)
    solar_return_evidence = complementary_methods.get("solar_returns") or {}
    for index, value in enumerate(solar_return_evidence.get("returns") or [], 1):
        fact_id = f"CAREER-SOLAR-RETURN-{index:03d}"
        chart_facts.append({"fact_id": fact_id, "chart": "transit", "kind": "solar_return_snapshot",
                            "subject": "Solar return " + str(value.get("year")),
                            "calculation_source": _string(event_forecast.get("complementary_timing", {}).get("version"), "career-complementary-timing"),
                            "value": value, "evidence_ids": []})
    profection_evidence = complementary_methods.get("annual_profections") or {}
    for index, value in enumerate(profection_evidence.get("periods") or [], 1):
        fact_id = f"CAREER-ANNUAL-PROFECTION-{index:03d}"
        chart_facts.append({"fact_id": fact_id, "chart": "transit", "kind": "annual_profection_period",
                            "subject": f"Age {value.get('age')} whole-sign house {value.get('house')} profection",
                            "calculation_source": _string(event_forecast.get("complementary_timing", {}).get("version"), "career-complementary-timing"),
                            "value": value, "evidence_ids": [value.get("id")] if value.get("id") else []})
        if value.get("id"):
            aliases.setdefault(_token(value["id"]), []).append(fact_id)
    for event in event_forecast.get("events") or []:
        for i, window in enumerate(event["windows"], 1):
            fact_id = "TRANSIT-EVENT-INTERVAL-" + event["event_id"] + "-" + str(i)
            chart_facts.append({"fact_id": fact_id, "chart": "transit", "kind": "event_activation_interval",
                                "subject": event["event_id"], "calculation_source": event_forecast["version"],
                                "value": window, "evidence_ids": [window["id"]]})
            aliases.setdefault(_token(window["id"]), []).append(fact_id)

    claims, assessment_claims, rule_ids, source_refs, yogas, timing_windows, rule_reference_map = _build_claims(report, aliases)
    # _build_claims uses temporary derived data only when needed; chart facts
    # remain directly sourced from the calculator and timing engine.
    all_claim_ids = [claim["claim_id"] for claim in claims]
    for window in timing_windows:
        window["evidence_claim_ids"] = [item for item in window["evidence_claim_ids"] if item in all_claim_ids]

    ranking = _as_records((report.get("career_signature_assessment") or {}).get("chart_archetype_ranking"))
    career_archetypes = []
    for item in ranking:
        archetype_id = _string(item.get("archetype_id"))
        if not archetype_id:
            continue
        claim_id = f"ranking:{archetype_id}"
        matched_rules = [str(value) for value in item.get("matched_rule_ids") or []]
        partial_rules = [str(value) for value in item.get("partial_rule_ids") or []]
        contrary_rules = [str(value) for value in item.get("contrasting_rule_ids") or []]
        non_prominent_rules = [str(value) for value in item.get("non_prominent_rule_ids") or []]
        claim_rules = list(dict.fromkeys(matched_rules + partial_rules + contrary_rules + non_prominent_rules))
        refs = _resolve_fact_ids(item.get("fact_ids") or [], aliases)
        internal_source = f"internal:{(report.get('career_signature_assessment') or {}).get('signature_version') or 'career-signatures'}:ranking:{archetype_id}"
        for rule_id in claim_rules:
            rule_reference_map.setdefault(rule_id, [])
            if not rule_reference_map[rule_id]:
                rule_reference_map[rule_id] = [f"internal:{_string((report.get('career_signature_assessment') or {}).get('signature_version'), 'career-signatures')}:{rule_id}"]
        ranking_sources = list(dict.fromkeys(
            [source for rule_id in claim_rules for source in rule_reference_map.get(rule_id, [])]
        )) or [internal_source]
        if not any(claim.get("claim_id") == claim_id for claim in claims):
            rank_verdict = _verdict(item.get("alignment_category"))
            claims.append({
                "claim_id": claim_id,
                "claim_type": "chart_only_archetype_ranking",
                "verdict": rank_verdict,
                "chart_fact_ids": refs,
                "rule_ids": claim_rules,
                "supporting_rule_ids": list(dict.fromkeys(matched_rules + partial_rules)),
                "contrary_rule_ids": contrary_rules,
                "chart_scope": _scope_for_fact_ids(refs),
                "explanation": _string(item.get("alignment_rationale") or item.get("rationale"), "The chart-only ranking follows the fixed configured signature rules."),
                "uncertainty": "A traditional symbolic comparison; it is not an empirical career ranking or probability.",
                "tradition_source_or_internal_rule_ref": ranking_sources[0],
                "source_reference_ids": ranking_sources,
            })
        career_archetypes.append({"id": archetype_id, "verdict": _verdict(item.get("alignment_category")), "evidence_claim_ids": [claim_id]})

    for item in _as_records((report.get("career_signature_assessment") or {}).get("achievement_assessments")):
        archetype_id = _string(item.get("archetype_id"))
        claim_id = f"achievement:{archetype_id}"
        if archetype_id and not any(claim.get("claim_id") == claim_id for claim in claims):
            # Achievement claims were already built above under this stable ID.
            continue
        if archetype_id:
            career_archetypes.append({"id": f"achievement:{archetype_id}", "verdict": _verdict(item.get("alignment_category")), "evidence_claim_ids": [claim_id]})

    # Ranking claims were added after the first pass; make the allowlist reflect
    # the complete, ordered claim array before selecting goal-specific claims.
    all_claim_ids = [claim["claim_id"] for claim in claims]

    # Create dimension-specific claim IDs from the aptitude records. They reuse
    # the same rule and fact allowlists as the underlying archetype assessments.
    aptitude = report.get("career_aptitude") or {}
    dimensions = aptitude.get("dimensions") or {}
    required_dimensions = {
        "authority": "authority_and_advancement",
        "earnings": "financial_potential",
        "stability": "stability_vs_transformation",
        "entrepreneurship": "stability_vs_transformation",
        "specialization": "archetype_comparison",
    }
    career_dimensions: Dict[str, Dict[str, Any]] = {}
    for display_key, source_key in required_dimensions.items():
        item = dimensions.get(source_key) or {}
        assessments = _as_records(item.get("assessments"))
        assessments += [candidate for candidate in (item.get("assessment"), item.get("stability_assessment"), item.get("transition_assessment"), item.get("independent_path_assessment")) if isinstance(candidate, dict)]
        if display_key == "stability":
            assessments = [item["stability_assessment"]] if isinstance(item.get("stability_assessment"), dict) else []
        elif display_key == "entrepreneurship":
            assessments = [item["independent_path_assessment"]] if isinstance(item.get("independent_path_assessment"), dict) else []
        elif display_key == "specialization":
            assessments = [candidate for candidate in assessments if candidate.get("archetype_id") in {
                "science_research", "technology_engineering", "skilled_professions_independent_practice",
            }]
        assessment_categories = [_verdict(candidate.get("alignment_category") or candidate.get("status")) for candidate in assessments]
        dim_verdict = _aggregate_verdicts(assessment_categories)
        linked_claims = [
            f"aptitude:{candidate.get('assessment_key')}" for candidate in assessments
            if candidate.get("assessment_key") and f"aptitude:{candidate.get('assessment_key')}" in all_claim_ids
        ]
        if not linked_claims:
            dim_verdict = "insufficient_data"
        explanation = (
            _string(item.get("interpretation") or item.get("summary") or item.get("d10_note"), f"The configured {display_key} assessment is shown with its calculated evidence.")
            if assessments else f"No configured chart assessment is available for {display_key}."
        )
        career_dimensions[display_key] = {
            "verdict": dim_verdict,
            "evidence_claim_ids": linked_claims,
            "explanation": explanation,
        }

    raw_context = professional_context or {}
    context_facts = _context_facts(raw_context, report)
    context_ids = {item["fact_id"] for item in context_facts}
    goal = next((raw_context[key] for key in (
        "primary_aspiration", "desired_profession", "desired_role", "target_role", "target_profession", "preferred_path",
    ) if isinstance(raw_context.get(key), str) and raw_context[key].strip()), None)
    selected_profession = _assessment_for(
        report, "profession",
        _string(((report.get("career_normalization") or {}).get("target_career_archetypes") or [None])[0]),
    )
    if selected_profession is None:
        selected_profession = next(iter(_as_records((report.get("career_signature_assessment") or {}).get("profession_assessments"))), None)
    selected_achievement = next(iter(_as_records((report.get("career_signature_assessment") or {}).get("achievement_assessments"))), None)
    selected_profession_verdict = _verdict((selected_profession or {}).get("alignment_category"))
    selected_achievement_verdict = _verdict((selected_achievement or {}).get("alignment_category")) if selected_achievement else "insufficient_data"
    goal_claim_ids = []
    if selected_profession and f"profession:{selected_profession.get('archetype_id')}" in all_claim_ids:
        goal_claim_ids.append(f"profession:{selected_profession.get('archetype_id')}")
    if selected_achievement and f"achievement:{selected_achievement.get('archetype_id')}" in all_claim_ids:
        goal_claim_ids.append(f"achievement:{selected_achievement.get('archetype_id')}")
    if not goal_claim_ids and career_archetypes:
        goal_claim_ids.append(career_archetypes[0]["evidence_claim_ids"][0])

    probability_requested = any(
        re.search(r"\b(?:probability|percentage|percent|likelihood|chance)\b", str(value), re.I)
        for value in [goal, *(raw_context.get("career_questions") or [])]
        if value
    )
    executive_reading = report.get("executive_reading") or {}
    summary_text = _clean_text(
        executive_reading.get("executive_answer") or executive_reading.get("conclusion") or report.get("executive_summary"),
        "No executive assessment could be prepared from the available chart facts.",
    )
    if probability_requested:
        summary_text += " No calibrated empirical probability of career success is available; symbolic alignment is not a percentage chance."
    main_claim_ids = [item for item in goal_claim_ids if item in all_claim_ids]
    if not main_claim_ids:
        # Reports without supplied goals still show an explicitly non-personal
        # chart baseline; this is a method statement, not an ambition claim.
        main_claim_ids = [career_archetypes[0]["evidence_claim_ids"][0]] if career_archetypes else all_claim_ids[:1]
    summary_verdict = _verdict(executive_reading.get("alignment"))
    if not goal:
        summary_verdict = "insufficient_data"

    settings = {
        "system": chart_input.get("system"),
        "zodiac": (executive_reading.get("chart_method") or {}).get("zodiac"),
        "house_system": (executive_reading.get("chart_method") or {}).get("house_system"),
        "ayanamsha": (executive_reading.get("chart_method") or {}).get("ayanamsha_used"),
        "birth": {
            "date": chart_input.get("date"),
            "time": chart_input.get("time"),
            "time_known": chart_input.get("time_known", True),
            "birth_time_precision": chart_input.get("birth_time_precision"),
            "birth_time_uncertainty_minutes": chart_input.get("birth_time_uncertainty_minutes"),
        },
        "location": {
            key: (chart_input.get("place") or {}).get(key)
            for key in ("lat", "lon", "tz")
        },
        "chart_options": chart_input.get("options") or {},
        "calculation_metadata": forecast.get("calculation_metadata") or {},
        "career_signature_version": (report.get("career_signature_assessment") or {}).get("signature_version"),
        "career_matcher_version": (report.get("career_signature_assessment") or {}).get("matcher_version"),
        "career_yoga_version": (report.get("career_yoga_assessment") or {}).get("version"),
        "divisional_chart_version": (report.get("divisional_charts") or {}).get("method_version"),
        "timing_method": (report.get("executive_reading") or {}).get("timing_assessment", {}).get("timing_method_id"),
    }
    # This fingerprint is deliberately goal- and timing-independent. A changed
    # aspiration must not rewrite the natal evidence baseline.
    trace_rule_ids = list(dict.fromkeys(
        [rule_id for claim in claims for rule_id in claim.get("rule_ids", [])]
        + [rule_id for record in yogas for rule_id in record["rule_ids"]]
    ))
    allowed_sources = list(dict.fromkeys(source_refs))
    for claim in claims:
        internal_ref = claim.get("tradition_source_or_internal_rule_ref")
        if internal_ref and internal_ref.startswith("internal:") and internal_ref not in allowed_sources:
            allowed_sources.append(internal_ref)
    signature_version = _string((report.get("career_signature_assessment") or {}).get("signature_version"), "career-signatures")
    for rule_id in trace_rule_ids:
        if not rule_reference_map.get(rule_id):
            rule_reference_map[rule_id] = [f"internal:{signature_version}:{rule_id}"]
        allowed_sources.extend(source for source in rule_reference_map[rule_id] if source not in allowed_sources)

    sections = _report_sections(forecast, report, context_facts, chart_facts, claims, assessment_claims)
    inference_groups = (report.get("career_inferences") or {}).get("groups") or {}
    inference_section_groups = {
        "03_professional_identity": ["planets", "combinations"],
        "04_career_astrology": ["nodes", "supplementary", "conditions", "nakshatras", "divisional", "yogas"],
        "05_career_pathways": ["pathways"], "06_career_capital": ["topics"],
        "09_career_aptitude": ["synthesis"],
    }
    for section in sections:
        entries = [entry for group in inference_section_groups.get(section["section_id"], [])
                   for entry in inference_groups.get(group) or []]
        if entries:
            section["body"] = "\n\n".join(
                entry["title"] + ". " + entry["interpretation"] + " " + entry["career_implication"]
                for entry in entries
            )
            inference_ids = ["inference:" + str(entry["id"]) for entry in entries]
            section["claims"] = inference_ids
            section["technical_evidence_refs"] = inference_ids
    if assessment_claims.get("monthly"):
        section = next(s for s in sections if s["section_id"] == "04_career_astrology")
        section["body"] += "\n\n" + "\n\n".join(claim["explanation"] for claim in claims if claim["claim_id"] in assessment_claims["monthly"])
        section["claims"].extend(assessment_claims["monthly"])
        section["technical_evidence_refs"].extend(assessment_claims["monthly"])
    story = report.get("career_story") or {}
    story_chapters = {chapter["id"]: chapter["paragraphs"] for chapter in story.get("chapters") or []}
    if story:
        story_chapters["timing"] = list(story.get("timing_paragraphs") or []) + list(story.get("months") or [])
        story_chapters["conclusion"] = [story["conclusion"]]
        story_chapters["development_arc"] = story.get("development_arc") or []
        story_chapters["work_implications"] = story.get("work_implications") or []
        section_groups = {
            "03_professional_identity": ["identity", "authority", "thinking"],
            "04_career_astrology": ["nodes", "chiron", "integration", "timing"],
            "05_career_pathways": ["pathways"],
            "06_career_capital": ["livelihood", "relationships", "knowledge"],
            "09_career_aptitude": ["conclusion"],
            "07_planning_horizon": ["development_arc"],
            "08_personalized_action_plan": ["work_implications"],
        }
        for section in sections:
            entries = [entry for group in section_groups.get(section["section_id"], []) for entry in story_chapters.get(group) or []]
            if entries:
                from .career_story import career_story_entry_text

                section["body"] = "\n\n".join(career_story_entry_text(entry) for entry in entries)
                section["claims"] = [entry["id"] for entry in entries]
                section["technical_evidence_refs"] = list(section["claims"])
                section["source_kind"] = "astrological"
    reader = report.get("reader_content") or {}
    if reader:
        replacements = {"09_career_aptitude": reader["summary"]["cards"]}
        if report.get("is_vedic") or not report.get("career_story"):
            replacements["07_planning_horizon"] = reader["planning"]["phases"]
        for section in sections:
            if section["section_id"] in replacements:
                entries = replacements[section["section_id"]]
                section["body"] = "\n\n".join(
                    entry["title"] + ". " + " ".join(entry["paragraphs"])
                    + ((" " + str(entry["llm_interpretation"])) if entry.get("llm_interpretation") else "")
                    for entry in entries
                )
                # Keep contextual career suggestions and next steps in the
                # reader-facing synthesis, but do not label them as chart
                # claims when they have no calculated references.
                claim_entries = [entry for entry in entries if entry.get("status") != "context_only"]
                section["claims"] = [entry["id"] for entry in claim_entries]
                section["technical_evidence_refs"] = list(section["claims"])
                section["source_kind"] = "astrological"
            if section["section_id"] == "05_career_pathways":
                entries = reader["fields"]["cards"]
                section["body"] += "\n\n" + "\n\n".join(entry["title"] + ". " + " ".join(entry["paragraphs"]) for entry in entries)
                section["claims"].extend(entry["id"] for entry in entries)
                section["technical_evidence_refs"].extend(entry["id"] for entry in entries)
            if section["section_id"] == "08_personalized_action_plan" and (report.get("is_vedic") or not report.get("career_story")):
                section["body"] = "Monthly remedies are optional symbolic practices. Follow their dated guidance if it fits your beliefs."
                section["claims"] = list(assessment_claims.get("monthly_remedies") or [])
                section["technical_evidence_refs"] = list(section["claims"])
                section["source_kind"] = "astrological"
        if assessment_claims.get("monthly_remedies"):
            section = next(s for s in sections if s["section_id"] == "04_career_astrology")
            remedy_claims = assessment_claims["monthly_remedies"]
            section["body"] += "\n\n" + "\n\n".join(c["explanation"] for c in claims if c["claim_id"] in remedy_claims)
            section["claims"].extend(remedy_claims)
            section["technical_evidence_refs"].extend(remedy_claims)
    if assessment_claims.get("career_events"):
        section = next(s for s in sections if s["section_id"] == "04_career_astrology")
        identities = assessment_claims["career_events"]
        section["body"] += "\n\n" + "\n\n".join(c["explanation"] for c in claims if c["claim_id"] in identities)
        section["claims"].extend(identities)
        section["technical_evidence_refs"].extend(identities)
    claim_by_id = {item["claim_id"]: item for item in claims}
    for section in sections:
        section["claims"] = [item for item in section["claims"] if item in claim_by_id]
        # Keep references strictly inside the generated allowlist.
        section["technical_evidence_refs"] = [
            ref for ref in section["technical_evidence_refs"]
            if ref in {fact["fact_id"] for fact in chart_facts} | context_ids | set(claim_by_id)
        ]
        if not section["technical_evidence_refs"]:
            fallback = chart_facts[0]["fact_id"] if chart_facts else next(iter(context_ids))
            section["technical_evidence_refs"] = [fallback]

    birth_time_warning = (
        "Birth time was marked unknown; house, angle, D9/D10 ascendant and time-dependent conclusions are limited."
        if not chart_input.get("time_known", True) else
        (
            f"The supplied clock time is marked {chart_input.get('birth_time_precision')} by the caller. "
            "House-dependent factors use that time; its accuracy was not independently verified."
            if chart_input.get("birth_time_precision") in {"verified", "approximate"}
            else "A clock time was supplied and is used for point-time house and angle calculations, but its accuracy was not specified."
        )
    )
    limitations = _text_list((report.get("executive_reading") or {}).get("interpretation_limits"))
    limitations += _text_list(((report.get("executive_reading") or {}).get("timing_assessment") or {}).get("limitations"))
    limitations += _text_list(report.get("limitations"))
    limitations = list(dict.fromkeys(str(value) for value in limitations if value)) or [
        "Traditional astrological associations are symbolic and are not scientifically validated career predictions."
    ]
    all_claim_ids = [item["claim_id"] for item in claims]
    contract = {
        "brand": "WhatHoroscope",
        "report_type": "career",
        "schema_version": CAREER_REPORT_SCHEMA_VERSION,
        "chart_metadata": {
            "birth_time_precision": _birth_precision(chart_input),
            "settings_hash": _canonical_hash(settings),
            "astrological_system": _string(settings.get("system"), "unknown"),
            "zodiac": _string(settings.get("zodiac"), "unknown"),
            "house_system": settings.get("house_system"),
            "ayanamsha": settings.get("ayanamsha"),
            "chart_availability": {
                "d1": "calculated" if any(item.get("chart") == "D1" and item.get("kind") != "availability" for item in chart_facts) else "unavailable",
                "d9": "not_applicable" if str(settings.get("system")).casefold() != "vedic" else "calculated" if any(item.get("chart") == "D9" for item in chart_facts) else "unavailable",
                "d10": "not_applicable" if str(settings.get("system")).casefold() != "vedic" else "calculated" if any(item.get("chart") == "D10" for item in chart_facts) else "unavailable",
            },
            "generated_on": _string(executive_reading.get("generated_on"), str(report.get("generated_at") or "1970-01-01")[:10]),
        },
        "chart_facts": chart_facts,
        "self_reported_facts": context_facts,
        "yogas": yogas,
        "career_archetypes": career_archetypes,
        "career_dimensions": career_dimensions,
        "goal_specific_analysis": {
            "self_reported_goal": str(goal) if goal else None,
            "goal_source": "user_supplied" if goal else "not_supplied",
            "natal_evidence_unchanged": True,
            "profession_alignment": selected_profession_verdict if goal else "insufficient_data",
            "achievement_alignment": selected_achievement_verdict if goal else "insufficient_data",
            "evidence_claim_ids": main_claim_ids,
            "probability_note": (
                "No empirically calibrated probability is available. Alignment categories are traditional rule-matching labels, not percentages or likelihood estimates."
                if probability_requested else None
            ),
        },
        "timing": timing_windows,
        "executive_summary": {
            "main_finding": summary_text,
            "verdict": summary_verdict,
            "main_finding_claim_ids": main_claim_ids,
            "strengths": [item["claim_id"] for item in claims if item["verdict"] == "supported"][:5],
            "constraints": [item["claim_id"] for item in claims if item["verdict"] in {"mixed", "not_supported", "insufficient_data"}][:5],
            "next_steps": [str(report.get("near_term_focus") or "Review the interpretation alongside the information you supplied.")],
        },
        "sections": sections,
        "claims": claims,
        "uncertainty": {"birth_time_warning": birth_time_warning, "limitations": limitations},
        "trace": {
            "rule_set_version": _string((report.get("career_signature_assessment") or {}).get("signature_version"), "career-signatures-version-unavailable"),
            "generator_version": CAREER_REPORT_GENERATOR_VERSION,
            "source_fact_hash": _canonical_hash([item for item in chart_facts if item.get("chart") in {"D1", "D9", "D10"}]),
            "timing_fact_hash": _canonical_hash([item for item in chart_facts if item.get("chart") in {"dasha", "transit"}]),
            "prompt_version": CAREER_REPORT_PROMPT_VERSION,
            "narrative_model": narrative_model,
            "narrative_temperature": narrative_temperature if narrative_model else None,
            "allowed_rule_ids": trace_rule_ids,
            "allowed_claim_ids": all_claim_ids,
            "allowed_reference_ids": allowed_sources,
            "rule_reference_map": {key: list(dict.fromkeys(value)) for key, value in rule_reference_map.items()},
        },
    }
    return validate_career_report_v1(contract)


def validate_career_report_v1(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Validate schema, allowlists, section evidence, and prohibited outcome claims."""
    try:
        model = CareerReportV1.model_validate(payload)
    except ValidationError as exc:
        raise CareerReportIntegrityError(f"Career report v1 schema validation failed: {exc}") from exc
    result = model.model_dump(mode="json")
    chart_ids = {item["fact_id"] for item in result["chart_facts"]}
    context_ids = {item["fact_id"] for item in result["self_reported_facts"]}
    claim_ids = {item["claim_id"] for item in result["claims"]}
    allowed_rule_ids = set(result["trace"]["allowed_rule_ids"])
    allowed_claim_ids = set(result["trace"]["allowed_claim_ids"])
    allowed_sources = set(result["trace"].get("allowed_reference_ids", []))
    rule_reference_map = result["trace"].get("rule_reference_map", {})
    registered_reference_ids = set(CAREER_SIGNATURE_REFERENCES) | set(CAREER_YOGA_REFERENCES)
    if len(chart_ids) != len(result["chart_facts"]):
        raise CareerReportIntegrityError("L3 report contains duplicate chart fact IDs")
    if len(context_ids) != len(result["self_reported_facts"]):
        raise CareerReportIntegrityError("L3 report contains duplicate self-reported fact IDs")
    if len(claim_ids) != len(result["claims"]):
        seen_claim_ids = set()
        duplicate_claim_ids = []
        for item in result["claims"]:
            claim_id = item["claim_id"]
            if claim_id in seen_claim_ids and claim_id not in duplicate_claim_ids:
                duplicate_claim_ids.append(claim_id)
            seen_claim_ids.add(claim_id)
        raise CareerReportIntegrityError(
            "L3 report contains duplicate claim IDs: " + ", ".join(duplicate_claim_ids)
        )
    if claim_ids != allowed_claim_ids:
        raise CareerReportIntegrityError("L3 claim allowlist does not match emitted claim IDs")
    unregistered_references = sorted(
        reference for reference in allowed_sources
        if not reference.startswith("internal:") and reference not in registered_reference_ids
    )
    if unregistered_references:
        raise CareerReportIntegrityError(
            "L3 report contains unregistered bibliographic references: "
            + ", ".join(unregistered_references)
        )
    natal_snapshot = [item for item in result["chart_facts"] if item["chart"] in {"D1", "D9", "D10"}]
    def require_finite(value: Any) -> None:
        if isinstance(value, float) and not isfinite(value):
            raise CareerReportIntegrityError("L3 chart facts contain a nonfinite calculated value")
        if isinstance(value, dict):
            for item in value.values():
                require_finite(item)
        elif isinstance(value, list):
            for item in value:
                require_finite(item)
    require_finite(result["chart_facts"])
    if _canonical_hash(natal_snapshot) != result["trace"]["source_fact_hash"]:
        raise CareerReportIntegrityError("L3 source-fact hash is stale; recalculate dependent claims and narrative")
    timing_hash = result["trace"].get("timing_fact_hash")
    if result["trace"]["generator_version"] == CAREER_REPORT_GENERATOR_VERSION and not timing_hash:
        raise CareerReportIntegrityError("L3 report is missing its calculated timing fingerprint")
    if timing_hash and timing_hash != _canonical_hash([item for item in result["chart_facts"] if item["chart"] in {"dasha", "transit"}]):
        raise CareerReportIntegrityError("L3 timing-fact hash is stale; recalculate dependent timing claims")
    for claim in result["claims"]:
        if set(claim["chart_fact_ids"]) - chart_ids:
            raise CareerReportIntegrityError(f"Claim {claim['claim_id']} cites a missing chart fact")
        if set(claim["rule_ids"]) - allowed_rule_ids:
            raise CareerReportIntegrityError(f"Claim {claim['claim_id']} cites a rule outside the allowlist")
        if set(claim["supporting_rule_ids"]) - set(claim["rule_ids"]):
            raise CareerReportIntegrityError(f"Claim {claim['claim_id']} has a supporting rule outside its rule list")
        if set(claim["contrary_rule_ids"]) - set(claim["rule_ids"]):
            raise CareerReportIntegrityError(f"Claim {claim['claim_id']} has a contrary rule outside its rule list")
        if set(claim["supporting_rule_ids"]) & set(claim["contrary_rule_ids"]):
            raise CareerReportIntegrityError(f"Claim {claim['claim_id']} labels one rule both supporting and contrary")
        if set(claim["source_reference_ids"]) - allowed_sources:
            raise CareerReportIntegrityError(f"Claim {claim['claim_id']} cites a source outside the reference allowlist")
        if claim["rule_ids"]:
            if claim["tradition_source_or_internal_rule_ref"] not in allowed_sources:
                raise CareerReportIntegrityError(f"Claim {claim['claim_id']} has no traceable rule source")
            per_rule_sources = set().union(*(
                set(rule_reference_map.get(rule_id, [])) for rule_id in claim["rule_ids"]
            ))
            if not per_rule_sources:
                raise CareerReportIntegrityError(f"Claim {claim['claim_id']} has no rule-to-source mapping")
            if claim["tradition_source_or_internal_rule_ref"] not in per_rule_sources:
                raise CareerReportIntegrityError(f"Claim {claim['claim_id']} cites a source not attached to its rule")
            if claim["source_reference_ids"] and set(claim["source_reference_ids"]) - per_rule_sources:
                raise CareerReportIntegrityError(f"Claim {claim['claim_id']} cites a source not attached to its rule")
        expected_scopes = set(_scope_for_fact_ids(claim["chart_fact_ids"]))
        if set(claim["chart_scope"]) != expected_scopes:
            raise CareerReportIntegrityError(f"Claim {claim['claim_id']} has chart scopes that do not match its facts")
        if claim["rule_ids"] and claim["verdict"] != "insufficient_data" and not claim["chart_fact_ids"]:
            raise CareerReportIntegrityError(f"Claim {claim['claim_id']} has no calculated fact evidence")
        _validate_claim_text(_without_reported_quotes(claim["explanation"], result["self_reported_facts"]), claim["claim_id"])
    for rule_id, sources in rule_reference_map.items():
        if rule_id not in allowed_rule_ids:
            raise CareerReportIntegrityError(f"Rule reference map contains unallowlisted rule {rule_id}")
        if set(sources) - allowed_sources:
            raise CareerReportIntegrityError(f"Rule {rule_id} maps to a source outside the reference allowlist")
        if not sources:
            raise CareerReportIntegrityError(f"Rule {rule_id} has no source reference")

    for yoga in result["yogas"]:
        if set(yoga["rule_ids"]) - allowed_rule_ids:
            raise CareerReportIntegrityError(f"Yoga {yoga['yoga_id']} cites a rule outside the allowlist")
        if set(yoga["chart_fact_ids"]) - chart_ids:
            raise CareerReportIntegrityError(f"Yoga {yoga['yoga_id']} cites a missing chart fact")
        for condition in yoga["conditions"]:
            if set(condition["chart_fact_ids"]) - chart_ids:
                raise CareerReportIntegrityError(f"Yoga {yoga['yoga_id']} condition cites a missing chart fact")
        if yoga["status"] == "present" and not yoga["chart_fact_ids"]:
            raise CareerReportIntegrityError(f"Present yoga {yoga['yoga_id']} has no calculated fact evidence")
    all_refs = chart_ids | context_ids | claim_ids
    required_sections = [
        "01_executive_reading", "02_natal_foundations", "03_professional_identity",
        "04_career_astrology", "05_career_pathways", "06_career_capital",
        "07_planning_horizon", "08_personalized_action_plan", "09_career_aptitude",
        "10_methodology_appendix",
    ]
    if [item["section_id"] for item in result["sections"]] != required_sections:
        raise CareerReportIntegrityError("L3 report sections are missing, duplicated, or out of order")
    claim_map = {claim["claim_id"]: claim for claim in result["claims"]}
    for section in result["sections"]:
        invalid_refs = set(section["technical_evidence_refs"]) - all_refs
        if invalid_refs:
            raise CareerReportIntegrityError(f"Section {section['section_id']} cites evidence outside the allowlist")
        if set(section["claims"]) - claim_ids:
            raise CareerReportIntegrityError(f"Section {section['section_id']} cites an unknown claim")
        if not section["body"].strip():
            raise CareerReportIntegrityError(f"Section {section['section_id']} has no plain-language explanation")
        if section["source_kind"] == "astrological" and not set(section["technical_evidence_refs"]) & (chart_ids | claim_ids):
            raise CareerReportIntegrityError(f"Astrological section {section['section_id']} lacks chart evidence")
        _validate_claim_text(_without_reported_quotes(section["body"], result["self_reported_facts"]), section["section_id"])
        # Context claims use 'supported' to mean evidence-backed prose, not a
        # favorable career verdict. Do not compare that status with a fixed
        # pathway's limited/mixed alignment described in the same story.
        linked_verdicts = [claim_map[item]["verdict"] for item in section["claims"] if item in claim_map
                           and claim_map[item]["claim_type"] not in {"career_context_story", "career_context_inference", "career_context_monthly",
                                                                    "career_reader_interpretation", "optional_symbolic_practice", "career_event_activation"}]
        distinct_linked_verdicts = set(linked_verdicts)
        # A section may separately discuss profession fit, achievement, and
        # timing. Wording can describe those different results in one body, so
        # only enforce a single verdict when the linked claim set is uniform.
        if len(distinct_linked_verdicts) == 1:
            _validate_verdict_language(section["body"], next(iter(distinct_linked_verdicts)), section["section_id"])
        if section.get("disclaimer") and len(section["body"].strip()) < 80:
            raise CareerReportIntegrityError(f"Section {section['section_id']} uses a disclaimer instead of substantive content")
    for archetype in result["career_archetypes"]:
        if set(archetype["evidence_claim_ids"]) - claim_ids:
            raise CareerReportIntegrityError(f"Career archetype {archetype['id']} cites a missing claim")
        linked_verdicts = {claim_map[item]["verdict"] for item in archetype["evidence_claim_ids"]}
        expected_verdict = next(iter(linked_verdicts)) if len(linked_verdicts) == 1 else "mixed" if linked_verdicts else "insufficient_data"
        if linked_verdicts and archetype["verdict"] != expected_verdict:
            raise CareerReportIntegrityError(f"Career archetype {archetype['id']} verdict conflicts with its evidence claims")
    for dimension_id, dimension in result["career_dimensions"].items():
        if set(dimension["evidence_claim_ids"]) - claim_ids:
            raise CareerReportIntegrityError(f"Career dimension {dimension_id} cites a missing claim")
        expected_verdict = _aggregate_verdicts(claim_map[item]["verdict"] for item in dimension["evidence_claim_ids"])
        if dimension["verdict"] != expected_verdict:
            raise CareerReportIntegrityError(f"Career dimension {dimension_id} verdict conflicts with its evidence claims")
        _validate_claim_text(dimension["explanation"], f"dimension:{dimension_id}")
    for window in result["timing"]:
        if set(window["evidence_claim_ids"]) - claim_ids:
            raise CareerReportIntegrityError("Timing window cites a missing claim")
        if window["status"] == "calculated":
            cited_facts = {
                fact_id
                for claim_id in window["evidence_claim_ids"]
                for fact_id in claim_map[claim_id]["chart_fact_ids"]
            }
            calculated_windows = [
                fact for fact in result["chart_facts"]
                if fact["fact_id"] in cited_facts and fact["kind"] in {"dasha_transit_convergence_window", "calculated_transit_window", "vimshottari_period"}
            ]
            if not any(
                fact["value"].get("start_date") == window["window_start"]
                and fact["value"].get("end_date") == window["window_end"]
                for fact in calculated_windows
            ):
                raise CareerReportIntegrityError("Calculated timing dates do not match a cited dasha/transit calculation")
    summary = result["executive_summary"]
    if set(summary["main_finding_claim_ids"]) - claim_ids:
        raise CareerReportIntegrityError("Executive summary cites a claim outside the allowlist")
    if (set(summary["strengths"]) | set(summary["constraints"])) - claim_ids:
        raise CareerReportIntegrityError("Executive summary strength or constraint cites a missing claim")
    _validate_claim_text(_without_reported_quotes(summary["main_finding"], result["self_reported_facts"]), "executive_summary")
    _validate_verdict_language(summary["main_finding"], summary["verdict"], "executive_summary")
    goal = result["goal_specific_analysis"]
    if goal["goal_source"] == "user_supplied" and not goal.get("self_reported_goal"):
        raise CareerReportIntegrityError("A user-supplied career goal must be retained as self-reported text")
    if goal["goal_source"] == "not_supplied" and goal.get("self_reported_goal") is not None:
        raise CareerReportIntegrityError("A missing career goal cannot be inferred into the report contract")
    if goal["profession_alignment"] != summary["verdict"] and goal["goal_source"] == "user_supplied":
        raise CareerReportIntegrityError("Executive summary verdict conflicts with the goal-specific profession assessment")
    if set(goal["evidence_claim_ids"]) - claim_ids:
        raise CareerReportIntegrityError("Goal-specific analysis cites a missing claim")
    if goal["goal_source"] == "user_supplied":
        primary_claims = [
            claim_map[claim_id] for claim_id in summary["main_finding_claim_ids"]
            if claim_map[claim_id]["claim_type"] == "profession_alignment"
        ]
        if primary_claims and any(item["verdict"] != summary["verdict"] for item in primary_claims):
            raise CareerReportIntegrityError("Executive summary claim verdict conflicts with the stated career assessment")
        goal_profession_claims = [claim_map[item] for item in goal["evidence_claim_ids"] if claim_map[item]["claim_type"] == "profession_alignment"]
        goal_achievement_claims = [claim_map[item] for item in goal["evidence_claim_ids"] if claim_map[item]["claim_type"] == "achievement_alignment"]
        if goal_profession_claims and goal["profession_alignment"] != goal_profession_claims[0]["verdict"]:
            raise CareerReportIntegrityError("Goal profession alignment conflicts with its evidence claim")
        if goal_achievement_claims and goal["achievement_alignment"] != goal_achievement_claims[0]["verdict"]:
            raise CareerReportIntegrityError("Goal achievement alignment conflicts with its evidence claim")
    _validate_specific_chart_mentions(result)
    _validate_section_repetition(result["sections"])
    return result


def _validate_claim_text(text: str, identity: str) -> None:
    fatalism_scan = re.sub(
        r"\b(?:does not|doesn't) mean (?:that )?you cannot succeed\b", "", text, flags=re.IGNORECASE
    )
    if (_FORBIDDEN_ASSERTIONS.search(text) or _UNSUPPORTED_MONEY.search(text)
            or _UNSUPPORTED_ABILITY.search(text) or _FATALISTIC_ASSERTION.search(fatalism_scan)):
        raise CareerReportIntegrityError(f"L3 text in {identity} contains an unsupported outcome, probability, income, or ability claim")
    outcome_year = re.search(
        r"\b(?:promotion|job offer|become (?:a )?(?:ceo|film star|famous)|salary|earnings|recognition)\b"
        r"[^.!?\n]{0,55}\b20\d{2}\b",
        text,
        re.IGNORECASE,
    )
    has_explicit_calendar_date = bool(
        outcome_year
        and re.search(
            r"\b\d{1,2}\s+(?:to\s+\d{1,2}\s+)?"
            r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
            r"Jul(?:y)?|Aug(?:ust)?|Sep(?:t|tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
            r"\s+20\d{2}\b",
            outcome_year.group(0),
            re.IGNORECASE,
        )
    )
    if outcome_year and not has_explicit_calendar_date:
        raise CareerReportIntegrityError(f"L3 text in {identity} assigns an unsupported outcome year")
    if re.search(
        r"\b(?:likely|unlikely|probable|good chance|high chance|low chance)\b"
        r"[^.!?\n]{0,45}\b(?:promotion|job|offer|ceo|film|fame|salary|income|earnings|recognition)\b",
        text,
        re.IGNORECASE,
    ):
        raise CareerReportIntegrityError(f"L3 text in {identity} gives an uncalibrated career-outcome likelihood")


def _validate_verdict_language(text: str, verdict: str, identity: str) -> None:
    normalized = str(text or "").casefold()
    strong_support = bool(re.search(r"\b(?:strong symbolic alignment|strongly aligned|strong traditional support|many matching indicators)\b", normalized))
    explicit_limited = bool(re.search(r"\b(?:limited (?:conventional|traditional) support|few matching indicators|few traditional signs|not supported under the selected method|insufficient chart data)\b", normalized))
    if verdict in {"not_supported", "insufficient_data"} and strong_support:
        raise CareerReportIntegrityError(f"L3 text in {identity} contradicts its {verdict} verdict")
    if verdict == "supported" and explicit_limited:
        raise CareerReportIntegrityError(f"L3 text in {identity} contradicts its supported verdict")
    if verdict == "mixed" and identity == "executive_summary":
        balanced_summary = bool(re.search(
            r"\b(?:mixed|both|some|while|whereas|however|although)\b|"
            r"\bsupport(?:s|ive)?\b[^.!?]{0,100}\b(?:tension|challenge|limit|less prominent|contrary)\b|"
            r"\b(?:tension|challenge|limit|less prominent|contrary)\b[^.!?]{0,100}\b(?:support|supportive|align)\b",
            normalized,
        ))
        if not balanced_summary:
            raise CareerReportIntegrityError(
                "L3 executive summary describes a mixed assessment without acknowledging both sides"
            )


_PLANET_PATTERN = r"(?:True North Node|Mean North Node|North Node|South Node|TrueNode|MeanNode|Sun|Moon|Mercury|Venus|Mars|Jupiter|Saturn|Uranus|Neptune|Pluto|Rahu|Ketu|Chiron)"
_SIGN_PATTERN = r"(?:Aries|Taurus|Gemini|Cancer|Leo|Virgo|Libra|Scorpio|Sagittarius|Capricorn|Aquarius|Pisces)"
_ORDINALS = {word: index for index, word in enumerate(("first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth", "tenth", "eleventh", "twelfth"), 1)}
_HOUSE_PATTERN = r"(?:\d{1,2}(?:st|nd|rd|th)?|first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|eleventh|twelfth)"


def _scope_at(text: str, offset: int) -> str:
    prefix = re.split(r"[.!?;\n]", text[:offset])[-1]
    # A chart label can identify a planet's role rather than the chart in
    # which its placement is being described (for example, "the D1 10th-house
    # ruler Venus is in Taurus" inside a D9 cross-check). Prefer explicit
    # placement cues such as "in D9"; use a bare chart mention only when the
    # clause has no placement cue.
    scopes = re.findall(r"\b(?:in|within|from)\s+(D1|D9|D10|Navamsa|Dashamsa)\b", prefix, re.I)
    if not scopes:
        scopes = re.findall(r"\b(D1|D9|D10|Navamsa|Dashamsa)\b", prefix, re.I)
    scope = scopes[-1].casefold() if scopes else "d1"
    return {"navamsa": "D9", "dashamsa": "D10"}.get(scope, scope.upper())


def _house_int(value: str) -> int:
    return _ORDINALS.get(value.casefold()) or int(re.sub(r"\D", "", value))


def _chart_assertions(text: str) -> List[Tuple[str, str, str, Any]]:
    """Extract explicit placements while keeping planet, sign, house and chart together."""
    assertions = []
    subject = rf"(?:{_PLANET_PATTERN}|Ascendant|Midheaven)"
    pattern = (
        rf"\b(?P<planet>{subject})\s+(?:(?:is|placed|located|sits|lies)\s+)*(?:in|occupies)\s+(?:the\s+)?"
        rf"(?:(?P<scope>D1|D9|D10)\s+)?(?:(?P<ordinal>{_HOUSE_PATTERN})\s+house|house\s+(?P<numeric>{_HOUSE_PATTERN})|(?P<sign>{_SIGN_PATTERN}))\b"
    )
    for match in re.finditer(pattern, text, re.I):
        scope = (match.group("scope") or _scope_at(text, match.start())).upper()
        planet = _planet_key(match.group("planet"))
        if match.group("sign"):
            assertions.append((scope, planet, "sign", match.group("sign").casefold()))
            suffix = re.match(
                rf"\s*[,;(]\s*(?:(?P<scope>D1|D9|D10)\s+)?(?:house\s+(?P<numeric>{_HOUSE_PATTERN})|(?P<ordinal>{_HOUSE_PATTERN})\s+house)\b",
                text[match.end():], re.I,
            )
            if suffix:
                assertions.append(((suffix.group("scope") or scope).upper(), planet, "house", _house_int(suffix.group("numeric") or suffix.group("ordinal"))))
        else:
            assertions.append((scope, planet, "house", _house_int(match.group("ordinal") or match.group("numeric"))))
    for match in re.finditer(rf"\b(?P<house>{_HOUSE_PATTERN})\s+house\s+(?:is\s+)?in\s+(?P<sign>{_SIGN_PATTERN})\b", text, re.I):
        assertions.append((_scope_at(text, match.start()), f"house:{_house_int(match.group('house'))}", "sign", match.group("sign").casefold()))
    return assertions


def _aspect_assertions(text: str) -> List[Tuple[str, str, str, str, bool]]:
    result = []
    subject = rf"(?:{_PLANET_PATTERN}|Ascendant|Midheaven)"
    pattern = rf"\b({subject})\s+(?:(?:is|forms)\s+)?(?:in\s+)?(?:an?\s+)?(conjunct|conjunction|sextile|square|trine|opposition|opposite|quincunx)\s+(?:(?:to|with)\s+)?(natal\s+)?({subject})\b"
    for match in re.finditer(pattern, text, re.I):
        first, second = sorted((_planet_key(match.group(1)), _planet_key(match.group(4))))
        kind = {"conjunction": "conjunct", "opposite": "opposition"}.get(match.group(2).casefold(), match.group(2).casefold())
        result.append((_scope_at(text, match.start()), first, kind, second, bool(match.group(3))))
    return result


def _validate_specific_chart_mentions(report: Dict[str, Any]) -> None:
    facts = report["chart_facts"]
    positions = {}
    for fact in facts:
        if fact["kind"] in {"planet_position", "derived_planet_position", "divisional_planet_position", "angle"}:
            positions[(fact["chart"], _planet_key(fact["subject"]))] = fact.get("value") or {}
        elif fact["kind"] in {"house_and_lord", "divisional_house"}:
            positions[(fact["chart"], f"house:{(fact.get('value') or {}).get('number')}")] = fact.get("value") or {}
    allowed_dates = {report["chart_metadata"]["generated_on"]}
    for fact in facts:
        value = fact.get("value")
        if isinstance(value, dict):
            for key in ("start_date", "end_date", "window_start", "window_end"):
                if value.get(key):
                    allowed_dates.add(str(value[key]))
            for key in ("return_datetime_local", "return_datetime_utc"):
                if value.get(key):
                    allowed_dates.add(str(value[key])[:10])
    aspect_facts = set()
    for fact in facts:
        value = fact.get("value") or {}
        if fact.get("kind") == "natal_aspect":
            aspect_facts.update(_aspect_assertions(str(fact.get("subject") or "")))
        elif fact.get("kind") == "calculated_transit_window" and value.get("transit_body") and value.get("natal_factor") and value.get("aspect"):
            aspect_facts.update(_aspect_assertions(f"{value['transit_body']} {value['aspect']} natal {value['natal_factor']}"))
    known_degrees: List[float] = []

    def collect_degrees(value: Any) -> None:
        if isinstance(value, dict):
            for key, item in value.items():
                if str(key).casefold() in {"orb", "longitude", "lon", "degree_within_sign", "separation_degrees", "exact_degree"}:
                    try:
                        known_degrees.append(float(item) % 360.0 if str(key).casefold() in {"longitude", "lon"} else float(item))
                    except (TypeError, ValueError):
                        pass
                else:
                    collect_degrees(item)
        elif isinstance(value, list):
            for item in value:
                collect_degrees(item)

    collect_degrees(facts)
    texts = [report["executive_summary"]["main_finding"]]
    texts.extend(section["body"] for section in report["sections"])
    texts.extend(claim["explanation"] for claim in report.get("claims") or [])
    for text in texts:
        text = _without_reported_quotes(text, report.get("self_reported_facts") or [])
        for scope, planet, kind, expected in _chart_assertions(text):
            value = positions.get((scope, planet)) or {}
            actual = str(value.get(kind) or "").casefold() if kind == "sign" else value.get(kind)
            if actual != expected:
                raise CareerReportIntegrityError(f"L3 narrative makes an unverified sign/house claim: {scope} {planet} {kind} {expected}")
        for assertion in _aspect_assertions(text):
            if assertion not in aspect_facts:
                raise CareerReportIntegrityError(f"L3 narrative names an unverified natal aspect: {assertion}")
        for degree_text in re.findall(r"\b(\d+(?:\.\d+)?)\s*(?:°|deg(?:ree)?s?\b)", text, re.I):
            degree_value = float(degree_text)
            if not any(abs(degree_value - allowed) < 0.006 or abs(abs(degree_value - allowed) - 360.0) < 0.006 for allowed in known_degrees):
                raise CareerReportIntegrityError(f"L3 narrative contains an unverified degree value: {degree_text}°")
        for date_text in re.findall(r"\b\d{4}-\d{2}-\d{2}\b", text):
            if date_text not in allowed_dates:
                raise CareerReportIntegrityError(f"L3 narrative contains an unverified date: {date_text}")


def _validate_section_repetition(sections: List[Dict[str, Any]]) -> None:
    bodies = []
    for section in sections:
        normalized = re.sub(r"\s+", " ", section["body"]).casefold().strip()
        words = normalized.split()
        if len(words) >= _SIMILARITY_MIN_WORDS:
            bodies.append((section["section_id"], normalized))
    for index, (left_id, left) in enumerate(bodies):
        for right_id, right in bodies[index + 1:]:
            if SequenceMatcher(None, left, right).ratio() >= _SIMILARITY_THRESHOLD:
                raise CareerReportIntegrityError(
                    f"L3 sections {left_id} and {right_id} repeat substantially similar content"
                )
