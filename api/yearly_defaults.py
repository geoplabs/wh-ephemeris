"""Shared defaults for yearly forecast request handling and calculation."""

DEFAULT_YEARLY_TRANSIT_BODIES = (
    "Sun",
    "Mercury",
    "Venus",
    "Mars",
    "Jupiter",
    "Saturn",
)

WESTERN_YEARLY_TRANSIT_BODIES = (
    *DEFAULT_YEARLY_TRANSIT_BODIES,
    "Uranus",
    "Neptune",
    "Pluto",
)

WESTERN_YEARLY_PROGRESSIONS = {
    "secondary": True,
    "solar_arc": True,
}
