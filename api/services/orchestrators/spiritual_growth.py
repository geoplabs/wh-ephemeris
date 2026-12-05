"""Spiritual-growth product orchestrator.

Composes the full natal viewmodel with 9th/12th-house analysis, Jupiter and
the node axis into a single focused payload with suggested practices.
"""

from typing import Any, Dict, List, Optional

from .natal_full import build_viewmodel
from .products_common import body, join_names, nodes, occupants, ref


def build_spiritual_growth(
    chart_input: Dict[str, Any],
    name: Optional[str] = None,
    place_label: Optional[str] = None,
    include_remedies: bool = True,
) -> Dict[str, Any]:
    """Spiritual-growth report: 9th/12th house, Jupiter, Nodes and practices."""
    vm = build_viewmodel(
        chart_input,
        name=name,
        place_label=place_label,
        include_interpretation=True,
        include_remedies=include_remedies,
        include_dasha=False,
    )
    vedic = chart_input.get("system") == "vedic"

    jupiter = body(vm, "Jupiter")
    moon = body(vm, "Moon")
    rahu, ketu = nodes(vm)
    ninth_occupants = occupants(vm, 9)
    twelfth_occupants = occupants(vm, 12)

    path = (
        f"Jupiter in {jupiter['sign']} (house {jupiter.get('house')}) describes where meaning and "
        "expansion open for you."
        if jupiter
        else "Jupiter placement unavailable; spiritual path cues are generalized."
    )
    practices = (
        f"With 9th-house occupants ({join_names(ninth_occupants)}) and 12th-house occupants "
        f"({join_names(twelfth_occupants)}), meditation, pilgrimage and study suit your chart."
    )
    surrender = (
        f"Nodes axis {rahu['sign'] if rahu else '?'} (Rahu) / {ketu['sign'] if ketu else '?'} (Ketu) "
        "frames the surrender-and-seeking balance of your journey."
        if rahu and ketu
        else "Node positions unavailable; surrender themes are generalized."
    )

    sections = {
        "path": path,
        "practices": practices,
        "surrender": surrender,
    }

    highlights: List[str] = []
    if ninth_occupants:
        highlights.append(f"9th-house (dharma) occupants: {join_names(ninth_occupants)}")
    if twelfth_occupants:
        highlights.append(f"12th-house (moksha) occupants: {join_names(twelfth_occupants)}")
    moon_nak = (moon or {}).get("nakshatra") if vedic else None
    if moon_nak:
        highlights.append(f"Moon in nakshatra {moon_nak.get('name')} — meditative disposition")

    return {
        "header": vm["header"],
        "spiritual_profile": {
            "jupiter": ref(jupiter),
            "rahu": rahu,
            "ketu": ketu,
            "ninth_house_occupants": ninth_occupants,
            "twelfth_house_occupants": twelfth_occupants,
            "moon_nakshatra": moon_nak,
        },
        "narrative": sections,
        "highlights": highlights,
        "remedies": vm.get("remedies", []),
    }