"""Shared, calculation-independent symbols for career report charts."""

from pathlib import Path
from functools import lru_cache
from math import cos, radians, sin

from reportlab.pdfbase.ttfonts import TTFontFace

FONT_DIR = Path(__file__).resolve().parent.parent / "assets" / "fonts"
SYMBOL_FONT = "NotoSymbols"
SYMBOLS2_FONT = "NotoSymbols2"
FONT_FILES = {
    SYMBOL_FONT: FONT_DIR / "NotoSansSymbols-Regular.ttf",
    SYMBOLS2_FONT: FONT_DIR / "NotoSansSymbols2-Regular.ttf",
}

PLANET_CODEPOINTS = {
    "sun": 0x2609, "moon": 0x263D, "mercury": 0x263F,
    "venus": 0x2640, "mars": 0x2642, "jupiter": 0x2643,
    "saturn": 0x2644, "uranus": 0x2645, "neptune": 0x2646,
    "pluto": 0x2647, "northnode": 0x260A, "southnode": 0x260B, "chiron": 0x26B7,
}
ZODIAC_NAMES = (
    "Aries", "Taurus", "Gemini", "Cancer", "Leo", "Virgo",
    "Libra", "Scorpio", "Sagittarius", "Capricorn", "Aquarius", "Pisces",
)
ZODIAC_CODEPOINTS = {name: 0x2648 + index for index, name in enumerate(ZODIAC_NAMES)}
HOUSE_ROMAN = ("I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X", "XI", "XII")
HOUSE_THEMES = (
    "Identity", "Resources", "Communication", "Roots", "Creativity", "Daily work",
    "Partnerships", "Shared resources", "Exploration", "Career", "Networks", "Inner life",
)
# Explanatory UI pictograms, not traditional astrological house symbols.
HOUSE_ICON_CODEPOINTS = (
    0x25C9, 0x25C6, 0x2709, 0x2302, 0x2726, 0x2699,
    0x2194, 0x25C8, 0x2708, 0x2605, 0x26D3, 0x25CB,
)
ASPECT_CODEPOINTS = {
    "conjunction": 0x260C, "conjunct": 0x260C, "sextile": 0x26B9,
    "square": 0x25A1, "trine": 0x25B3, "opposition": 0x260D,
    "quincunx": 0x26BB,
}
ASPECT_ANGLES = {"conjunction": 0, "conjunct": 0, "sextile": 60,
                 "square": 90, "trine": 120, "opposition": 180}


def planet_key(name: object) -> str:
    value = "".join(char for char in str(name or "").casefold() if char.isalnum())
    if value in {"truenode", "truenorthnode", "northnodetrue", "meannode", "meannorthnode", "northnodemean", "rahu"}:
        return "northnode"
    if value in {"southnode", "truesouthnode", "ketu"}:
        return "southnode"
    return value


def planet_glyph(name: object) -> str:
    codepoint = PLANET_CODEPOINTS.get(planet_key(name))
    return chr(codepoint) if codepoint else ""


def symbol_font(glyph: str) -> str:
    symbols2 = {0x2609, 0x25A1, 0x25B3, 0x25C9, 0x25C6, 0x2709, 0x2726,
                0x25C8, 0x25CB, 0x2605, 0x26D3, 0x2708}
    return SYMBOLS2_FONT if ord(glyph) in symbols2 else SYMBOL_FONT


@lru_cache(maxsize=1)
def verify_symbol_fonts() -> None:
    """Fail at rendering time rather than silently drawing .notdef boxes."""
    coverage = {name: TTFontFace(str(path)).charToGlyph for name, path in FONT_FILES.items()}
    required = set(PLANET_CODEPOINTS.values()) | set(ZODIAC_CODEPOINTS.values()) | set(ASPECT_CODEPOINTS.values()) | set(HOUSE_ICON_CODEPOINTS)
    missing = [f"U+{codepoint:04X}" for codepoint in sorted(required)
               if codepoint not in coverage[symbol_font(chr(codepoint))]]
    if missing:
        raise ValueError("Career symbol fonts lack required glyphs: " + ", ".join(missing))


def wheel_body_positions(bodies: list[dict]) -> list[tuple[dict, float, float, float, float]]:
    """Return collision-spaced marker centers and exact-longitude anchor points.

    Coordinates are fractions of the outer wheel radius; y points upward.
    The small anchor stays at the calculated longitude while a leader line
    connects it to any marker shifted for legibility.
    """
    placed: list[tuple[float, float]] = []
    result = []
    valid = []
    for body in bodies:
        try:
            longitude = float(body["lon"]) % 360
        except (KeyError, TypeError, ValueError):
            continue
        if planet_glyph(body.get("name")):
            valid.append((longitude, body))
    for longitude, body in sorted(valid, key=lambda pair: pair[0]):
        theta = radians(90 - longitude)
        anchor_x, anchor_y = .74 * cos(theta), .74 * sin(theta)
        options = []
        for offset in (0, 8, -8, 16, -16, 24, -24, 32, -32, 40, -40, 48, -48, 56, -56):
            shifted = theta + radians(offset)
            for radius in (.55, .42, .67):
                x, y = radius * cos(shifted), radius * sin(shifted)
                clearance = min(((((x - px) ** 2 + (y - py) ** 2) ** .5)
                                 for px, py in placed), default=1.0)
                options.append((clearance, -abs(offset), x, y))
        chosen = next((candidate for candidate in options if candidate[0] >= .135),
                      max(options, key=lambda candidate: (candidate[0], candidate[1])))
        x, y = chosen[2], chosen[3]
        placed.append((x, y))
        result.append((body, x, y, anchor_x, anchor_y))
    return result
