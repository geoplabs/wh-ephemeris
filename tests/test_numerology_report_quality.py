from datetime import date

from api.services.numerology.calculator import calculate_numerology, reduction_path
from api.services.numerology.report import build_numerology_report


def test_sample_report_math_and_requested_years_are_explicit():
    report = build_numerology_report(
        birth_date=date(2000, 1, 2),
        full_birth_name="TEST PROFILE",
        forecast_year=2027,
        as_of_date=date(2026, 12, 19),
    )

    assert report["core_numbers"]["life_path"]["value"] == 5
    assert report["core_numbers"]["expression"]["value"] == 1
    assert report["core_numbers"]["soul_urge"]["value"] == 7
    assert report["core_numbers"]["personality"]["value"] == 3
    assert report["core_sections"][1]["label"] == "Expression / Destiny"
    assert report["personal_year"] == 5
    assert [(item["year"], item["number"]) for item in report["previous_personal_years"]] == [
        (2025, 3),
        (2026, 4),
    ]
    assert [item["pinnacle"] for item in report["timing"]["pinnacles"]] == [3, 4, 7, 3]
    assert report["timing"]["challenges"] == [1, 0, 1, 1]
    assert report["special_numbers"]["karmic_debt"] == []
    assert report["special_numbers"]["master_numbers"] == []


def test_karmic_debt_and_master_numbers_are_detected_by_position_and_path():
    assert reduction_path(49) == [49, 13, 4]
    report = build_numerology_report(
        birth_date=date(1990, 6, 14),
        full_birth_name="MAYA",
        forecast_year=2027,
        as_of_date=date(2026, 12, 19),
    )

    debts = report["special_numbers"]["karmic_debt"]
    assert {item["position"] for item in debts} >= {
        "Expression / Destiny",
        "Birthday",
    }
    assert {item["display"] for item in debts} >= {"13/4", "14/5"}
    masters = report["special_numbers"]["master_numbers"]
    assert {item["position"] for item in masters} >= {"Personality", "Pinnacle 1"}
    assert all(item["display"] == "11/2" for item in masters)


def test_calculator_exposes_auditable_reduction_paths():
    result = calculate_numerology(
        date(2000, 1, 2),
        "TEST PROFILE",
        forecast_year=2027,
        as_of_date=date(2026, 12, 19),
    )
    assert result["core_numbers"]["expression"]["reduction_path"] == [55, 10, 1]
    assert result["timing"]["pinnacles"][0]["pinnacle_reduction_path"] == [3]
