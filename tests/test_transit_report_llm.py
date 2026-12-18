import asyncio
import json

import pytest

from api.services import transit_report


def _word_text(count: int, label: str) -> str:
    return " ".join([label] + [f"detail{index}" for index in range(count - 1)])


def _two_sentence_text(first_count: int, second_count: int, label: str) -> str:
    return f"{_word_text(first_count, label)}. {_word_text(second_count, 'Additional context')} ."


def _report_fixture(system: str) -> dict:
    return {
        "meta": {"system": system},
        "window": {"from": "2027-01-01", "to": "2027-12-31"},
        "overview": _word_text(130, "Fallback overview"),
        "events": [
            {
                "id": f"E{index:03d}",
                "event_type": "graha_drishti" if system == "vedic" else "natal_contact",
                "contact": f"Calculated contact {index}",
                "start_date": f"2027-{(index % 12) + 1:02d}-01",
                "end_date": f"2027-{(index % 12) + 1:02d}-04",
                "transit_sign": "Libra" if system == "vedic" else None,
                "natal_sign": "Aries" if system == "vedic" else None,
                "natal_house": 7,
                "evidence": {"aspect_number": 7} if system == "vedic" else {"orb_deg": 1.2},
                "score": 4.0,
                "interpretation": _word_text(60, f"Fallback event {index}"),
            }
            for index in range(1, 25)
        ],
        "life_areas": {
            key: {
                "title": key,
                "evidence_contacts": [f"Calculated {key} evidence"],
                "narrative": _word_text(100, f"Fallback {key}"),
            }
            for key in ("career_business", "money_finances", "love_relationships", "health_wellbeing")
        },
        "monthly_timeline": [
            {
                "key": f"2027-{month:02d}", "label": f"Month {month}",
                "event_count": 2, "highlights": [f"Calculated highlight {month}"],
                "narrative": _word_text(100, f"Fallback month {month}"),
            }
            for month in range(1, 13)
        ],
    }


@pytest.mark.parametrize(
    ("system", "method_phrase"),
    [
        ("western", "Western tropical degree-based aspects"),
        ("vedic", "Vedic sidereal sign-based Gochar and Parashari Graha Drishti"),
    ],
)
def test_llm_report_generation_has_budget_and_merges_all_sections(monkeypatch, system, method_phrase):
    report = _report_fixture(system)
    captured = {}

    async def fake_generate(system_prompt, user_prompt, **kwargs):
        captured.update({"system_prompt": system_prompt, "user_prompt": user_prompt, **kwargs})
        request = json.loads(user_prompt)
        response = {
            "overview": _word_text(125, "Overview"),
            "life_areas": {
                key: _word_text(95, key)
                for key in request["life_areas"]
            },
            "monthly_forecasts": [
                {"month": item["key"], "text": _word_text(95, item["label"])}
                for item in request["months"]
            ],
            "interpretations": [
                {"event_id": item["id"], "text": _word_text(60, item["contact"])}
                for item in request["events"]
            ],
        }
        return json.dumps(response), "gpt-6-luna"

    monkeypatch.setattr(transit_report, "generate_section_text_with_metadata", fake_generate)
    overview, model, interpreted_count = asyncio.run(transit_report._interpret_with_llm(report))

    assert model == "gpt-6-luna"
    assert interpreted_count == 24
    assert len(overview.split()) == 125
    assert method_phrase in captured["system_prompt"]
    assert captured["response_format"] == {"type": "json_object"}
    assert captured["max_tokens"] == 7500
    assert all(90 <= len(item["narrative"].split()) <= 115 for item in report["life_areas"].values())
    assert all(
        90 <= len(item.get("narrative", "").split()) <= 110
        for item in report["monthly_timeline"]
    )
    assert all(55 <= len(item["interpretation"].split()) <= 80 for item in report["events"])


def test_llm_report_generation_keeps_fallback_when_sections_miss_requested_lengths(monkeypatch):
    report = _report_fixture("vedic")
    original_areas = {key: value["narrative"] for key, value in report["life_areas"].items()}
    original_months = {item["key"]: item["narrative"] for item in report["monthly_timeline"]}
    original_events = {item["id"]: item["interpretation"] for item in report["events"]}
    captured = {}

    async def fake_generate(system_prompt, user_prompt, **kwargs):
        captured.update({"system_prompt": system_prompt, "user_prompt": user_prompt, **kwargs})
        request = json.loads(user_prompt)
        response = {
            "overview": _word_text(100, "Short overview"),
            "life_areas": {
                key: _word_text(80, key) for key in request["life_areas"]
            },
            "monthly_forecasts": [
                {"month": item["key"], "text": _word_text(80, item["label"])}
                for item in request["months"]
            ],
            "interpretations": [
                {"event_id": item["id"], "text": _word_text(30, item["contact"])}
                for item in request["events"]
            ],
        }
        return json.dumps(response), "gpt-6-luna"

    monkeypatch.setattr(transit_report, "generate_section_text_with_metadata", fake_generate)
    overview, _model, interpreted_count = asyncio.run(transit_report._interpret_with_llm(report))

    assert overview == report["overview"]
    assert interpreted_count == 0
    assert {key: value["narrative"] for key, value in report["life_areas"].items()} == original_areas
    assert {item["key"]: item["narrative"] for item in report["monthly_timeline"]} == original_months
    assert {item["id"]: item["interpretation"] for item in report["events"]} == original_events


@pytest.mark.parametrize(
    ("system", "expected_event_count"),
    [("western", 12), ("vedic", 18)],
)
def test_llm_event_batch_scales_with_window_and_system(
    monkeypatch, system, expected_event_count
):
    report = _report_fixture(system)
    report["monthly_timeline"] = report["monthly_timeline"][:6]
    captured = {}

    async def fake_generate(system_prompt, user_prompt, **kwargs):
        captured.update({"user_prompt": user_prompt, **kwargs})
        request = json.loads(user_prompt)
        response = {
            "overview": _word_text(125, "Overview"),
            "life_areas": {key: _word_text(95, key) for key in request["life_areas"]},
            "monthly_forecasts": [
                {"month": item["key"], "text": _word_text(95, item["label"])}
                for item in request["months"]
            ],
            "interpretations": [
                {"event_id": item["id"], "text": _word_text(60, item["contact"])}
                for item in request["events"]
            ],
        }
        return json.dumps(response), "gpt-6-luna"

    monkeypatch.setattr(transit_report, "generate_section_text_with_metadata", fake_generate)
    _overview, _model, interpreted_count = asyncio.run(transit_report._interpret_with_llm(report))
    request = json.loads(captured["user_prompt"])

    assert len(request["events"]) == expected_event_count
    assert interpreted_count == expected_event_count
    assert captured["max_tokens"] == 700 + 4 * 200 + 6 * 200 + expected_event_count * 150


def test_llm_sections_trim_overlong_copy_at_sentence_boundaries(monkeypatch):
    report = _report_fixture("vedic")
    captured = {}

    async def fake_generate(system_prompt, user_prompt, **kwargs):
        request = json.loads(user_prompt)
        response = {
            "overview": _two_sentence_text(125, 40, "Overview"),
            "life_areas": {
                key: _two_sentence_text(95, 25, key)
                for key in request["life_areas"]
            },
            "monthly_forecasts": [
                {"month": item["key"], "text": _two_sentence_text(95, 20, item["label"])}
                for item in request["months"]
            ],
            "interpretations": [
                {"event_id": item["id"], "text": _two_sentence_text(60, 25, item["contact"])}
                for item in request["events"]
            ],
        }
        captured["request"] = request
        return json.dumps(response), "gpt-6-luna"

    monkeypatch.setattr(transit_report, "generate_section_text_with_metadata", fake_generate)
    overview, _model, interpreted_count = asyncio.run(transit_report._interpret_with_llm(report))

    assert len(overview.split()) == 125
    assert interpreted_count == len(captured["request"]["events"])
    assert all(len(item["narrative"].split()) == 95 for item in report["life_areas"].values())
    assert all(90 <= len(item["narrative"].split()) <= 110 for item in report["monthly_timeline"])
    assert all(55 <= len(item["interpretation"].split()) <= 80 for item in report["events"][:interpreted_count])
