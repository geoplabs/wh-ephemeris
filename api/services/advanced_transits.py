"""
Advanced Transit Features for Personalized Daily Horoscopes

This module implements:
1. Station detection (Retrograde/Direct changes)
2. Retrograde category bias
3. Sign changes (Ingresses)
4. Solar relationships (Cazimi, Combust, Under Beams)
5. Enhanced outer-planet windows

Author: WH Ephemeris Team
"""

from datetime import datetime, timedelta, timezone
from functools import lru_cache
import math
from typing import Dict, Any, List, Optional, Tuple
from . import ephem
from .constants import sign_name_from_lon


# ============================================================================
# CONSTANTS
# ============================================================================

# Station windows (hours before/after exact station)
STATION_WINDOWS = {
    "Moon": 12,      # ±12 hours
    "Mercury": 24,   # ±24 hours
    "Venus": 24,     # ±24 hours
    "Sun": 0,        # Sun doesn't go retrograde
    "Mars": 48,      # ±48 hours
    "Jupiter": 72,   # ±72 hours
    "Saturn": 72,    # ±72 hours
    "Uranus": 72,    # ±72 hours
    "Neptune": 72,   # ±72 hours
    "Pluto": 72,     # ±72 hours
    "Chiron": 48,    # ±48 hours
}

# Retrograde category biases
RETROGRADE_CATEGORIES = {
    "Mercury": {
        "areas": ["career", "communication", "logistics", "technology"],
        "ongoing_modifier": 0.2,
        "station_boost": 0.8,
        "description": "Communication, logistics, and technology review period"
    },
    "Venus": {
        "areas": ["love", "finance", "relationships", "aesthetics"],
        "ongoing_modifier": 0.2,
        "station_boost": 0.8,
        "description": "Relationship and financial review period"
    },
    "Mars": {
        "areas": ["career", "health", "assertiveness", "action"],
        "ongoing_modifier": 0.2,
        "station_boost": 0.8,
        "description": "Action and assertiveness recalibration period"
    },
    "Jupiter": {
        "areas": ["career", "growth", "expansion", "opportunities"],
        "ongoing_modifier": 0.15,
        "station_boost": 0.6,
        "description": "Growth and expansion review period"
    },
    "Saturn": {
        "areas": ["career", "structure", "responsibility", "discipline"],
        "ongoing_modifier": 0.15,
        "station_boost": 0.6,
        "description": "Structure and responsibility review period"
    },
}

# Solar proximity thresholds (degrees)
CAZIMI_THRESHOLD = 17 / 60  # ~0.28° (17 arcminutes)
COMBUST_THRESHOLD = 8.0     # 8°
UNDER_BEAMS_THRESHOLD = 17.0  # 17°

# Ingress window (hours around sign change)
INGRESS_WINDOW_HOURS = {
    "Moon": 3,
    "Mercury": 4,
    "Venus": 4,
    "Sun": 6,
    "Mars": 5,
    "Jupiter": 6,
    "Saturn": 6,
    "Uranus": 6,
    "Neptune": 6,
    "Pluto": 6,
}


# ============================================================================
# STATION DETECTION
# ============================================================================

def detect_station(
    planet: str,
    current_speed: float,
    forecast_date: datetime,
    chart_date: datetime,
) -> Optional[Dict[str, Any]]:
    """
    Detect if a planet is stationary (near direction change).
    
    Args:
        planet: Planet name
        current_speed: Current longitudinal speed (degrees/day)
        forecast_date: Date for the forecast
        chart_date: Birth date
        
    Returns:
        Station info dict or None
    """
    # Check if planet can go retrograde
    if planet not in STATION_WINDOWS or STATION_WINDOWS[planet] == 0:
        return None
    
    # Define stationary threshold based on planet
    stationary_thresholds = {
        "Mercury": 0.15,
        "Venus": 0.10,
        "Mars": 0.08,
        "Jupiter": 0.05,
        "Saturn": 0.03,
        "Uranus": 0.02,
        "Neptune": 0.01,
        "Pluto": 0.01,
        "Chiron": 0.03,
    }
    
    threshold = stationary_thresholds.get(planet, 0.05)
    
    # Check if speed is near zero (stationary)
    if abs(current_speed) <= threshold:
        station_type = "stationary_direct" if current_speed >= 0 else "stationary_retrograde"
        
        return {
            "planet": planet,
            "station_type": station_type,
            "speed": current_speed,
            "window_hours": STATION_WINDOWS[planet],
            "is_station": True,
        }
    
    return None


def calculate_station_score(
    station_info: Dict[str, Any],
    aspect: str,
    natal_point: str,
    planet: str,
) -> float:
    """
    Calculate score modifier for station events.
    
    Station affecting angles or luminaries:
    - Mars/Saturn/Outer planets + hard aspects to angles: +1.0 (caution)
    - Venus/Jupiter + soft aspects to luminaries: -0.8 (support)
    
    Args:
        station_info: Station detection result
        aspect: Aspect type (conjunction, square, etc.)
        natal_point: Natal point being aspected
        planet: Transit planet
        
    Returns:
        Score modifier
    """
    if not station_info or not station_info.get("is_station"):
        return 0.0
    
    # Define heavy planets
    heavy_planets = {"Mars", "Saturn", "Uranus", "Neptune", "Pluto"}
    benefics = {"Venus", "Jupiter"}
    hard_aspects = {"conjunction", "square", "opposition"}
    soft_aspects = {"trine", "sextile"}
    angles = {"Ascendant", "Midheaven", "Descendant", "IC"}
    luminaries = {"Sun", "Moon"}
    
    # Mars/Saturn/Outer planets + hard aspects to angles -> Caution
    if planet in heavy_planets and aspect in hard_aspects and natal_point in angles:
        return 1.0
    
    # Venus/Jupiter + soft aspects to luminaries -> Support
    if planet in benefics and aspect in soft_aspects and natal_point in luminaries:
        return -0.8
    
    return 0.0


# ============================================================================
# RETROGRADE CATEGORY BIAS
# ============================================================================

def get_retrograde_bias(planet: str, is_retrograde: bool, is_near_station: bool = False) -> Dict[str, Any]:
    """
    Get retrograde category bias for a planet.
    
    Args:
        planet: Planet name
        is_retrograde: Is planet currently retrograde
        is_near_station: Is planet near a station
        
    Returns:
        Bias info including affected areas and modifiers
    """
    if not is_retrograde or planet not in RETROGRADE_CATEGORIES:
        return {
            "has_bias": False,
            "areas": [],
            "modifier": 0.0,
            "description": ""
        }
    
    category = RETROGRADE_CATEGORIES[planet]
    modifier = category["station_boost"] if is_near_station else category["ongoing_modifier"]
    
    return {
        "has_bias": True,
        "planet": planet,
        "areas": category["areas"],
        "modifier": modifier,
        "description": category["description"],
        "is_near_station": is_near_station,
    }


# ============================================================================
# SIGN CHANGES (INGRESSES)
# ============================================================================

def detect_ingress(
    planet: str,
    current_lon: float,
    forecast_date: datetime,
    natal_positions: Dict[str, float],
) -> Optional[Dict[str, Any]]:
    """
    Detect if a planet is near a sign change (ingress).
    
    Args:
        planet: Planet name
        current_lon: Current longitude
        forecast_date: Forecast date
        natal_positions: Dict of natal planet/angle positions
        
    Returns:
        Ingress info dict or None
    """
    # Calculate degrees to next sign boundary
    current_sign_start = (int(current_lon / 30)) * 30
    next_sign_boundary = current_sign_start + 30
    
    # Distance to next boundary
    degrees_to_boundary = next_sign_boundary - current_lon
    if degrees_to_boundary > 30:
        degrees_to_boundary -= 360
    
    # Also check distance from previous boundary
    degrees_from_boundary = current_lon - current_sign_start
    
    # Ingress window: 3-6 hours, which translates to degrees based on planet speed
    # Approximate: Moon ~0.5°/hour, Mercury ~1.5°/day, etc.
    ingress_thresholds = {
        "Moon": 1.5,      # ~3 hours (Moon moves ~13°/day)
        "Mercury": 0.5,   # ~4 hours
        "Venus": 0.4,     # ~4 hours
        "Sun": 0.25,      # ~6 hours
        "Mars": 0.3,      # ~5 hours
        "Jupiter": 0.02,  # ~6 hours (slow)
        "Saturn": 0.01,   # ~6 hours (slow)
        "Uranus": 0.005,  # ~6 hours (very slow)
        "Neptune": 0.003, # ~6 hours (very slow)
        "Pluto": 0.002,   # ~6 hours (very slow)
    }
    
    threshold = ingress_thresholds.get(planet, 0.5)
    
    # Check if near ingress (either approaching or just passed)
    is_near_ingress = degrees_to_boundary <= threshold or degrees_from_boundary <= threshold
    
    if not is_near_ingress:
        return None
    
    # Determine which sign we're entering/leaving
    current_sign_num = int(current_lon / 30) % 12
    entering_sign = sign_name_from_lon((current_sign_num + 1) * 30 % 360)
    leaving_sign = sign_name_from_lon(current_sign_num * 30)
    
    # Check if ingress hits natal angle/planet (boost if within 1.5°)
    boost = 0.0
    hit_points = []
    for natal_name, natal_lon in natal_positions.items():
        # Check if natal point is near either boundary
        for boundary in [current_sign_start, next_sign_boundary % 360]:
            angular_distance = abs((natal_lon - boundary + 180) % 360 - 180)
            if angular_distance <= 1.5:
                boost = 0.6
                hit_points.append(natal_name)
    
    return {
        "planet": planet,
        "is_ingress": True,
        "leaving_sign": leaving_sign,
        "entering_sign": entering_sign,
        "degrees_to_boundary": min(degrees_to_boundary, degrees_from_boundary),
        "window_hours": INGRESS_WINDOW_HOURS.get(planet, 4),
        "boost": boost,
        "hit_natal_points": hit_points,
    }


# ============================================================================
# SOLAR RELATIONSHIPS
# ============================================================================

def calculate_solar_relationship(planet_lon: float, sun_lon: float) -> Dict[str, Any]:
    """
    Calculate solar relationship (Cazimi, Combust, Under Beams).
    
    Args:
        planet_lon: Planet's ecliptic longitude
        sun_lon: Sun's ecliptic longitude
        
    Returns:
        Solar relationship info
    """
    # Calculate angular distance to Sun
    distance = abs((planet_lon - sun_lon + 180) % 360 - 180)
    
    relationship_type = None
    score_modifier = 0.0
    description = ""
    
    if distance <= CAZIMI_THRESHOLD:
        relationship_type = "cazimi"
        score_modifier = -1.0  # Strong support for planet's topics
        description = "Heart of the Sun - clarity and power"
    elif distance <= COMBUST_THRESHOLD:
        relationship_type = "combust"
        score_modifier = -0.5  # Weakens planet's support
        description = "Combust - planet weakened by Sun"
    elif distance <= UNDER_BEAMS_THRESHOLD:
        relationship_type = "under_beams"
        score_modifier = -0.2  # Minor weakening
        description = "Under the Beams - planet slightly weakened"
    
    return {
        "has_solar_relationship": relationship_type is not None,
        "type": relationship_type,
        "distance_to_sun": round(distance, 4),
        "score_modifier": score_modifier,
        "description": description,
    }


# ============================================================================
# ENHANCED OUTER-PLANET WINDOWS
# ============================================================================

def calculate_enhanced_window(
    planet: str,
    aspect: str,
    natal_point: str,
    standard_window_hours: int,
) -> int:
    """
    Calculate enhanced window duration for outer planets.
    
    Outer planets with hard aspects to Sun/Moon/ASC/MC get longer windows (±24-48h).
    
    Args:
        planet: Transit planet
        aspect: Aspect type
        natal_point: Natal point
        standard_window_hours: Standard window duration
        
    Returns:
        Enhanced window duration in hours
    """
    outer_planets = {"Saturn", "Uranus", "Neptune", "Pluto"}
    hard_aspects = {"square", "opposition"}
    key_points = {"Sun", "Moon", "Ascendant", "Midheaven"}
    
    # Outer planet + hard aspect + key point = extended window
    if planet in outer_planets and aspect in hard_aspects and natal_point in key_points:
        # Saturn: ±24h, Uranus/Neptune/Pluto: ±48h
        if planet == "Saturn":
            return 24
        else:
            return 48
    
    return standard_window_hours


def calculate_outer_planet_score_boost(
    planet: str,
    aspect: str,
    natal_point: str,
    base_score: float,
) -> float:
    """
    Calculate score boost for outer planet hard aspects to key points.
    
    Args:
        planet: Transit planet
        aspect: Aspect type
        natal_point: Natal point
        base_score: Base score from standard calculation
        
    Returns:
        Boosted score
    """
    outer_planets = {"Saturn", "Uranus", "Neptune", "Pluto"}
    hard_aspects = {"square", "opposition"}
    key_points = {"Sun", "Moon", "Ascendant", "Midheaven"}
    
    if planet in outer_planets and aspect in hard_aspects and natal_point in key_points:
        # Boost range: +1.2 to +2.0 depending on planet
        boost_factors = {
            "Saturn": 1.2,
            "Uranus": 1.5,
            "Neptune": 1.5,
            "Pluto": 2.0,
        }
        boost = boost_factors.get(planet, 1.2)
        return base_score + boost
    
    # Soft aspects from Jupiter/Venus get support boost
    benefics = {"Jupiter", "Venus"}
    soft_aspects = {"trine", "sextile"}
    
    if planet in benefics and aspect in soft_aspects:
        return base_score - 1.0
    
    return base_score


# ============================================================================
# VEDIC-SPECIFIC FEATURES
# ============================================================================

def detect_nodal_contact(
    transit_body: str,
    natal_body: str,
    orb: float,
    aspect: str,
) -> Optional[Dict[str, Any]]:
    """
    Detect Rahu/Ketu contacts to luminaries/angles for Vedic charts.
    
    Rahu/Ketu within ≤2° of Sun/Moon/ASC/MC get "fated shift" flavor
    with enhanced significance.
    
    Args:
        transit_body: Transit planet (Rahu or Ketu)
        natal_body: Natal point
        orb: Aspect orb in degrees
        aspect: Aspect type
        
    Returns:
        Nodal contact info dict or None
    """
    nodes = {"Rahu", "Ketu", "TrueNode", "MeanNode"}
    luminaries_angles = {"Sun", "Moon", "Ascendant", "Midheaven", "MC", "ASC"}
    
    # Normalize names
    transit_normalized = transit_body.strip().title()
    natal_normalized = natal_body.strip().title()
    
    # Check if this is a nodal contact to luminary/angle
    is_nodal_contact = (
        transit_normalized in nodes and
        natal_normalized in luminaries_angles and
        orb <= 2.0  # Tight orb for fated significance
    )
    
    if not is_nodal_contact:
        return None
    
    # Calculate bias based on orb tightness
    # Tighter orb = stronger fated influence
    if orb <= 0.5:
        # Very tight (±12h window)
        bias = 0.8
        window_hours = 12
        intensity = "strong"
    elif orb <= 1.0:
        # Tight
        bias = 0.5
        window_hours = 12
        intensity = "moderate"
    else:
        # Within threshold
        bias = 0.3
        window_hours = 12
        intensity = "subtle"
    
    # Determine node type effect
    # Note: TrueNode and MeanNode are the North Node (Rahu in Vedic)
    if transit_normalized in {"Rahu", "Truenode", "Meannode"}:
        node_type = "Rahu"
        description = "Fated amplification - karmic intensification"
        # Rahu amplifies and magnifies
        score_modifier = bias
    else:  # Ketu
        node_type = "Ketu"
        description = "Fated release - karmic culmination"
        # Ketu releases and dissolves
        score_modifier = -bias * 0.7  # Slightly less intense than Rahu
    
    return {
        "has_nodal_contact": True,
        "node_type": node_type,
        "natal_point": natal_normalized,
        "orb": orb,
        "intensity": intensity,
        "bias": bias,
        "score_modifier": score_modifier,
        "window_hours": window_hours,
        "description": description,
    }


def calculate_panchang_influence(
    tithi: Optional[str] = None,
    nakshatra: Optional[str] = None,
    yoga: Optional[str] = None,
    karana: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Calculate influence from Panchang elements for daily microcopy and remedies.
    
    Args:
        tithi: Lunar day (1-30)
        nakshatra: Lunar mansion (1-27)
        yoga: Nitya Yoga (1-27)
        karana: Half-tithi (1-11)
        
    Returns:
        Panchang influence data for microcopy
    """
    # Auspicious Tithis
    auspicious_tithis = {
        "2", "3", "5", "7", "10", "11", "13",  # Generally favorable
    }
    
    # Challenging Tithis
    challenging_tithis = {
        "4", "6", "8", "9", "14",  # Require extra care
    }
    
    # Auspicious Nakshatras (for specific activities)
    auspicious_nakshatras = {
        "1": "Ashwini - swift beginnings",
        "5": "Mrigashira - seeking and exploration",
        "8": "Pushya - nourishment and growth",
        "10": "Magha - ancestral blessings",
        "11": "Purva Phalguni - creative expression",
        "17": "Anuradha - devotion and discipline",
        "22": "Shravana - learning and listening",
        "27": "Revati - completion and transcendence",
    }
    
    panchang_data = {
        "has_panchang": False,
        "tithi_influence": None,
        "nakshatra_cue": None,
        "remedy_timing": None,
        "microcopy": [],
    }
    
    if tithi:
        panchang_data["has_panchang"] = True
        if tithi in auspicious_tithis:
            panchang_data["tithi_influence"] = "favorable"
            panchang_data["microcopy"].append(f"Tithi {tithi} supports clear intentions")
        elif tithi in challenging_tithis:
            panchang_data["tithi_influence"] = "caution"
            panchang_data["microcopy"].append(f"Tithi {tithi} calls for patience")
    
    if nakshatra and nakshatra in auspicious_nakshatras:
        panchang_data["has_panchang"] = True
        panchang_data["nakshatra_cue"] = auspicious_nakshatras[nakshatra]
        panchang_data["microcopy"].append(f"Today's Nakshatra: {auspicious_nakshatras[nakshatra]}")
    
    # Yoga-based timing (some yogas are better for spiritual/material activities)
    auspicious_yogas = {"2", "3", "7", "10", "11", "13", "16", "17", "19", "26"}
    if yoga and yoga in auspicious_yogas:
        panchang_data["has_panchang"] = True
        panchang_data["remedy_timing"] = "favorable"
        panchang_data["microcopy"].append("Today's Yoga supports spiritual practices")
    
    return panchang_data


# ============================================================================
# DECLINATION & PARALLELS (ADVANCED)
# ============================================================================

def calculate_declination_parallel(
    planet_declination: float,
    natal_sun_dec: Optional[float] = None,
    natal_moon_dec: Optional[float] = None,
    orb_deg: float = 1.0,
) -> Dict[str, Any]:
    """
    Calculate parallels and contra-parallels to natal Sun/Moon.
    
    Parallel: Both bodies at the same declination within ``orb_deg``.
    Contra-parallel: Bodies at opposite declinations within ``orb_deg``.
    
    These create subtle influences on mood and clarity windows.
    
    Args:
        planet_declination: Transit planet's declination
        natal_sun_dec: Natal Sun declination
        natal_moon_dec: Natal Moon declination
        orb_deg: Maximum declination separation, in degrees
        
    Returns:
        Declination aspect info
    """
    try:
        orb_limit = float(orb_deg)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("orb_deg must be a finite positive number") from exc
    if not math.isfinite(orb_limit) or orb_limit <= 0:
        raise ValueError("orb_deg must be a finite positive number")

    planet_declination = float(planet_declination)
    if not math.isfinite(planet_declination):
        return {
            "has_declination_aspect": False,
            "aspects": [],
            "total_bias": 0.0,
            "orb_limit": orb_limit,
        }
    
    declination_aspects = {
        "has_declination_aspect": False,
        "aspects": [],
        "total_bias": 0.0,
        "orb_limit": orb_limit,
    }
    
    # Check parallel to natal Sun
    if natal_sun_dec is not None:
        natal_sun_dec = float(natal_sun_dec)
    if natal_sun_dec is not None and math.isfinite(natal_sun_dec):
        diff = abs(planet_declination - natal_sun_dec)
        # Contra-parallel: bodies at opposite declinations (e.g., +18° and -18°)
        # Check if planet and natal have opposite signs and similar magnitudes
        contra_diff = abs(abs(planet_declination) - abs(natal_sun_dec))
        is_opposite_sides = (planet_declination * natal_sun_dec) < 0  # Different signs
        is_same_side = not is_opposite_sides
        
        if is_same_side and diff <= orb_limit:
            # Parallel - harmonious, supportive
            declination_aspects["has_declination_aspect"] = True
            declination_aspects["aspects"].append({
                "type": "parallel",
                "to": "Sun",
                "orb": diff,
                "orb_limit": orb_limit,
                "effect": "clarity_support",
                "bias": -0.3,  # Supportive
            })
            declination_aspects["total_bias"] -= 0.3
        
        elif is_opposite_sides and contra_diff <= orb_limit:
            # Contra-parallel - tension, awareness
            declination_aspects["has_declination_aspect"] = True
            declination_aspects["aspects"].append({
                "type": "contra_parallel",
                "to": "Sun",
                "orb": contra_diff,
                "orb_limit": orb_limit,
                "effect": "clarity_tension",
                "bias": 0.3,  # Minor friction
            })
            declination_aspects["total_bias"] += 0.3
    
    # Check parallel to natal Moon
    if natal_moon_dec is not None:
        natal_moon_dec = float(natal_moon_dec)
    if natal_moon_dec is not None and math.isfinite(natal_moon_dec):
        diff = abs(planet_declination - natal_moon_dec)
        # Contra-parallel: bodies at opposite declinations
        contra_diff = abs(abs(planet_declination) - abs(natal_moon_dec))
        is_opposite_sides = (planet_declination * natal_moon_dec) < 0  # Different signs
        is_same_side = not is_opposite_sides
        
        if is_same_side and diff <= orb_limit:
            # Parallel - emotional attunement
            declination_aspects["has_declination_aspect"] = True
            declination_aspects["aspects"].append({
                "type": "parallel",
                "to": "Moon",
                "orb": diff,
                "orb_limit": orb_limit,
                "effect": "mood_support",
                "bias": -0.3,  # Supportive
            })
            declination_aspects["total_bias"] -= 0.3
        
        elif is_opposite_sides and contra_diff <= orb_limit:
            # Contra-parallel - emotional challenge
            declination_aspects["has_declination_aspect"] = True
            declination_aspects["aspects"].append({
                "type": "contra_parallel",
                "to": "Moon",
                "orb": contra_diff,
                "orb_limit": orb_limit,
                "effect": "mood_tension",
                "bias": 0.3,  # Minor friction
            })
            declination_aspects["total_bias"] += 0.3
    
    return declination_aspects


# ============================================================================
# LUNAR CYCLE EVENTS (HIGH IMPACT, FREQUENT)
# ============================================================================

def detect_lunar_phase(
    moon_lon: float,
    sun_lon: float,
    forecast_datetime: datetime,
) -> Optional[Dict[str, Any]]:
    """
    Detect lunar phase and calculate its influence.
    
    Phases:
    - New Moon (0°): Fresh starts, new beginnings
    - First Quarter (90°): Action, decisions
    - Full Moon (180°): Culmination, tension/release
    - Last Quarter (270°): Review, adjustment
    
    Args:
        moon_lon: Moon longitude in degrees
        sun_lon: Sun longitude in degrees
        forecast_datetime: Current forecast date/time
        
    Returns:
        Lunar phase info dict or None
    """
    # Calculate Sun-Moon angle (Moon ahead of Sun, counterclockwise)
    # Don't use _angle_diff as it returns shortest distance
    angle = (moon_lon - sun_lon) % 360
    
    # Define phase thresholds and windows
    phases = {
        "new_moon": {
            "exact_angle": 0,
            "orb": 8,  # ±8° for detection
            "weight": 0.8,  # Sign is determined via natal aspects (±)
            "window_hours": {
                "core": {"pre": 6, "post": 6},
                "extended": {"pre": 12, "post": 12},
            },
            "description": "Fresh starts and new intentions",
            "banner": "New Moon",
            "tone_line": "Fresh start window – plant seeds and reset focus.",
            "impact_level": "high",
            "keywords": ["beginning", "seed", "intention", "initiate"],
        },
        "first_quarter": {
            "exact_angle": 90,
            "orb": 6,
            "weight": 0.5,
            "window_hours": {
                "core": {"pre": 4, "post": 4},
                "extended": {"pre": 6, "post": 6},
            },
            "description": "Action moment - decisions and momentum",
            "banner": "First Quarter Moon",
            "tone_line": "Action cue – tweak plans and push forward.",
            "impact_level": "medium",
            "keywords": ["action", "decision", "push", "momentum"],
        },
        "full_moon": {
            "exact_angle": 180,
            "orb": 8,
            "weight": 1.0,  # Adjusted based on natal aspects
            "window_hours": {
                "core": {"pre": 6, "post": 6},
                "extended": {"pre": 12, "post": 12},
            },
            "description": "Culmination and release",
            "banner": "Full Moon",
            "tone_line": "Peak tides – revelations and culmination moments.",
            "impact_level": "high",
            "keywords": ["culmination", "release", "harvest", "revelation"],
        },
        "last_quarter": {
            "exact_angle": 270,
            "orb": 6,
            "weight": 0.5,
            "window_hours": {
                "core": {"pre": 4, "post": 4},
                "extended": {"pre": 6, "post": 6},
            },
            "description": "Review and adjustment moment",
            "banner": "Last Quarter Moon",
            "tone_line": "Refine + release – course correct and integrate.",
            "impact_level": "medium",
            "keywords": ["review", "adjust", "refine", "release"],
        },
    }
    
    # Find matching phase
    for phase_name, phase_data in phases.items():
        diff = abs(angle - phase_data["exact_angle"])
        # Handle wrap-around for angles near 0°/360°
        if diff > 180:
            diff = 360 - diff
        if diff <= phase_data["orb"]:
            return {
                "has_lunar_phase": True,
                "phase_name": phase_name,
                "angle": angle,
                "orb_from_exact": diff,
                "base_weight": phase_data["weight"],
                "window_hours": phase_data["window_hours"],
                "description": phase_data["description"],
                "keywords": phase_data["keywords"],
                "banner": phase_data["banner"],
                "tone_line": phase_data["tone_line"],
                "impact_level": phase_data["impact_level"],
            }
    
    return None


def calculate_lunar_phase_score(
    phase_info: Dict[str, Any],
    natal_aspects: Optional[Dict[str, Any]] = None,
    special_moon: Optional[Dict[str, Any]] = None,
) -> float:
    """
    Calculate score modifier for lunar phase based on natal aspects and amplifiers.

    - New Moon: ±0.8 based on natal luminary/angle connections.
    - Full Moon: +1.0 for hard aspects to luminaries/angles, -0.6 for supportive ones.
    - First/Last Quarter: +/-0.5 leaning based on action or refinement cues.
    - Supermoon/Micromoon: Applies +/-10-15% amplification to New/Full Moon scores.

    Args:
        phase_info: Lunar phase info from detect_lunar_phase
        natal_aspects: Optional natal aspect information
        special_moon: Optional supermoon/micromoon metadata for amplification

    Returns:
        Score modifier
    """
    if not phase_info or not phase_info.get("has_lunar_phase"):
        return 0.0
    
    base_weight = phase_info["base_weight"]
    phase_name = phase_info["phase_name"]

    luminaries_angles = {"sun", "moon", "ascendant", "midheaven", "mc", "asc"}
    hard_aspects = {"square", "opposition"}
    soft_aspects = {"trine", "sextile"}
    conjunctions = {"conjunction"}

    def _normalize(value: Optional[str]) -> str:
        return value.strip().lower() if isinstance(value, str) else ""

    aspect_type = _normalize(natal_aspects.get("aspect_type")) if natal_aspects else ""
    natal_point_normalized = (
        _normalize(natal_aspects.get("natal_point")) if natal_aspects else ""
    )

    score = base_weight

    if phase_name == "new_moon":
        # Default to supportive reset
        score = 0.8
        if natal_aspects and natal_point_normalized in luminaries_angles:
            if aspect_type in hard_aspects:
                score = -0.8
            elif aspect_type in soft_aspects or aspect_type in conjunctions:
                score = 0.8

    elif phase_name == "full_moon":
        score = base_weight
        if natal_aspects and natal_point_normalized in luminaries_angles:
            if aspect_type in hard_aspects:
                score = 1.0
            elif aspect_type in soft_aspects:
                score = -0.6
            elif aspect_type in conjunctions:
                score = base_weight

    elif phase_name in {"first_quarter", "last_quarter"}:
        score = base_weight
        if natal_aspects and natal_point_normalized in luminaries_angles:
            if aspect_type in soft_aspects:
                score = -abs(base_weight)
            elif aspect_type in hard_aspects | conjunctions:
                score = abs(base_weight)

    # Apply supermoon/micromoon amplification for relevant phases
    if (
        special_moon
        and special_moon.get("has_special_moon")
        and phase_name in {"new_moon", "full_moon"}
    ):
        score *= special_moon.get("amplification_factor", 1.0)

    return score


def detect_void_of_course_moon(
    moon_lon: float,
    moon_speed: float,
    forecast_datetime: datetime,
    next_sign_ingress_time: Optional[datetime] = None,
    voc_start: Optional[datetime] = None,
    voc_end: Optional[datetime] = None,
) -> Optional[Dict[str, Any]]:
    """
    Detect Void-of-Course Moon periods.
    
    VoC Moon = Moon has made its last major aspect in current sign
    before changing signs. This is a "low-signal period" for execution.
    
    Effect: -0.3 to all "go/decide" suggestions; prefer "prep/review".
    
    Args:
        moon_lon: Moon longitude
        moon_speed: Moon speed (deg/day)
        forecast_datetime: Current time
        next_sign_ingress_time: When Moon enters next sign
        voc_start: Actual VoC start time if known
        voc_end: Actual VoC end time if known
        
    Returns:
        VoC Moon info or None
    """
    current_sign = int(moon_lon / 30)
    # Prefer explicit VoC spans when supplied
    if voc_start and voc_end and voc_start < voc_end:
        if voc_start <= forecast_datetime < voc_end:
            total_seconds = (voc_end - voc_start).total_seconds()
            elapsed_seconds = (forecast_datetime - voc_start).total_seconds()
            remaining_seconds = (voc_end - forecast_datetime).total_seconds()
            total_hours = total_seconds / 3600

            return {
                "is_void_of_course": True,
                "window": {
                    "start": voc_start,
                    "end": voc_end,
                    "total_hours": total_hours,
                    "elapsed_hours": max(elapsed_seconds / 3600, 0.0),
                    "remaining_hours": max(remaining_seconds / 3600, 0.0),
                },
                "next_sign": current_sign + 1,
                "effect": "Low-signal period - favor preparation over execution",
                "score_modifier": -0.3,
                "banner": "Void of Course Moon",
                "tone_line": "Low-signal window – prep/review beats go-time.",
                "modifiers": {"decision": -0.3, "execution": -0.3},
                "recommended_activities": [
                    "Review existing plans",
                    "Organize and prepare",
                    "Rest and reflect",
                    "Avoid major launches or decisions",
                ],
            }
        # Outside explicit VoC window
        return None

    # Calculate Moon's current sign for heuristic fallback
    next_sign_boundary = (current_sign + 1) * 30

    # Calculate hours until sign change
    degrees_to_boundary = next_sign_boundary - moon_lon
    if degrees_to_boundary < 0:
        degrees_to_boundary += 360

    # Moon moves ~13°/day = ~0.54°/hour
    hours_to_boundary = (degrees_to_boundary / moon_speed) * 24 if moon_speed else 0

    # VoC typically lasts 0-48 hours
    is_voc = degrees_to_boundary <= 3.0 and hours_to_boundary <= 12

    if is_voc:
        end_time = (
            next_sign_ingress_time
            if next_sign_ingress_time
            else forecast_datetime + timedelta(hours=hours_to_boundary)
        )

        return {
            "is_void_of_course": True,
            "window": {
                "start": forecast_datetime,
                "end": end_time,
                "total_hours": max(hours_to_boundary, 0.0),
                "remaining_hours": max(hours_to_boundary, 0.0),
            },
            "next_sign": current_sign + 1,
            "effect": "Low-signal period - favor preparation over execution",
            "score_modifier": -0.3,
            "banner": "Void of Course Moon",
            "tone_line": "Low-signal window – prep/review beats go-time.",
            "modifiers": {"decision": -0.3, "execution": -0.3},
            "recommended_activities": [
                "Review existing plans",
                "Organize and prepare",
                "Rest and reflect",
                "Avoid major launches or decisions",
            ],
        }

    return None


def detect_supermoon_micromoon(
    moon_distance_km: float,
    phase_info: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    """
    Detect Supermoon (perigee) or Micromoon (apogee) and amplify effects.
    
    Supermoon: Moon at perigee (~356,500 km)
    Micromoon: Moon at apogee (~406,700 km)
    
    Effect: Amplify/dampen Full/New Moon by ±10-15%
    
    Args:
        moon_distance_km: Moon's distance from Earth in km
        phase_info: Lunar phase info (to check if New/Full)
        
    Returns:
        Supermoon/Micromoon info or None
    """
    # Average distance: ~384,400 km
    # Perigee: ~356,500 km (92.7% of average)
    # Apogee: ~406,700 km (105.8% of average)
    
    AVG_DISTANCE = 384400
    PERIGEE_THRESHOLD = 360000  # Within 360,000 km
    APOGEE_THRESHOLD = 405000   # Beyond 405,000 km
    
    if moon_distance_km < PERIGEE_THRESHOLD:
        # Supermoon - amplify effects
        amplification = 1.15  # +15%
        amplification_percent = 15
        type_name = "supermoon"
        description = "Enhanced lunar influence - emotions and events amplified"
        tone_line = "Lunar spotlight – everything feels bigger and louder."
    elif moon_distance_km > APOGEE_THRESHOLD:
        # Micromoon - dampen effects
        amplification = 0.90  # -10%
        amplification_percent = -10
        type_name = "micromoon"
        description = "Subdued lunar influence - gentler energies"
        tone_line = "Muted tides – keep expectations lighter and softer."
    else:
        return None

    # Only significant if during New or Full Moon
    if phase_info and phase_info.get("phase_name") in {"new_moon", "full_moon"}:
        return {
            "has_special_moon": True,
            "type": type_name,
            "distance_km": moon_distance_km,
            "amplification_factor": amplification,
            "amplification_percent": amplification_percent,
            "description": description,
            "banner": "Supermoon" if type_name == "supermoon" else "Micromoon",
            "tone_line": tone_line,
            "impact_level": "high" if type_name == "supermoon" else "subtle",
        }

    return None


def detect_out_of_bounds_moon(
    moon_declination: float,
) -> Optional[Dict[str, Any]]:
    """
    Detect Out-of-Bounds Moon (declination > ~23.44°).
    
    Effect: Add volatility flag (+0.3 caution), highlight emotional spikes.
    
    Args:
        moon_declination: Moon's declination in degrees
        
    Returns:
        OOB Moon info or None
    """
    # Ecliptic obliquity: ~23.44°
    OBLIQUITY = 23.44
    
    abs_dec = abs(moon_declination)
    
    if abs_dec > OBLIQUITY:
        intensity = "moderate" if abs_dec <= 25 else "strong"
        return {
            "is_out_of_bounds": True,
            "declination": moon_declination,
            "intensity": intensity,
            "caution_modifier": 0.3,
            "description": "Heightened emotional volatility - stay grounded",
            "banner": "Out-of-Bounds Moon",
            "tone_line": "Volatility spike – emotions swing wider than usual.",
            "volatility_flag": True,
            "keywords": ["intense", "unpredictable", "emotional", "volatility"],
        }
    
    return None


# ============================================================================
# Internal helpers
# ============================================================================

def _refine_eclipse_alignment(
    forecast_datetime: datetime,
    target_angle: float,
    search_hours: int = 9,
) -> Optional[Dict[str, Any]]:
    """Refine an approximate lunation timestamp toward the exact alignment.

    We occasionally evaluate the Sun/Moon relationship a few hours away from the
    true New or Full Moon because the transit engine samples the sky at a fixed
    cadence.  This helper walks forward and backward in one hour increments to
    locate the closest alignment and returns the updated positional data.  When
    the Swiss ephemeris is unavailable (such as inside lightweight test doubles)
    the refinement silently falls back to the original values.

    Args:
        forecast_datetime: The approximate timestamp supplied by the caller.
        target_angle: ``0`` for New Moon checks or ``180`` for Full Moon.
        search_hours: Total hours (in each direction) to scan for a better
            alignment.  ``9`` hours safely covers half-day sampling cadences.

    Returns:
        Mapping with refined ``angle``, ``moon_lon``, ``sun_lon``, ``moon_lat``,
        ``node_lon`` (when available), and the timestamp that produced the
        closest alignment.  ``None`` when refinement is not possible.
    """

    if not isinstance(forecast_datetime, datetime):
        return None

    best: Optional[Tuple[float, float, datetime, Dict[str, float], Dict[str, float], Optional[Dict[str, float]]]] = None

    try:
        base = forecast_datetime.astimezone(tz=timezone.utc) if forecast_datetime.tzinfo else forecast_datetime.replace(tzinfo=timezone.utc)
    except Exception:
        base = forecast_datetime

    for offset in range(-search_hours, search_hours + 1):
        try:
            sample_dt = base + timedelta(hours=offset)
            date_str = sample_dt.strftime("%Y-%m-%d")
            time_str = sample_dt.strftime("%H:%M:%S")
            jd = ephem.to_jd_utc(date_str, time_str, "UTC")
            positions = ephem.positions_ecliptic(jd)
        except Exception:
            return None

        sun = positions.get("Sun") if positions else None
        moon = positions.get("Moon") if positions else None
        node = positions.get("TrueNode") if positions else None

        if not sun or not moon:
            continue

        from .aspects import _angle_diff

        sample_angle = abs(_angle_diff(moon.get("lon", 0.0), sun.get("lon", 0.0)))
        if sample_angle > 180:
            sample_angle = 360 - sample_angle

        delta = abs(sample_angle - target_angle)

        if best is None or delta < best[0]:
            best = (delta, sample_angle, sample_dt, moon, sun, node)

    if not best:
        return None

    delta, sample_angle, sample_dt, moon, sun, node = best
    result = {
        "angle": sample_angle,
        "datetime": sample_dt,
        "moon_lon": moon.get("lon", 0.0),
        "moon_lat": moon.get("lat", 0.0),
        "sun_lon": sun.get("lon", 0.0),
    }
    if node:
        result["node_lon"] = node.get("lon")
    return result


# ============================================================================
# ECLIPSES (RARE, VERY HIGH IMPACT)
# ============================================================================

def detect_eclipse(
    moon_lon: float,
    sun_lon: float,
    moon_lat: float,  # Moon's ecliptic latitude
    forecast_datetime: datetime,
    natal_positions: Optional[Dict[str, float]] = None,
    visible_from_location: Optional[bool] = None,
    visibility_weight: float = 0.15,
    node_lon: Optional[float] = None,
) -> Optional[Dict[str, Any]]:
    """
    Detect solar and lunar eclipses.
    
    Solar Eclipse: New Moon near nodes (lat ≤ ~1.5°)
    Lunar Eclipse: Full Moon near nodes (lat ≤ ~1.3°)

    Weights:
    - Solar total: +2.2, partial: +1.4 (grazing partial: +1.1)
    - Lunar total: +2.0, partial: +1.3, penumbral: +0.8
    
    Personalization: evaluated at the authoritative maximum against named
    natal Sun/Moon/ASC/MC contacts (not against the scan-time positions).
    
    Args:
        moon_lon: Moon longitude
        sun_lon: Sun longitude
        moon_lat: Moon's ecliptic latitude (distance from ecliptic)
        forecast_datetime: Current date/time
        natal_positions: Dict of natal positions {body: longitude}; used by
            the peak-position personalization helper after this event resolves.
        visible_from_location: Whether eclipse is visible at observer's location
        visibility_weight: Optional percent boost (0.10-0.20) applied if visible
        node_lon: Optional longitude of the lunar node used for
            additional validation.  When provided, the Moon must be within
            ~15° of either node for the eclipse to be considered valid.  This
            extra guard rails the detection so that routine lunations close to
            the ecliptic no longer create false eclipse events.
        
    Returns:
        Eclipse info or None
    """
    from .aspects import _angle_diff
    
    # Calculate Sun-Moon angle
    angle = abs(_angle_diff(moon_lon, sun_lon))
    if angle > 180:
        angle = 360 - angle

    # Check if near New or Full Moon (tightened thresholds)
    is_new = angle <= 6  # Within 6° of New Moon (was 10°)
    is_full = abs(angle - 180) <= 6  # Within 6° of Full Moon (was 10°)

    if not (is_new or is_full):
        return None

    target_angle = 0.0 if is_new else 180.0
    angle_to_target = abs(angle - target_angle)

    if angle_to_target > 2.0:
        refined = _refine_eclipse_alignment(forecast_datetime, target_angle)
        if refined:
            forecast_datetime = refined.get("datetime", forecast_datetime)
            moon_lon = refined.get("moon_lon", moon_lon)
            sun_lon = refined.get("sun_lon", sun_lon)
            moon_lat = refined.get("moon_lat", moon_lat)
            if refined.get("node_lon") is not None:
                node_lon = refined["node_lon"]
            angle = refined.get("angle", angle)
            if angle > 180:
                angle = 360 - angle
            angle_to_target = abs(angle - target_angle)
        if angle_to_target > 2.0:
            return None

    # Check if Moon is near nodes (ecliptic latitude close to 0)
    abs_lat = abs(moon_lat)

    if node_lon is not None:
        # Consider both ascending and descending nodes
        node_diff = abs(_angle_diff(moon_lon, node_lon))
        if node_diff > 180:
            node_diff = 360 - node_diff
        south_node = (node_lon + 180.0) % 360
        south_diff = abs(_angle_diff(moon_lon, south_node))
        if south_diff > 180:
            south_diff = 360 - south_diff

        if min(node_diff, south_diff) > 15.0:
            # Too far from the nodes – this is an ordinary lunation.
            return None

    # Eclipse thresholds (expanded for nuanced classification)
    SOLAR_TOTAL_LAT = 0.5
    SOLAR_PARTIAL_MAX_LAT = 1.5
    LUNAR_TOTAL_LAT = 0.3
    LUNAR_PARTIAL_LAT = 0.9
    LUNAR_PENUMBRAL_LAT = 1.3

    eclipse_info = None

    if is_new and abs_lat <= SOLAR_PARTIAL_MAX_LAT:
        # Solar Eclipse
        if abs_lat <= SOLAR_TOTAL_LAT:
            eclipse_type = "total"
            base_weight = 2.2
            description = "Solar Eclipse (Total) - major new chapter"
            tone_line = "Sun reboot – destiny hands you a blank page."
        else:
            eclipse_type = "partial"
            # Stronger partials get more weight than grazing ones
            if abs_lat <= 1.1:
                base_weight = 1.4
                description = "Solar Eclipse (Partial) - potent reset energy"
                tone_line = "Sun shadow – rewrite the rules of engagement."
            else:
                base_weight = 1.1
                description = "Solar Eclipse (Partial) - subtle yet fated course correction"
                tone_line = "Grazing solar shadow – subtle but meaningful adjustments."

        display_label = eclipse_type.title()
        eclipse_info = {
            "has_eclipse": True,
            "eclipse_category": "solar",
            "eclipse_type": eclipse_type,
            "base_weight": base_weight,
            "description": description,
            "banner": f"Solar Eclipse ({display_label})",
            "tone_line": tone_line,
            "impact_level": "very_high",
            "keywords": ["reset", "breakthrough", "new chapter", "fated shift", eclipse_type],
        }

    elif is_full and abs_lat <= LUNAR_PENUMBRAL_LAT:
        # Lunar Eclipse
        if abs_lat <= LUNAR_TOTAL_LAT:
            eclipse_type = "total"
            base_weight = 2.0
            banner = "Blood Moon Lunar Eclipse (Total)"
            description = "Blood Moon Lunar Eclipse (Total) - culmination and release"
            tone_line = "Blood Moon peak – emotional tides surge."
            impact_level = "very_high"
            keywords = ["blood moon", "revelation", "culmination", "release", "transformation"]
        elif abs_lat <= LUNAR_PARTIAL_LAT:
            eclipse_type = "partial"
            base_weight = 1.3
            banner = "Lunar Eclipse (Partial)"
            description = "Lunar Eclipse (Partial) - emotional turning point"
            tone_line = "Lunar spotlight – revelations surface."
            impact_level = "very_high"
            keywords = ["revelation", "culmination", "release", "transformation", "partial eclipse"]
        else:
            eclipse_type = "penumbral"
            base_weight = 0.8
            banner = "Penumbral Lunar Eclipse"
            description = "Penumbral Lunar Eclipse - subtle emotional recalibration"
            tone_line = "Soft lunar shadow – subtle emotional recalibration."
            impact_level = "high"
            keywords = ["penumbral", "subtle shift", "culmination", "integration"]

        eclipse_info = {
            "has_eclipse": True,
            "eclipse_category": "lunar",
            "eclipse_type": eclipse_type,
            "base_weight": base_weight,
            "description": description,
            "banner": banner,
            "tone_line": tone_line,
            "impact_level": impact_level,
            "keywords": keywords,
        }

        if eclipse_type == "total":
            eclipse_info["aliases"] = ["Blood Moon"]

    if not eclipse_info:
        return None

    eclipse_family = str(eclipse_info.get("eclipse_category") or "")
    authoritative = _swisseph_eclipse_for_day(
        forecast_datetime.year,
        forecast_datetime.month,
        forecast_datetime.day,
        is_solar=eclipse_family == "solar",
    ) if isinstance(forecast_datetime, datetime) else None
    if not authoritative:
        # Latitude and phase alone can flag a nearby lunation, not confirm its
        # event type and maximum. Omit uncertain detections from report timelines.
        return None

    authoritative_type, peak_dt = authoritative
    family_label = "Solar" if eclipse_family == "solar" else "Lunar"
    eclipse_info["eclipse_type"] = authoritative_type
    eclipse_info["classification_source"] = "swisseph"
    eclipse_info["description"] = f"{authoritative_type.title()} {family_label} Eclipse"
    eclipse_info["banner"] = f"{authoritative_type.title()} {family_label} Eclipse"
    eclipse_info["tone_line"] = (
        "A calculated eclipse; read its chart contacts alongside the wider forecast."
    )
    eclipse_info["keywords"] = [authoritative_type, "eclipse", "review"]
    eclipse_info["impact_level"] = (
        "high" if authoritative_type == "penumbral" else "very_high"
    )
    if authoritative_type == "total" and eclipse_family == "lunar":
        eclipse_info["aliases"] = ["Blood Moon"]
    else:
        eclipse_info.pop("aliases", None)

    try:
        peak_dt = peak_dt.astimezone(timezone.utc)
    except Exception:
        peak_dt = None

    if peak_dt:
        eclipse_info["peak_datetime_utc"] = peak_dt.isoformat().replace("+00:00", "Z")

    # Do not infer personalization from the scan sample. The authoritative
    # eclipse maximum can be hours away from that sample, so the caller must
    # evaluate natal contacts from positions recalculated at peak_datetime_utc.
    eclipse_info["personalization_boost"] = 0.0
    eclipse_info["personalized_natal_contacts"] = []
    eclipse_info["personalization_basis"] = "awaiting_authoritative_peak_positions"

    if visible_from_location:
        eclipse_info["visibility_boost"] = visibility_weight

    # Calculate window phases (build → peak → settle)
    eclipse_info["windows"] = {
        "build": {
            "start_offset_hours": -12,
            "end_offset_hours": 0,
            "description": "Energy building",
        },
        "peak": {
            "start_offset_hours": -1,
            "end_offset_hours": 1,
            "description": "Maximum intensity",
        },
        "settle": {
            "start_offset_hours": 0,
            "end_offset_hours": 6,
            "description": "Integration period",
        },
    }

    return eclipse_info


@lru_cache(maxsize=64)
def _swisseph_eclipse_for_day(
    year: int, month: int, day: int, *, is_solar: bool
) -> Optional[Tuple[str, datetime]]:
    """Resolve an eclipse's physical subtype and maximum from Swiss Ephemeris."""
    try:
        import swisseph as swe

        midnight = swe.julday(year, month, day, 0.0, swe.GREG_CAL)
        search = swe.sol_eclipse_when_glob if is_solar else swe.lun_eclipse_when
        wanted = swe.ECL_ALLTYPES_SOLAR if is_solar else swe.ECL_ALLTYPES_LUNAR
        candidates = []
        for start, backwards in ((midnight - 2.0, False), (midnight + 2.0, True)):
            flags, times = search(start, swe.FLG_SWIEPH, wanted, backwards=backwards)
            peak_jd = float(times[0])
            if abs(peak_jd - midnight) <= 1.5:
                candidates.append((abs(peak_jd - midnight), int(flags), peak_jd))
        if not candidates:
            return None
        _, flags, peak_jd = min(candidates, key=lambda item: item[0])

        if is_solar:
            if flags & swe.ECL_ANNULAR_TOTAL:
                eclipse_type = "hybrid"
            elif flags & swe.ECL_TOTAL:
                eclipse_type = "total"
            elif flags & swe.ECL_ANNULAR:
                eclipse_type = "annular"
            elif flags & swe.ECL_PARTIAL:
                eclipse_type = "partial"
            else:
                return None
        else:
            if flags & swe.ECL_TOTAL:
                eclipse_type = "total"
            elif flags & swe.ECL_PARTIAL:
                eclipse_type = "partial"
            elif flags & swe.ECL_PENUMBRAL:
                eclipse_type = "penumbral"
            else:
                return None

        year, month, day, hour = swe.revjul(peak_jd, swe.GREG_CAL)
        peak = datetime(year, month, day, tzinfo=timezone.utc) + timedelta(hours=hour)
        return eclipse_type, peak
    except Exception:
        return None


def calculate_eclipse_score(
    eclipse_info: Dict[str, Any],
) -> float:
    """
    Calculate total score modifier for eclipse.
    
    Args:
        eclipse_info: Eclipse info from detect_eclipse
        
    Returns:
        Total score modifier
    """
    if not eclipse_info or not eclipse_info.get("has_eclipse"):
        return 0.0
    
    base_weight = eclipse_info["base_weight"]
    personalization_boost = eclipse_info.get("personalization_boost", 0.0)
    visibility_boost = eclipse_info.get("visibility_boost", 0.0)

    # Apply personalization boost (20-40% increase) and optional visibility bonus
    total_score = base_weight * (1 + personalization_boost)
    if visibility_boost:
        total_score *= 1 + visibility_boost

    return total_score


def apply_eclipse_peak_personalization(
    eclipse_info: Dict[str, Any],
    eclipse_longitude_at_peak: Optional[float],
    natal_positions: Optional[Dict[str, Any]],
    *,
    max_orb_degrees: float = 2.0,
) -> Dict[str, Any]:
    """Attach measured close conjunctions from the authoritative eclipse peak.

    The event's eclipse luminary is evaluated at the verified maximum. Only
    named natal Sun/Moon/ASC/MC points within the stated orb are returned as
    personal contacts; scan-time positions are never used.
    """
    from .aspects import _angle_diff

    info = dict(eclipse_info or {})
    contacts: List[Dict[str, Any]] = []
    peak_verified = False
    try:
        peak_dt = datetime.fromisoformat(str(info.get("peak_datetime_utc") or "").replace("Z", "+00:00"))
        peak_verified = peak_dt.tzinfo is not None and peak_dt.utcoffset() is not None
    except (TypeError, ValueError, OverflowError):
        pass
    try:
        peak_lon = float(eclipse_longitude_at_peak)
        requested_orb_limit = float(max_orb_degrees)
        orb_limit = min(2.0, requested_orb_limit) if math.isfinite(requested_orb_limit) else math.nan
    except (TypeError, ValueError, OverflowError):
        peak_lon = math.nan
        orb_limit = math.nan
    closest_orb = None
    peak_position_verified = peak_verified and math.isfinite(peak_lon) and math.isfinite(orb_limit) and orb_limit > 0
    if peak_position_verified:
        for point in ("Sun", "Moon", "Ascendant", "Midheaven"):
            if not isinstance(natal_positions, dict) or point not in natal_positions:
                continue
            value = natal_positions.get(point)
            if isinstance(value, dict):
                if value.get("calculation_status") == "unavailable":
                    continue
                value = value.get("lon", value.get("longitude"))
            try:
                natal_lon = float(value)
            except (TypeError, ValueError, OverflowError):
                continue
            if not math.isfinite(natal_lon):
                continue
            separation = _angle_diff(peak_lon, natal_lon)
            if separation <= orb_limit:
                closest_orb = separation if closest_orb is None else min(closest_orb, separation)
                contacts.append({
                    "point": point,
                    "aspect": "conjunction",
                    "orb": round(float(separation), 4),
                    "natal_longitude": natal_lon % 360.0,
                    "eclipse_longitude": peak_lon % 360.0,
                    "orb_limit": orb_limit,
                })

    contacts.sort(key=lambda contact: (contact["orb"], contact["point"].casefold()))
    info["personalized_natal_contacts"] = contacts
    info["personalization_boost"] = (
        0.4 if closest_orb is not None and closest_orb <= 1.0
        else 0.2 if closest_orb is not None
        else 0.0
    )
    info["personalization_basis"] = (
        "verified_peak_eclipse_point_to_natal_point_conjunction"
        if contacts else "no_qualifying_peak_contact" if peak_position_verified
        else "no_authoritative_peak_position"
    )
    return info

