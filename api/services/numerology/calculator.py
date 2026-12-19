"""Reproducible arithmetic for the sample report's Pythagorean convention.

This module has no astrology or ephemeris dependency. Every value is derived
from the supplied birth date and Latin A-Z birth-name spelling.
"""

from __future__ import annotations

import calendar
import re
import unicodedata
from datetime import date
from typing import Any


NUMEROLOGY_METHOD_VERSION = "pythagorean-wh-sample-v2"
MASTER_NUMBERS = frozenset({11, 22, 33})
KARMIC_DEBT_NUMBERS = frozenset({13, 14, 16, 19})
VOWELS = frozenset("AEIOU")
LETTER_VALUES = {
    letter: (index % 9) + 1
    for index, letter in enumerate("ABCDEFGHIJKLMNOPQRSTUVWXYZ")
}


def reduce_number(value: int, *, preserve_masters: bool = True) -> int:
    """Reduce a non-negative integer by digit addition.

    Core values and Pinnacles preserve 11, 22, and 33. Personal cycles call
    this with ``preserve_masters=False`` and always resolve to 1-9.
    """
    value = abs(int(value))
    while value > 9:
        if preserve_masters and value in MASTER_NUMBERS:
            return value
        value = sum(int(digit) for digit in str(value))
    return value


def reduction_path(value: int, *, preserve_masters: bool = True) -> list[int]:
    """Return every value encountered while reducing an integer.

    Keeping the intermediate values lets the report show the compound route
    behind a reduced result (for example, 49 -> 13 -> 4) without changing the
    underlying arithmetic convention.
    """
    value = abs(int(value))
    path = [value]
    while path[-1] > 9:
        current = path[-1]
        if preserve_masters and current in MASTER_NUMBERS:
            break
        path.append(sum(int(digit) for digit in str(current)))
    return path


def number_base(value: int) -> int:
    """Return the single-digit base of a value, including master numbers."""
    return reduce_number(value, preserve_masters=False)


def number_display(value: int) -> str:
    """Format master numbers with their reduced base, e.g. ``11/2``."""
    if value in MASTER_NUMBERS:
        return f"{value}/{number_base(value)}"
    return str(value)


def _name_parts(full_birth_name: str) -> list[str]:
    if not isinstance(full_birth_name, str):
        raise ValueError("full_birth_name must be text.")
    for character in full_birth_name:
        if character in "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz":
            continue
        category = unicodedata.category(character)
        if category.startswith(("Z", "P")):
            continue
        if category.startswith("N"):
            raise ValueError("full_birth_name must not contain digits.")
        if category.startswith(("L", "M")):
            raise ValueError(
                "full_birth_name must use Latin A-Z letters. Confirm transliteration before submitting names with diacritics or in another script."
            )
        raise ValueError("full_birth_name may contain only Latin A-Z letters, spaces, and punctuation.")
    full_birth_name = " ".join(full_birth_name.split())
    letters_and_spaces = "".join(
        character
        for character in full_birth_name
        if character in "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz" or character.isspace()
    )
    parts = re.findall(r"[A-Za-z]+", letters_and_spaces)
    if not parts:
        raise ValueError("full_birth_name must contain at least one Latin letter.")
    return parts


def _number_record(label: str, value: int, raw_value: int, calculation: str) -> dict[str, Any]:
    return {
        "label": label,
        "value": value,
        "display": number_display(value),
        "base": number_base(value),
        "raw_value": raw_value,
        "reduction_path": reduction_path(raw_value),
        "calculation": calculation,
        "available": True,
    }


def _age_on(birth_date: date, as_of_date: date) -> int:
    if as_of_date < birth_date:
        raise ValueError("The report date cannot be earlier than the birth date.")
    anniversary = (birth_date.month, birth_date.day)
    if birth_date.month == 2 and birth_date.day == 29 and not calendar.isleap(as_of_date.year):
        # This report advances leap-day birthdays on March 1 in non-leap years.
        anniversary = (3, 1)
    return as_of_date.year - birth_date.year - (
        (as_of_date.month, as_of_date.day) < anniversary
    )


def _cycle_number(value: int) -> int:
    return reduce_number(value, preserve_masters=False)


def _pinnacles_and_challenges(birth_date: date, life_path: int) -> dict[str, Any]:
    month = _cycle_number(birth_date.month)
    day = _cycle_number(birth_date.day)
    year = _cycle_number(birth_date.year)

    pinnacle_operands = [
        (month, day),
        (day, year),
        (reduce_number(month + day), reduce_number(day + year)),
        (month, year),
    ]
    pinnacle_raw_totals = [left + right for left, right in pinnacle_operands]
    pinnacles = [reduce_number(total) for total in pinnacle_raw_totals]

    challenge_operands = [
        (month, day),
        (day, year),
        (abs(month - day), abs(day - year)),
        (month, year),
    ]
    challenges = [abs(left - right) for left, right in challenge_operands]
    pinnacle_formulas = []
    for (left, right), raw_total, value in zip(
        pinnacle_operands, pinnacle_raw_totals, pinnacles
    ):
        result = str(raw_total)
        if raw_total != value or value in MASTER_NUMBERS:
            result += f" → {number_display(value)}"
        pinnacle_formulas.append(f"{left} + {right} = {result}")
    challenge_formulas = [
        f"|{left} - {right}| = {value}"
        for (left, right), value in zip(challenge_operands, challenges)
    ]

    first_end = 36 - number_base(life_path)
    ranges = [
        (0, first_end),
        (first_end + 1, first_end + 9),
        (first_end + 10, first_end + 18),
        (first_end + 19, None),
    ]
    stages = [
        {
            "stage": index + 1,
            "start_age": start,
            "end_age": end,
            "age_label": f"Birth-{end}" if index == 0 else (
                f"{start}+" if end is None else f"{start}-{end}"
            ),
            "pinnacle": pinnacles[index],
            "pinnacle_display": number_display(pinnacles[index]),
            "pinnacle_raw_value": pinnacle_raw_totals[index],
            "pinnacle_reduction_path": reduction_path(pinnacle_raw_totals[index]),
            "pinnacle_formula": pinnacle_formulas[index],
            "challenge": challenges[index],
            "challenge_formula": challenge_formulas[index],
        }
        for index, (start, end) in enumerate(ranges)
    ]

    period_end = first_end + 27
    periods = [
        {"name": "Early phase", "start_age": 0, "end_age": first_end, "number": month},
        {"name": "Development", "start_age": first_end + 1, "end_age": period_end, "number": day},
        {"name": "Later phase", "start_age": period_end + 1, "end_age": None, "number": year},
    ]
    for period in periods:
        period["age_label"] = (
            f"Birth-{period['end_age']}" if period["start_age"] == 0 else (
                f"{period['start_age']}+" if period["end_age"] is None else
                f"{period['start_age']}-{period['end_age']}"
            )
        )
    return {
        "components": {"month": month, "day": day, "year": year},
        "pinnacles": stages,
        "challenges": challenges,
        "periods": periods,
        "first_pinnacle_end_age": first_end,
        "development_period_end_age": period_end,
    }


def calculate_numerology(
    birth_date: date,
    full_birth_name: str,
    *,
    forecast_year: int,
    as_of_date: date,
) -> dict[str, Any]:
    """Calculate every value used in the 36-page sample report."""
    if not isinstance(birth_date, date):
        raise ValueError("birth_date must be a calendar date.")
    if not isinstance(as_of_date, date):
        raise ValueError("as_of_date must be a calendar date.")
    if not 1 <= int(forecast_year) <= 9998:
        raise ValueError("forecast_year must be between 1 and 9998.")
    age = _age_on(birth_date, as_of_date)
    normalized_name = " ".join(full_birth_name.strip().split())
    name_parts = _name_parts(normalized_name)
    letter_rows: list[dict[str, Any]] = []
    name_letters: list[dict[str, Any]] = []
    frequency = {value: 0 for value in range(1, 10)}
    vowel_sum = 0
    consonant_sum = 0

    for part in name_parts:
        letters = []
        for letter in part.upper():
            value = LETTER_VALUES[letter]
            is_vowel = letter in VOWELS
            frequency[value] += 1
            vowel_sum += value if is_vowel else 0
            consonant_sum += value if not is_vowel else 0
            letters.append({"letter": letter, "value": value, "is_vowel": is_vowel})
            name_letters.append({"letter": letter, "value": value, "is_vowel": is_vowel})
        letter_rows.append({"part": part, "letters": letters, "raw_total": sum(item["value"] for item in letters)})

    name_total = sum(frequency[value] * value for value in frequency)
    expression = reduce_number(name_total)
    soul_urge = reduce_number(vowel_sum)
    personality = reduce_number(consonant_sum)

    month_single = _cycle_number(birth_date.month)
    day_single = _cycle_number(birth_date.day)
    year_raw = sum(int(digit) for digit in f"{birth_date.year:04d}")
    year_single = _cycle_number(year_raw)
    life_path_raw = month_single + day_single + year_single
    life_path = reduce_number(life_path_raw)

    birthday = reduce_number(birth_date.day)
    attitude_raw = month_single + day_single
    attitude = reduce_number(attitude_raw)
    maturity_raw = life_path + expression
    maturity = reduce_number(maturity_raw)
    initials = [part[0].upper() for part in name_parts]
    initials_total = sum(LETTER_VALUES[letter] for letter in initials)
    balance = reduce_number(initials_total)
    first_name_total = letter_rows[0]["raw_total"]
    rational_raw = first_name_total + birth_date.day
    rational_thought = reduce_number(rational_raw)

    highest_frequency = max(frequency.values())
    hidden_passion = [value for value in range(1, 10) if frequency[value] == highest_frequency]
    present_values = [value for value, count in frequency.items() if count]
    karmic_lessons = [value for value, count in frequency.items() if not count]
    first_letter = name_letters[0]
    last_letter = name_letters[-1]
    first_vowel = next((item for item in name_letters if item["is_vowel"]), None)

    core_numbers = {
        "life_path": _number_record("Life Path", life_path, life_path_raw,
                                     f"{month_single}+{day_single}+{year_single} = {life_path_raw} → {number_display(life_path)}"),
        "expression": _number_record("Expression", expression, name_total, "All birth-name letters"),
        "soul_urge": _number_record("Soul Urge", soul_urge, vowel_sum, "Birth-name vowels"),
        "personality": _number_record("Personality", personality, consonant_sum, "Birth-name consonants"),
        "birthday": _number_record("Birthday", birthday, birth_date.day, f"Birth day {birth_date.day}"),
        "attitude": _number_record("Attitude", attitude, attitude_raw,
                                   f"{month_single}+{day_single} = {attitude_raw} → {number_display(attitude)}"),
    }
    if vowel_sum == 0:
        core_numbers["soul_urge"].update({
            "display": "Not available",
            "calculation": "No A/E/I/O/U vowels in the supplied name",
            "available": False,
        })
    if consonant_sum == 0:
        core_numbers["personality"].update({
            "display": "Not available",
            "calculation": "No consonants in the supplied name",
            "available": False,
        })
    extended_numbers = {
        "maturity": _number_record("Maturity", maturity, maturity_raw,
                                   f"{life_path}+{expression} = {maturity_raw} → {number_display(maturity)}"),
        "balance": _number_record("Balance", balance, initials_total,
                                  "+".join(f"{letter}({LETTER_VALUES[letter]})" for letter in initials)
                                  + f" = {initials_total} → {number_display(balance)}"),
        "rational_thought": _number_record("Rational Thought", rational_thought,
                                           rational_raw,
                                           f"First-name total {first_name_total} + birth day {birth_date.day} = {rational_raw} → {number_display(rational_thought)}"),
        "hidden_passion": hidden_passion,
        "subconscious_self": len(present_values),
        "karmic_lessons": karmic_lessons,
        "name_frequency": frequency,
        "present_values": present_values,
        "name_letter_count": len(name_letters),
        "name_total": name_total,
        "vowel_sum": vowel_sum,
        "consonant_sum": consonant_sum,
        "initials": initials,
        "cornerstone": first_letter,
        "capstone": last_letter,
        "first_vowel": first_vowel,
    }

    timing = _pinnacles_and_challenges(birth_date, life_path)
    personal_year = _cycle_number(
        month_single + day_single + _cycle_number(int(forecast_year))
    )
    personal_months = []
    for month in range(1, 13):
        personal_month = _cycle_number(personal_year + month)
        weeks = calendar.Calendar(firstweekday=0).monthdayscalendar(forecast_year, month)
        days = [
            {
                "date": day,
                "personal_day": _cycle_number(personal_month + day),
                "repeats_personal_month": _cycle_number(personal_month + day) == personal_month,
            }
            for week in weeks for day in week if day
        ]
        personal_months.append({
            "month": month,
            "name": calendar.month_name[month],
            "personal_month": personal_month,
            "weeks": weeks,
            "days": days,
        })

    personal_years = [
        {"year": year, "number": _cycle_number(
            month_single + day_single + _cycle_number(year)
        )}
        for year in range(int(forecast_year), int(forecast_year) + 9)
    ]
    previous_personal_years = [
        {
            "year": year,
            "number": _cycle_number(month_single + day_single + _cycle_number(year)),
        }
        for year in range(max(1, int(forecast_year) - 2), int(forecast_year))
    ]
    current_stage = next(
        stage for stage in timing["pinnacles"]
        if age >= stage["start_age"] and (stage["end_age"] is None or age <= stage["end_age"])
    )
    current_period = next(
        period for period in timing["periods"]
        if age >= period["start_age"] and (period["end_age"] is None or age <= period["end_age"])
    )

    return {
        "method": NUMEROLOGY_METHOD_VERSION,
        "birth_date": birth_date.isoformat(),
        "full_birth_name": normalized_name,
        "forecast_year": int(forecast_year),
        "as_of_date": as_of_date.isoformat(),
        "age": age,
        "date_components": {
            "month": {"raw": birth_date.month, "reduced": month_single},
            "day": {"raw": birth_date.day, "reduced": day_single},
            "year": {"raw": year_raw, "reduced": year_single},
            "life_path_raw": life_path_raw,
        },
        "core_numbers": core_numbers,
        "extended_numbers": extended_numbers,
        "name_parts": letter_rows,
        "name_letters": name_letters,
        "timing": timing,
        "current_pinnacle": current_stage,
        "current_period": current_period,
        "personal_year": personal_year,
        "personal_years": personal_years,
        "previous_personal_years": previous_personal_years,
        "personal_months": personal_months,
        "forecast_year_digit_sum": _cycle_number(int(forecast_year)),
    }
