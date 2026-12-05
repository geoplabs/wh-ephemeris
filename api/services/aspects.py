
from math import isfinite


MAJOR = {
    "conjunction": 0,
    "opposition": 180,
    "square": 90,
    "trine": 120,
    "sextile": 60,
    "quincunx": 150,
}

ASPECT_ALIASES = {"inconjunct": "quincunx"}

DEFAULT_ORB = {"default": 5.0, "Sun": 8.0, "Moon": 8.0}


def canonical_aspect(name: str) -> str:
    return ASPECT_ALIASES.get(name, name)


def aspect_angle(name: str) -> float | None:
    canonical = canonical_aspect(name)
    return MAJOR.get(canonical)


def _angle_diff(a: float, b: float) -> float:
    """Return the minimal angular distance between two longitudes."""

    return abs((a - b + 180) % 360 - 180)


def _is_applying(lon1: float, lon2: float, speed1: float, speed2: float, exact: float) -> bool | None:
    """An aspect applies when its distance from exactness is decreasing."""
    signed_separation = (lon1 - lon2 + 180) % 360 - 180
    separation = abs(signed_separation)
    try:
        relative_speed = float(speed1) - float(speed2)
    except (TypeError, ValueError, OverflowError):
        return None
    if not isfinite(relative_speed):
        return None
    separation_rate = (1 if signed_separation > 0 else -1) * relative_speed
    distance_from_exact = separation - exact
    # At exactness, or when relative motion is stationary, direction cannot
    # be truthfully described as applying or separating at that instant.
    if abs(distance_from_exact) <= 1e-8 or abs(separation_rate) <= 1e-12:
        return None
    return distance_from_exact * separation_rate < 0

def find_aspects(positions: dict, policy: dict|None=None) -> list[dict]:
    policy = policy or {"types": list(MAJOR.keys()), "orbs": DEFAULT_ORB}
    res = []
    names = list(positions.keys())
    for i in range(len(names)):
        for j in range(i+1, len(names)):
            p1, p2 = names[i], names[j]
            lon1, lon2 = positions[p1]["lon"], positions[p2]["lon"]
            d = _angle_diff(lon1, lon2)
            matched: set[str] = set()
            for t in policy["types"]:
                canonical = canonical_aspect(t)
                if canonical in matched:
                    continue
                exact = MAJOR.get(canonical)
                if exact is None:
                    continue
                orb_limit = max(policy["orbs"].get(p1, policy["orbs"]["default"]),
                                policy["orbs"].get(p2, policy["orbs"]["default"]))
                if abs(d - exact) <= orb_limit:
                    matched.add(canonical)
                    res.append({
                        "p1": p1,
                        "p2": p2,
                        "type": canonical,
                        "orb": round(abs(d-exact), 2),
                        "applying": _is_applying(
                            lon1, lon2,
                            positions[p1]["speed_lon"], positions[p2]["speed_lon"],
                            exact,
                        ),
                    })
    return sorted(res, key=lambda x: x["orb"])

