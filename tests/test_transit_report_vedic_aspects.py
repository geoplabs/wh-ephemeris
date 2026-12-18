from datetime import date

from api.services import transit_report
from api.services import transit_report_pdf


def test_vedic_aspect_distances_include_universal_seventh_and_special_full_aspects():
    assert transit_report._vedic_aspect_distances("Rahu") == {7}
    assert transit_report._vedic_aspect_distances("Ketu") == {7}
    assert transit_report._vedic_aspect_distances("Mars") == {4, 7, 8}
    assert transit_report._vedic_aspect_distances("Jupiter") == {5, 7, 9}
    assert transit_report._vedic_aspect_distances("Saturn") == {3, 7, 10}


def test_vedic_natal_chart_displays_rahu_and_ketu_at_opposite_signs():
    natal = {
        "time_known": True,
        "house_system": "whole_sign",
        "lagna_sign_index": 2,
        "bodies": [{
            "name": "TrueNode", "longitude": 286.53, "sign_index": 9,
            "sign": "Capricorn", "degree_text": "16 deg 32 min", "house": 8,
            "retrograde": False,
        }],
    }

    vedic_bodies = transit_report_pdf._transit_chart_display_bodies(natal, "vedic")
    western_bodies = transit_report_pdf._transit_chart_display_bodies(natal, "western")

    assert [(item["name"], item["sign"], item["house"]) for item in vedic_bodies] == [
        ("Rahu", "Capricorn", 8),
        ("Ketu", "Cancer", 2),
    ]
    assert [item["name"] for item in western_bodies] == ["TrueNode"]
    assert natal["bodies"][0]["name"] == "TrueNode"


def test_vedic_transit_report_uses_rashi_chart_while_western_keeps_wheel():
    natal = {"body_by_name": {}, "houses": [], "time_known": False}

    assert isinstance(
        transit_report_pdf._natal_chart_visual(natal, "vedic"),
        transit_report_pdf._VedicSouthIndianRashiChart,
    )
    assert isinstance(
        transit_report_pdf._natal_chart_visual(natal, "western"),
        transit_report_pdf._NatalChartWheel,
    )


def test_vedic_month_fallback_and_gochar_interpretations_meet_requested_lengths():
    month = {
        "key": "2027-01",
        "label": "January 2027",
        "event_count": 16,
        "opportunity_index": 2,
        "review_index": 5,
    }
    events = [
        {
            "id": "E001",
            "event_type": "graha_drishti",
            "transit_body": "Jupiter",
            "transit_sign": "Leo",
            "natal_body": "Mercury",
            "natal_sign": "Sagittarius",
            "aspect_number": 5,
            "start_date": "2027-01-01",
            "end_date": "2027-01-24",
            "natal_house_theme": "rest, reflection and work behind the scenes",
            "score": 4.0,
            "contact": "Jupiter's fifth-sign aspect to natal Mercury",
        },
        {
            "id": "E002",
            "event_type": "graha_drishti",
            "transit_body": "Saturn",
            "transit_sign": "Pisces",
            "natal_body": "Moon",
            "natal_sign": "Virgo",
            "aspect_number": 7,
            "start_date": "2027-01-01",
            "end_date": "2027-06-02",
            "natal_house_theme": "learning, travel and wider perspectives",
            "score": 3.0,
            "contact": "Saturn's seventh-sign aspect to natal Moon",
        },
    ]

    transit_report._monthly_narratives([month], events, "vedic")
    month_text = month["narrative"]
    gochar_text = transit_report._transit_event_interpretation(
        {
            "event_type": "gochar_period",
            "transit_body": "Mars",
            "transit_sign": "Leo",
            "start_date": "2027-01-01",
            "end_date": "2027-01-24",
        },
        "vedic",
    )
    ingress_text = transit_report._transit_event_interpretation(
        {
            "event_type": "gochar_ingress",
            "transit_body": "Jupiter",
            "start_date": "2027-01-25",
            "end_date": "2027-01-25",
            "evidence": {
                "from_sign": "Gemini",
                "to_sign": "Cancer",
                "from_house_lagna": 8,
                "to_house_lagna": 7,
            },
        },
        "vedic",
    )

    assert 90 <= len(month_text.split()) <= 110
    assert "Jupiter's fifth-sign aspect from Leo" in month_text
    assert "sign-based Graha Drishti" in month_text
    assert 55 <= len(gochar_text.split()) <= 80
    assert 55 <= len(ingress_text.split()) <= 80


def test_vedic_daily_events_emit_seventh_aspects_from_rahu_and_ketu(monkeypatch):
    monkeypatch.setattr(
        transit_report.ephem,
        "positions_ecliptic",
        lambda *_args, **_kwargs: {
            "Jupiter": {"lon": 0.0},
            "Saturn": {"lon": 30.0},
            "Mars": {"lon": 60.0},
            "TrueNode": {"lon": 0.0},
        },
    )
    chart = {
        "place": {"tz": "UTC"},
        "options": {"ayanamsha": "lahiri", "lunar_node": "true"},
        "time_known": True,
    }
    signs = {
        "Sun": (10, "Aquarius"),
        "Moon": (7, "Scorpio"),
        "Mercury": (0, "Aries"),
        "Venus": (6, "Libra"),
        "Mars": (4, "Leo"),
        "Jupiter": (4, "Leo"),
        "Saturn": (5, "Virgo"),
    }
    natal = {
        "body_by_name": {
            name: {"sign_index": sign_index, "sign": sign}
            for name, (sign_index, sign) in signs.items()
        }
    }

    events, _snapshots, _ingresses = transit_report._vedic_daily_events(
        chart, natal, date(2027, 1, 1), date(2027, 1, 1), {}
    )

    contacts = {
        (event["transit_body"], event["natal_body"], event["aspect_number"])
        for event in events
        if event.get("event_type") == "graha_drishti"
    }
    assert ("Rahu", "Venus", 7) in contacts
    assert ("Ketu", "Mercury", 7) in contacts
    # Existing classical special full aspects remain in place.
    assert ("Jupiter", "Mars", 5) in contacts
    assert ("Saturn", "Sun", 10) in contacts
    assert ("Mars", "Moon", 5) not in contacts
    ketu_merc = next(
        event for event in events
        if event.get("event_type") == "graha_drishti"
        and event["transit_body"] == "Ketu"
        and event["natal_body"] == "Mercury"
    )
    assert ketu_merc["transit_sign"] == "Libra"
    assert ketu_merc["evidence"]["transit_sign"] == "Libra"
    assert "Ketu in Libra" in ketu_merc["interpretation"]
    assert all(
        event["aspect_strength"] == "full"
        for event in events
        if event.get("event_type") == "graha_drishti"
    )
    assert all(
        55 <= len(event["interpretation"].split()) <= 80
        for event in events
        if event.get("event_type") in {"gochar_period", "gochar_ingress"}
    )
