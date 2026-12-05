import os
import requests
from datetime import datetime, timezone
from typing import Dict, Any

from ..ephem import ENGINE_VERSION
from ..constants import sign_name_from_lon
from ..derivations import balances, dignities, notes, snapshot, strengths_and_growth
from .. import ephem
from ..houses import houses as houses_svc, house_of
from ..aspects import find_aspects
from ..vedic import nakshatra_from_lon_sidereal
from ..vedic import NAKSHATRAS
from ..dashas_vimshottari import DASHA_ORDER, compute_vimshottari
from ..natal_vedic_assessments import assess_natal_vedic_conditions
from ..remedies_engine import compute_remedies
from ..wheel_svg import simple_wheel_svg
from ..chart_settings import normalize_chart_settings

USE_HTTP = os.getenv("NATAL_USE_HTTP", "false").lower() == "true"
BASE = os.getenv("INTERNAL_BASE_URL", "http://localhost:8080")
HEADERS = {"Authorization": os.getenv("INTERNAL_AUTH_HEADER", "")}


def _active_period(
    periods, level: int, at: datetime, parent: str | None = None,
    mahadasha: str | None = None, antardasha: str | None = None,
):
    """Return the period active at ``at`` using the calculator's half-open UTC bounds."""
    for period in periods:
        if period.get("level") != level:
            continue
        if parent is not None and period.get("parent") != parent:
            continue
        if mahadasha is not None and period.get("mahadasha") != mahadasha:
            continue
        if antardasha is not None and period.get("antardasha") != antardasha:
            continue
        try:
            start = datetime.fromisoformat(period["start_utc"])
            end = datetime.fromisoformat(period["end_utc"])
        except (KeyError, TypeError, ValueError):
            continue
        if start.tzinfo is None:
            start = start.replace(tzinfo=timezone.utc)
        else:
            start = start.astimezone(timezone.utc)
        if end.tzinfo is None:
            end = end.replace(tzinfo=timezone.utc)
        else:
            end = end.astimezone(timezone.utc)
        if start <= at < end:
            return period
    return None


def _chart_via_api(chart_input):
    r = requests.post(f"{BASE}/v1/charts/compute", json=chart_input, headers=HEADERS, timeout=60)
    r.raise_for_status()
    return r.json()


def _interpret_via_api(chart_input, options=None):
    body = {
        "chart_input": chart_input,
        "options": options
        or {
            "tone": "professional",
            "length": "medium",
            "language": "en",
            "domains": ["love", "career", "health", "spiritual"],
        },
    }
    r = requests.post(f"{BASE}/v1/interpret/natal", json=body, headers=HEADERS, timeout=60)
    r.raise_for_status()
    return r.json()


def _remedies_via_api(chart_input):
    r = requests.post(
        f"{BASE}/v1/remedies/compute",
        json={"chart_input": chart_input, "options": {"allow_gemstones": True}},
        headers=HEADERS,
        timeout=60,
    )
    r.raise_for_status()
    return r.json()


def _dashas_via_api(chart_input):
    r = requests.post(
        f"{BASE}/v1/dashas/compute",
        json={"chart_input": chart_input, "options": {"levels": 3}},
        headers=HEADERS,
        timeout=60,
    )
    r.raise_for_status()
    return r.json()


def _compute_core(chart_input: Dict[str, Any]) -> Dict[str, Any]:
    chart_input = normalize_chart_settings(chart_input)
    sidereal = chart_input["system"] == "vedic"
    options = chart_input.get("options") or {}
    ayan = (
        options.get("ayanamsha", "lahiri")
        if sidereal
        else None
    )
    lunar_node = str(options.get("lunar_node") or "true").strip().casefold()
    jd = ephem.to_jd_utc(
        chart_input["date"], chart_input["time"], chart_input["place"]["tz"]
    )
    pos = ephem.positions_ecliptic(
        jd, sidereal=sidereal, ayanamsha=ayan, lunar_node=lunar_node
    )

    unavailable_bodies = [
        name for name, item in pos.items()
        if item.get("calculation_status") == "unavailable"
    ]
    # A renderer fallback is not a measured position. In particular, a missing
    # Chiron ephemeris must never become a fictitious 0-Aries natal placement.
    pos = {name: item for name, item in pos.items() if name not in unavailable_bodies}
    angles, out_houses, body_house = None, None, {}
    warnings = [f"{name} position unavailable; placement and aspects omitted." for name in unavailable_bodies]
    if chart_input.get("time_known", True):
        hs = houses_svc(
            jd,
            chart_input["place"]["lat"],
            chart_input["place"]["lon"],
            chart_input["house_system"],
            sidereal=sidereal,
            ayanamsha=ayan or "lahiri",
        )
        angles = {"ascendant": hs["asc"], "mc": hs["mc"]}
        out_houses = [{"num": i + 1, "cusp_lon": hs["cusps"][i]} for i in range(12)]
        for name, p in pos.items():
            body_house[name] = house_of(p["lon"], hs["cusps"])
    else:
        warnings.append("Birth time unknown; using solar whole-sign fallback for houses.")
        sun_lon = pos["Sun"]["lon"]
        start = int(sun_lon // 30) % 12
        for name, p in pos.items():
            sidx = int(p["lon"] // 30) % 12
            dist = (sidx - start) % 12
            body_house[name] = dist + 1

    bodies = []
    for name, p in pos.items():
        item = {
            "name": name,
            "lon": round(p["lon"], 4),
            "lat": round(p.get("lat", 0.0), 8),
            "sign": sign_name_from_lon(p["lon"]),
            "house": body_house.get(name),
            "retro": p["retro"],
            "speed": round(p["speed_lon"], 6),
        }
        if sidereal and name == "Moon":
            item["nakshatra"] = nakshatra_from_lon_sidereal(p["lon"])
        bodies.append(item)
    aspects = find_aspects(
        {k: {"lon": v["lon"], "speed_lon": v["speed_lon"]} for k, v in pos.items()}
    )
    return {
        "meta": {
            "engine_version": ENGINE_VERSION,
            "backend": ephem._backend_name(),
            "zodiac": "sidereal" if sidereal else "tropical",
            "house_system": chart_input["house_system"],
            "ayanamsha": ayan,
            "timezone": chart_input["place"]["tz"],
            "latitude": float(chart_input["place"]["lat"]),
            "longitude": float(chart_input["place"]["lon"]),
            "lunar_node": lunar_node,
            "unavailable_bodies": unavailable_bodies,
        },
        "angles": angles,
        "houses": out_houses,
        "bodies": bodies,
        "aspects": aspects,
        "warnings": warnings or None,
    }


def build_viewmodel(
    chart_input: Dict[str, Any],
    name: str | None = None,
    place_label: str | None = None,
    include_interpretation: bool = True,
    include_remedies: bool = True,
    include_dasha: bool = True,
    interpretation_options: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    chart_input = normalize_chart_settings(chart_input)
    if USE_HTTP:
        core = _chart_via_api(chart_input)
    else:
        core = _compute_core(chart_input)

    ebal, mbal = balances(core["bodies"])
    digs = dignities(core["bodies"])
    ns = notes(core["bodies"], core["aspects"], core.get("houses"))
    snap = snapshot(core)
    pros, cons = strengths_and_growth(ebal, mbal, digs, core["aspects"])

    summary = (
        "Snapshot of your natal pattern highlighting elements, modalities and key aspects."
    )
    all_domains = {
        "love": "Your Venus and 7th-house links describe partnership style.",
        "career": "Sun/MC and 10th-house show vocation themes.",
        "health": "6th-house and Saturn aspects indicate routines and vitality structure.",
        "spiritual": "9th/12th-house and Nodes suggest growth and surrender themes.",
    }
    requested_domains = (interpretation_options or {}).get(
        "domains", list(all_domains)
    )
    domains = {key: all_domains[key] for key in requested_domains if key in all_domains}
    highlights = []
    if core.get("angles") and any(b.get("house") == 10 for b in core["bodies"]):
        highlights.append("Career/visibility emphasis")
    if ebal["fire"] >= 4:
        highlights.append("Strong fire motivation")

    if include_interpretation:
        if USE_HTTP:
            interp = _interpret_via_api(chart_input, interpretation_options)
        else:
            interp = {
                "summary": summary,
                "domains": domains,
                "highlights": highlights,
                "meta": {
                    "tone": (interpretation_options or {}).get("tone", "professional"),
                    "length": (interpretation_options or {}).get("length", "medium"),
                    "language": (interpretation_options or {}).get("language", "en"),
                },
            }
    else:
        interp = {"summary": None, "domains": {}, "highlights": []}

    remedies = (
        _remedies_via_api(chart_input)["remedies"]
        if (include_remedies and USE_HTTP)
        else (
            compute_remedies(chart_input, allow_gemstones=True)
            if include_remedies
            else []
        )
    )

    vedic_extras = None
    if chart_input["system"] == "vedic":
        cur_dasha = None
        if include_dasha:
            if USE_HTTP:
                periods = _dashas_via_api(chart_input)
            else:
                periods = compute_vimshottari(
                    chart_input,
                    levels=3,
                    ayanamsha=(core["meta"].get("ayanamsha") or "lahiri"),
                )
            as_of = datetime.now(timezone.utc)
            maha = _active_period(periods, level=1, at=as_of)
            antar = (
                _active_period(periods, level=2, at=as_of, parent=maha["lord"])
                if maha
                else None
            )
            pratyantar = (
                _active_period(
                    periods, level=3, at=as_of,
                    parent=antar["lord"] if antar else None,
                    mahadasha=maha["lord"] if maha else None,
                    antardasha=antar["lord"] if antar else None,
                )
                if maha and antar else None
            )

            def period_record(period):
                if not period:
                    return None
                return {
                    "lord": period.get("lord"),
                    "start": period.get("start"),
                    "end": period.get("end"),
                    "start_utc": period.get("start_utc"),
                    "end_utc": period.get("end_utc"),
                }

            cur_dasha = {
                "maha": (maha["lord"] if maha else None),
                "antar": (antar["lord"] if antar else None),
                "pratyantar": (pratyantar["lord"] if pratyantar else None),
                "maha_period": period_record(maha),
                "antar_period": period_record(antar),
                "pratyantar_period": period_record(pratyantar),
                "as_of_utc": as_of.isoformat(),
                "start": (maha["start"] if maha else None),
                "end": (maha["end"] if maha else None),
            }
        moon_nakshatra = next(
            (b.get("nakshatra") for b in core["bodies"] if b["name"] == "Moon"),
            None,
        )
        if moon_nakshatra and moon_nakshatra.get("name") in NAKSHATRAS:
            nakshatra_index = NAKSHATRAS.index(moon_nakshatra["name"])
            moon_body = next(
                (b for b in core["bodies"] if str(b.get("name") or "").casefold() == "moon"),
                {},
            )
            moon_longitude = float(moon_body.get("lon") or 0.0) % 360.0
            nakshatra_size = 360.0 / 27.0
            within_nakshatra = moon_longitude % nakshatra_size
            boundary_distance = min(within_nakshatra, nakshatra_size - within_nakshatra)
            moon_nakshatra = {
                **moon_nakshatra,
                "lord": DASHA_ORDER[nakshatra_index % len(DASHA_ORDER)],
                "longitude_within_nakshatra_degrees": round(within_nakshatra, 4),
                "distance_to_nakshatra_boundary_degrees": round(boundary_distance, 4),
            }
        vedic_extras = {
            "moon_nakshatra": moon_nakshatra,
            "current_dasha": cur_dasha,
            "natal_assessments": assess_natal_vedic_conditions(core, chart_input),
        }

    wheel = simple_wheel_svg(core["bodies"])

    vm = {
        "header": {
            "name": name,
            "system": chart_input["system"],
            "zodiac": core["meta"]["zodiac"],
            "house_system": core["meta"]["house_system"],
            "ayanamsha": core["meta"].get("ayanamsha"),
            "time_known": chart_input.get("time_known", True),
            "place_label": place_label,
        },
        "core_chart": {
            "meta": core.get("meta"),
            "angles": core.get("angles"),
            "houses": core.get("houses"),
            "bodies": core["bodies"],
            "aspects": core["aspects"],
            "warnings": core.get("warnings"),
        },
        "analysis": {
            "elements_balance": ebal,
            "modalities_balance": mbal,
            "dignities": digs,
            "retrogrades": [b["name"] for b in core["bodies"] if b.get("retro")],
            "chart_notes": ns,
            "strengths": pros,
            "growth": cons,
        },
        "interpretation": interp,
        "vedic_extras": vedic_extras,
        "remedies": remedies,
        "assets": {"wheel_svg": wheel, "pdf_download_url": None},
    }
    return vm
