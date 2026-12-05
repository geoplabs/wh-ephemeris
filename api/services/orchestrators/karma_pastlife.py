"""Karma / past-life product orchestrator.

Composes the full natal viewmodel with Rahu/Ketu node analysis, 12th-house
carryover and Saturn karmic themes into a single focused payload.
"""

from typing import Any, Dict, List, Optional

from .natal_full import build_viewmodel
from .products_common import body, join_names, nodes, occupants, ref


def build_karma_pastlife(
    chart_input: Dict[str, Any],
    name: Optional[str] = None,
    place_label: Optional[str] = None,
    include_remedies: bool = True,
) -> Dict[str, Any]:
    """Karma / past-life report: nodes, 12th house and Saturn themes."""
    vm = build_viewmodel(
        chart_input,
        name=name,
        place_label=place_label,
        include_interpretation=True,
        include_remedies=include_remedies,
        include_dasha=False,
    )
    analysis = vm["analysis"]

    rahu, ketu = nodes(vm)
    saturn = body(vm, "Saturn")
    twelfth_occupants = occupants(vm, 12)
    eighth_occupants = occupants(vm, 8)

    rahu_theme = (
        f"Rahu in {rahu['sign']} (house {rahu.get('house')}) points to the hunger this life asks you to chase."
        if rahu
        else "Lunar node positions unavailable for this chart."
    )
    ketu_theme = (
        f"Ketu in {ketu['sign']} (house {ketu.get('house')}) marks the mastered territory you release."
        if ketu
        else "Ketu position unavailable for this chart."
    )
    saturn_theme = (
        f"Saturn in {saturn['sign']} (house {saturn.get('house')})"
        + (" retrograde" if saturn.get("retro") else "")
        + " carries the core karmic lesson of this incarnation."
        if saturn
        else "Saturn placement unavailable; karmic lessons are generalized."
    )
    threads = (
        f"12th-house (past-life carryover) occupants: {join_names(twelfth_occupants)}; "
        f"8th-house (transformation) occupants: {join_names(eighth_occupants)}."
    )

    sections = {
        "past_life_threads": threads,
        "karmic_lessons": f"{rahu_theme} {ketu_theme}",
        "saturn_theme": saturn_theme,
        "growth": join_names(analysis.get("growth") or []),
    }

    highlights: List[str] = []
    if twelfth_occupants:
        highlights.append(f"12th-house carryover: {join_names(twelfth_occupants)}")
    if rahu and rahu.get("house") == 1:
        highlights.append("Rahu on the Ascendant — strong self-forging karma")
    if saturn and saturn.get("retro"):
        highlights.append("Retrograde Saturn — inner karmic reckoning")

    return {
        "header": vm["header"],
        "karmic_profile": {
            "rahu": rahu,
            "ketu": ketu,
            "saturn": ref(saturn),
            "twelfth_house_occupants": twelfth_occupants,
            "eighth_house_occupants": eighth_occupants,
        },
        "narrative": sections,
        "highlights": highlights,
        "remedies": vm.get("remedies", []),
    }