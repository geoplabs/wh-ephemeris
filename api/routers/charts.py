from fastapi import APIRouter, HTTPException
from hashlib import sha256
import os
from ..schemas import ComputeRequest, ComputeResponse, BodyOut, MetaOut
from ..schemas.charts import (
    BirthChartWheel,
    BirthChartWheelSign,
    SimpleBirthChartRequest,
    SimpleBirthChartResponse,
    SimpleChartPoint,
    SimpleBirthDetails,
)
from ..services import ephem, houses as houses_svc, aspects as aspects_svc, vedic as vedic_svc
from ..services.constants import SIGN_NAMES, sign_name_from_lon
from ..services.chart_settings import normalize_chart_settings

router = APIRouter(prefix="/v1/charts", tags=["charts"])

_SIMPLE_PLANET_ORDER = (
    "Sun", "Moon", "Mercury", "Venus", "Mars", "Jupiter", "Saturn", "Uranus", "Neptune", "Pluto"
)
_PLANET_GLYPHS = {
    "Sun": "☉",
    "Moon": "☽",
    "Mercury": "☿",
    "Venus": "♀",
    "Mars": "♂",
    "Jupiter": "♃",
    "Saturn": "♄",
    "Uranus": "♅",
    "Neptune": "♆",
    "Pluto": "♇",
}
_SIGN_GLYPHS = {
    "Aries": "♈",
    "Taurus": "♉",
    "Gemini": "♊",
    "Cancer": "♋",
    "Leo": "♌",
    "Virgo": "♍",
    "Libra": "♎",
    "Scorpio": "♏",
    "Sagittarius": "♐",
    "Capricorn": "♑",
    "Aquarius": "♒",
    "Pisces": "♓",
}


def _simple_chart_point(
    *,
    label: str,
    body: str,
    kind: str,
    glyph: str,
    longitude: float,
    ascendant_longitude: float,
    retrograde: bool | None = None,
    speed: float | None = None,
) -> SimpleChartPoint:
    longitude = float(longitude) % 360.0
    sign = sign_name_from_lon(longitude)
    degree_in_sign = longitude % 30.0
    degree = int(degree_in_sign)
    minute = int(round((degree_in_sign - degree) * 60.0))
    if minute >= 60:
        if degree < 29:
            degree += 1
            minute = 0
        else:
            degree, minute = 29, 59
    return SimpleChartPoint(
        kind=kind,
        label=label,
        body=body,
        glyph=glyph,
        sign=sign,
        sign_glyph=_SIGN_GLYPHS[sign],
        longitude_degrees=round(longitude, 6),
        degree_in_sign=round(degree_in_sign, 6),
        degree=degree,
        minute=minute,
        degree_display=f"{sign} {degree}°{minute:02d}′",
        retrograde=retrograde,
        motion=("retrograde" if retrograde else "direct") if retrograde is not None else None,
        speed_degrees_per_day=round(float(speed), 6) if speed is not None else None,
        wheel_angle_degrees=round((longitude - ascendant_longitude + 180.0) % 360.0, 6),
    )

@router.post("/compute", response_model=ComputeResponse)
def compute_chart(req: ComputeRequest):
    ephem.init_paths(os.getenv("EPHEMERIS_DIR"))
    try:
        chart_input = normalize_chart_settings(req.model_dump(mode="json"))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    options = chart_input.get("options") or {}
    sidereal = (chart_input["system"] == "vedic")
    ayan = options.get("ayanamsha", "lahiri") if sidereal else None
    house_system = chart_input["house_system"]

    # JD
    jd = ephem.to_jd_utc(chart_input["date"], chart_input["time"], chart_input["place"]["tz"])
    # Positions
    pos = ephem.positions_ecliptic(jd, sidereal=sidereal, ayanamsha=ayan)

    # Houses / Angles
    angles, out_houses, warnings = None, None, []
    if chart_input.get("time_known", True):
        hs = houses_svc.houses(
            jd,
            chart_input["place"]["lat"],
            chart_input["place"]["lon"],
            system=house_system,
            sidereal=sidereal,
            ayanamsha=ayan or "lahiri",
        )
        angles = {"ascendant": round(hs["asc"], 4), "mc": round(hs["mc"], 4)}
        out_houses = [{"num": i+1, "cusp_lon": round(hs["cusps"][i], 4)} for i in range(12)]
        # assign houses to bodies
        body_house = {}
        for name, p in pos.items():
            body_house[name] = houses_svc.house_of(p["lon"], hs["cusps"])
    else:
        warnings.append("Birth time unknown; using solar whole-sign fallback for houses.")
        # House 1 = Sun sign; set houses array to None (since no exact cusps)
        body_house = {}
        sun_lon = pos["Sun"]["lon"]
        # whole-sign assignment by sign offset
        start_sign = int(sun_lon // 30) % 12
        for name, p in pos.items():
            sidx = int(p["lon"] // 30) % 12
            # distance in signs from start_sign, 0..11
            dist = (sidx - start_sign) % 12
            body_house[name] = dist + 1
        angles, out_houses = None, None

    # Bodies out
    bodies = []
    for name, p in pos.items():
        b = BodyOut(
            name=name,
            lon=round(p["lon"], 4),
            lat=round(p.get("lat", 0.0), 8),
            sign=sign_name_from_lon(p["lon"]),
            house=body_house.get(name),
            retro=p["retro"],
            speed=round(p["speed_lon"], 6),
        )
        if sidereal and name == "Moon":
            b.nakshatra = vedic_svc.nakshatra_from_lon_sidereal(p["lon"])
        bodies.append(b)

    # Aspects
    asp = aspects_svc.find_aspects(pos)

    # Meta & id
    seed = f"{chart_input['system']}|{chart_input['date']}|{chart_input['time']}|{chart_input['place']['lat']:.6f}|{chart_input['place']['lon']:.6f}|{chart_input['place']['tz']}|{house_system}|{ayan or ''}"
    chart_id = "cht_" + sha256(seed.encode()).hexdigest()[:24]

    meta = MetaOut(
        engine="wh-ephemeris",
        engine_version=ephem.ENGINE_VERSION,
        zodiac=chart_input["zodiac"],
        house_system=house_system,
        ayanamsha=ayan,
        backend=("moseph" if os.getenv("EPHEMERIS_BACKEND","swieph")=="moseph" else "swieph"),
        warnings=(warnings or None)
    )
    return ComputeResponse(
        chart_id=chart_id,
        meta=meta,
        angles=angles,
        houses=out_houses,
        bodies=bodies,
        aspects=asp
    )


@router.post("/birth", response_model=SimpleBirthChartResponse)
def compute_simple_birth_chart(req: SimpleBirthChartRequest):
    """Return Western tropical placements and wheel coordinates for the app."""
    local_time = req.local_birth_time
    if len(local_time) == 5:
        local_time = f"{local_time}:00"
    chart_request = ComputeRequest(
        system="western",
        zodiac="tropical",
        house_system="whole_sign",
        date=req.birth_date.isoformat(),
        time=local_time,
        time_known=True,
        place={
            "lat": req.birthplace.latitude,
            "lon": req.birthplace.longitude,
            "tz": req.birthplace.timezone,
        },
    )
    try:
        chart = compute_chart(chart_request)
        if not chart.angles or chart.angles.get("ascendant") is None:
            raise ValueError("A rising sign could not be calculated from the supplied birth time and location.")
        birth_utc = ephem.to_utc_datetime(
            req.birth_date.isoformat(), local_time, req.birthplace.timezone
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    ascendant_longitude = float(chart.angles["ascendant"]) % 360.0
    bodies_by_name = {body.name: body for body in chart.bodies}
    missing_bodies = [name for name in _SIMPLE_PLANET_ORDER if name not in bodies_by_name]
    if missing_bodies:
        raise HTTPException(status_code=500, detail="Required planetary placements are unavailable.")

    markers = [
        _simple_chart_point(
            label=name,
            body=name,
            kind="planet",
            glyph=_PLANET_GLYPHS[name],
            longitude=bodies_by_name[name].lon,
            ascendant_longitude=ascendant_longitude,
            retrograde=bodies_by_name[name].retro,
            speed=bodies_by_name[name].speed,
        )
        for name in _SIMPLE_PLANET_ORDER
    ]
    rising = _simple_chart_point(
        label="Rising",
        body="Ascendant",
        kind="ascendant",
        glyph="ASC",
        longitude=ascendant_longitude,
        ascendant_longitude=ascendant_longitude,
    )
    display_rows = [*markers[:2], rising, *markers[2:]]

    wheel_signs = []
    for index, sign in enumerate(SIGN_NAMES):
        longitude_start = float(index * 30)
        start_angle = (longitude_start - ascendant_longitude + 180.0) % 360.0
        wheel_signs.append(
            BirthChartWheelSign(
                sign=sign,
                glyph=_SIGN_GLYPHS[sign],
                longitude_start_degrees=longitude_start,
                start_angle_degrees=round(start_angle, 6),
                end_angle_degrees=round(start_angle + 30.0, 6),
            )
        )

    return SimpleBirthChartResponse(
        chart_id=chart.chart_id,
        birth_details=SimpleBirthDetails(
            birth_date=req.birth_date,
            local_birth_time=req.local_birth_time,
            timezone=req.birthplace.timezone,
            latitude=req.birthplace.latitude,
            longitude=req.birthplace.longitude,
            birth_time_utc=birth_utc.isoformat(timespec="seconds").replace("+00:00", "Z"),
        ),
        display_rows=display_rows,
        wheel=BirthChartWheel(
            rotation_degrees=round((180.0 - ascendant_longitude) % 360.0, 6),
            signs=wheel_signs,
            markers=markers,
        ),
        meta={
            "engine": chart.meta.engine,
            "engine_version": chart.meta.engine_version,
            "backend": chart.meta.backend,
            "calculation": "western_tropical_geocentric",
        },
    )
