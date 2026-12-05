"""Shared helpers for the dedicated product orchestrators."""

from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from ..dashas_vimshottari import compute_vimshottari
from ..houses import house_of
from ..constants import sign_name_from_lon


def body(vm: Dict[str, Any], name: str) -> Optional[Dict[str, Any]]:
    return next((b for b in vm["core_chart"]["bodies"] if b["name"] == name), None)


def cusps(vm: Dict[str, Any]) -> List[float]:
    return [h["cusp_lon"] for h in (vm["core_chart"].get("houses") or [])]


def house_of_lon(vm: Dict[str, Any], lon: float) -> Optional[int]:
    c = cusps(vm)
    return house_of(lon, c) if c else None


def house_sign(vm: Dict[str, Any], house_num: int) -> Optional[str]:
    c = cusps(vm)
    if len(c) >= house_num:
        return sign_name_from_lon(c[house_num - 1])
    return None


def occupants(vm: Dict[str, Any], house_num: int) -> List[str]:
    return [b["name"] for b in vm["core_chart"]["bodies"] if b.get("house") == house_num]


def ref(
    b: Optional[Dict[str, Any]], include_house: bool = True
) -> Optional[Dict[str, Any]]:
    if not b:
        return None
    return {
        "name": b["name"],
        "sign": b.get("sign"),
        "house": b.get("house") if include_house else None,
        "retro": b.get("retro"),
    }


def nodes(vm: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    """Return (rahu, ketu) view dicts using the configured true or mean node."""
    rahu = body(vm, "TrueNode") or body(vm, "MeanNode") or body(vm, "Rahu")
    rahu_view = None
    if rahu:
        rahu_view = {
            "name": "Rahu",
            "sign": rahu.get("sign"),
            "house": rahu.get("house"),
            "retro": rahu.get("retro"),
            "longitude": rahu.get("lon"),
            "speed_longitude": rahu.get("speed_lon"),
            "source_body": rahu.get("name"),
        }
    ketu = None
    if rahu:
        ketu_lon = (rahu["lon"] + 180.0) % 360.0
        ketu = {
            "name": "Ketu",
            "sign": sign_name_from_lon(ketu_lon),
            "house": house_of_lon(vm, ketu_lon),
            # Ketu is the exact opposite point; its longitude changes at the
            # same rate as Rahu, so inherit the calculated node direction.
            "retro": rahu.get("retro"),
            "longitude": ketu_lon,
            "speed_longitude": rahu.get("speed_lon"),
            "source_body": f"Opposite of calculated {rahu.get('name') or 'lunar node'}",
        }
    return rahu_view, ketu


def dasha_timing(
    chart_input: Dict[str, Any],
    window_days: int = 365,
    max_periods: int = 512,
    *, as_of_date: Optional[date] = None,
) -> List[Dict[str, Any]]:
    """Dasha periods overlapping the next `window_days`, sorted by level then start."""
    if chart_input.get("system") != "vedic" or not chart_input.get("time_known", True):
        return []
    ayan = (chart_input.get("options") or {}).get("ayanamsha", "lahiri")
    try:
        periods = compute_vimshottari(chart_input, levels=3, ayanamsha=ayan)
    except Exception:
        return []
    today = as_of_date or datetime.now(timezone.utc).date()
    horizon = today + timedelta(days=window_days)
    active: List[Dict[str, Any]] = []
    for p in periods:
        try:
            start = date.fromisoformat(p["start"])
            end = date.fromisoformat(p["end"])
        except (KeyError, TypeError, ValueError):
            continue
        if start <= horizon and end >= today:
            active.append(
                {
                    "level": p.get("level"),
                    "lord": p.get("lord"),
                    "parent": p.get("parent"),
                    "mahadasha": p.get("mahadasha"),
                    "antardasha": p.get("antardasha"),
                    "pratyantardasha": p.get("pratyantardasha"),
                    "mahadasha_start": p.get("mahadasha_start"),
                    "antardasha_start": p.get("antardasha_start"),
                    "pratyantardasha_start": p.get("pratyantardasha_start"),
                    "start": p.get("start"),
                    "end": p.get("end"),
                    "start_utc": p.get("start_utc"),
                    "end_utc": p.get("end_utc"),
                }
            )
    active.sort(key=lambda x: (x.get("level") or 0, x.get("start") or ""))
    return active[:max_periods]


def join_names(names: List[str]) -> str:
    return ", ".join(names) if names else "none"
