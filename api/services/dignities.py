RULERS = {
    "Aries": "Mars",
    "Taurus": "Venus",
    "Gemini": "Mercury",
    "Cancer": "Moon",
    "Leo": "Sun",
    "Virgo": "Mercury",
    "Libra": "Venus",
    "Scorpio": "Mars",
    "Sagittarius": "Jupiter",
    "Capricorn": "Saturn",
    "Aquarius": "Saturn",
    "Pisces": "Jupiter",
}
EXALT = {
    "Sun": "Aries",
    "Moon": "Taurus",
    "Mercury": "Virgo",
    "Venus": "Pisces",
    "Mars": "Capricorn",
    "Jupiter": "Cancer",
    "Saturn": "Libra",
}
SIGNS = tuple(RULERS)
OPPOSITE = {sign: SIGNS[(index + 6) % 12] for index, sign in enumerate(SIGNS)}
DETRIMENT = {
    planet: {OPPOSITE[sign] for sign, ruler in RULERS.items() if ruler == planet}
    for planet in set(RULERS.values())
}
FALL = {planet: OPPOSITE[sign] for planet, sign in EXALT.items()}


def dignity_for(planet: str, sign: str) -> str:
    if sign == EXALT.get(planet):
        return "exaltation"
    if FALL.get(planet) == sign:
        return "fall"
    if RULERS.get(sign) == planet:
        return "domicile"
    if sign in DETRIMENT.get(planet, ()):
        return "detriment"
    return "neutral"
