"""Assemble calculated values and editorial copy for the premium report."""

from __future__ import annotations

import calendar
from datetime import date
from typing import Any

from .calculator import (
    KARMIC_DEBT_NUMBERS,
    MASTER_NUMBERS,
    calculate_numerology,
    number_display,
    reduce_number,
)
from .content import (
    LIFE_AREA_ACTIONS,
    MONTH_MICRO_ACTIONS,
    MONTH_HEADLINES,
    NUMBER_PROFILES,
    number_sentence,
    profile_for,
)


NUMEROLOGY_REPORT_VERSION = "numerology-report-36p-v6"


_CORE_DIMENSION_COPY: dict[str, dict[str, str]] = {
    "life_path": {
        "role": "This date-based result is a broad reflection prompt.",
        "theme": (
            "A broad birth-date theme: {theme}; compare it with choices and experiences across "
            "different parts of life"
        ),
        "strength": (
            "If this theme fits your experience, identify one current goal where it could be useful "
            "and turn that into a practical next step."
        ),
        "growth": (
            "A birth-date calculation cannot define a fixed path. If the label does not fit your "
            "experience, let that experience take precedence."
        ),
        "practice": (
            "Write down one current priority, one behavior linked to this theme, and one result "
            "you can review in two weeks."
        ),
        "prompt": "Where does this date-based theme fit your choices, and where does it not?",
    },
    "expression": {
        "role": "This all-letter name calculation is a symbolic lens on expression and developed skills.",
        "theme": (
            "All-letter name theme: {theme}; use it to explore communication and skill development, "
            "not as proof of a natural talent"
        ),
        "strength": (
            "Choose one skill or idea connected to this theme, practice it in a small visible way, "
            "and use specific feedback to improve it."
        ),
        "growth": (
            "A name total cannot establish ability. Let your interests, practice and actual feedback "
            "guide skill choices."
        ),
        "practice": (
            "Pick one skill or message you want to develop, share a small example, and ask what was "
            "clear or useful."
        ),
        "prompt": "Which skill do you actually want to develop, regardless of this number?",
    },
    "soul_urge": {
        "role": "This vowel-based calculation offers a symbolic reflection on personal priorities.",
        "theme": (
            "Vowel-based motivation lens: {theme}; compare it with priorities you would name for "
            "yourself"
        ),
        "strength": (
            "If part of this theme reflects a value you have chosen, make a little room for it in a "
            "specific, sustainable way."
        ),
        "growth": (
            "The calculation cannot reveal hidden motives. Keep your own stated values and choices "
            "ahead of a symbolic label."
        ),
        "practice": (
            "List three priorities in your own words, then choose one small action that supports "
            "the priority you care about most."
        ),
        "prompt": "Which part of this theme matches values you would choose for yourself?",
    },
    "personality": {
        "role": "This consonant-based calculation offers a symbolic lens on outward style.",
        "theme": (
            "Consonant-based outward-style lens: {theme}; compare it with actual feedback and "
            "experience"
        ),
        "strength": (
            "If this theme reflects how you want to show up, choose one observable behavior that "
            "expresses it and check how it works in context."
        ),
        "growth": (
            "A calculation cannot tell you how other people perceive you. Impressions vary by person "
            "and situation; use real feedback rather than assumption."
        ),
        "practice": (
            "Review one piece of feedback you have received, note what it actually says, and decide "
            "whether there is one behavior you want to keep or adjust."
        ),
        "prompt": "What real feedback supports or challenges this outward-style lens?",
    },
}


_LIFE_AREA_FRAMING = {
    "career": (
        "Use this as a prompt to choose a skill or work habit to practice and a result to review; "
        "it does not predict promotion or success."
    ),
    "money": (
        "Use this only as a review prompt. Base financial choices on current figures, budgets, "
        "obligations and risks."
    ),
    "relationships": (
        "Use this to shape a voluntary conversation, not to predict compatibility or another "
        "person's choices."
    ),
    "wellbeing": (
        "Use this to reflect on routines and support, never as a diagnosis, treatment recommendation "
        "or health prediction."
    ),
}


def _date_display(value: date) -> str:
    return f"{value.day} {calendar.month_name[value.month]} {value.year}"


def _prompt_pair(profile: dict[str, Any]) -> list[str]:
    return [
        profile["prompt"],
        "What small, practical action could help you explore this theme?",
    ]


def _core_section(key: str, record: dict[str, Any], numbers: dict[str, Any]) -> dict[str, Any]:
    profile = profile_for(record["value"])
    if not record.get("available", True):
        detail = (
            "No A/E/I/O/U vowels occur in the supplied name under this report's rules"
            if key == "soul_urge" else
            "No consonants occur in the supplied name under this report's rules"
        )
        profile = {
            **profile,
            "keyword": "Unavailable",
            "theme": detail,
            "strength": detail,
            "growth": "Do not read a missing calculation as a personality trait or a zero-valued drive.",
            "practice": "Confirm the recorded full-name spelling and the letters used in this report.",
            "prompt": "Does the supplied spelling contain the letters needed for this calculation?",
        }
    combination = {
        "life_path": f"Birth-date components {record['calculation']}",
        "expression": "All letters in the full birth name",
        "soul_urge": "Vowels in the full birth name",
        "personality": "Consonants in the full birth name",
        "birthday": f"Birth day {numbers['date_components']['day']['raw']}",
        "attitude": f"Reduced birth month + reduced birth day",
    }[key]
    role = {
        "life_path": "This date-based result is a broad reflection prompt.",
        "expression": "This all-letter name calculation is a symbolic lens on expression and developed skills.",
        "soul_urge": "This vowel-based calculation offers a symbolic reflection on personal priorities.",
        "personality": "This consonant-based calculation offers a symbolic lens on outward style.",
        "birthday": "This short birth-date indicator offers a symbolic prompt.",
        "attitude": "This date-based number is a symbolic prompt for first responses to situations.",
    }[key]
    if not record.get("available", True):
        combination = record["calculation"]
        role = "unavailable name-based calculation"
    else:
        dimension_copy = _CORE_DIMENSION_COPY.get(key)
        if dimension_copy:
            profile = {
                **profile,
                "theme": dimension_copy["theme"].format(theme=profile["theme"]),
                "strength": dimension_copy["strength"],
                "growth": dimension_copy["growth"],
                "practice": dimension_copy["practice"],
                "prompt": dimension_copy["prompt"],
            }
            role = dimension_copy["role"]
    life_path_display = numbers["core_numbers"]["life_path"]["display"]
    expression_display = numbers["core_numbers"]["expression"]["display"]
    if key == "life_path":
        integration = (
            f"Compare this date-based theme with {expression_display} Expression, which comes from the recorded name. "
            "They are separate symbolic calculations; practical choices should use your experience, circumstances and evidence."
        )
    elif key == "expression":
        integration = (
            f"Compare this name-based theme with {life_path_display} Life Path, which comes from the birth date. "
            "They are separate symbolic calculations; practical choices should use your experience, circumstances and evidence."
        )
    elif key == "soul_urge":
        integration = (
            "Soul Urge uses the name's vowels, while Expression uses all letters. Treat this as "
            "a question about your priorities, then check it against what you actually value."
        )
    elif key == "personality":
        integration = (
            "Personality uses consonant values as a symbolic outward-style lens. Compare it with "
            "specific feedback; do not assume the number describes other people's view of you."
        )
    else:
        integration = (
            f"Read this alongside {life_path_display} Life Path and {expression_display} Expression. The numbers describe separate "
            "symbolic calculations; practical choices should use your experience, circumstances and evidence."
        )
    if not record.get("available", True):
        integration = (
            "This component has no value under the report's stated letter rules. Confirm the source spelling before comparing it with other numbers."
        )
    return {
        "key": key,
        "label": "Expression / Destiny" if key == "expression" else record["label"],
        "display": record["display"],
        "available": record.get("available", True),
        "raw_value": record["raw_value"],
        "calculation": record["calculation"],
        "calculation_detail": combination,
        "role": role,
        "profile": profile,
        "strength_title": (
            "Calculation availability" if not record.get("available", True)
            else f"Use {profile['keyword'].lower()} constructively"
        ),
        "growth_title": (
            "Confirm the source spelling" if not record.get("available", True)
            else "Keep the theme flexible"
        ),
        "integration_title": (
            "Calculation note" if not record.get("available", True)
            else "Place the number in context"
        ),
        "integration": integration,
        "action": profile["practice"],
        "prompts": (
            [profile["prompt"], "Which exact recorded spelling should this report use?"]
            if not record.get("available", True) else _prompt_pair(profile)
        ),
    }


def _defining_themes(
    core_numbers: dict[str, Any], personal_year: int, forecast_year: int
) -> list[dict[str, str]]:
    records = [record for record in core_numbers.values() if record.get("available", True)]
    counts: dict[int, int] = {}
    for record in records:
        counts[record["value"]] = counts.get(record["value"], 0) + 1
    repeated = [value for value, count in counts.items() if count > 1]
    themes: list[dict[str, str]] = []
    represented: set[int] = set()
    for value in repeated[:2]:
        matches = [record["label"] for record in records if record["value"] == value]
        profile = profile_for(value)
        themes.append({
            "eyebrow": f"REPEATED {profile['keyword'].upper()} THEME",
            "title": f"Use {profile['keyword'].lower()} with intention",
            "body": (
                f"{', '.join(matches)} both resolve to {number_display(value)}. Their repetition offers "
                f"a reflective theme of {profile['theme']}; it is not evidence of a fixed trait or outcome."
            ),
        })
        represented.add(value)
    masters = [
        record for record in records
        if record["value"] in {11, 22, 33} and record["value"] not in represented
    ]
    for record in masters[:1]:
        profile = profile_for(record["value"])
        themes.append({
            "eyebrow": f"MASTER NUMBER {record['value']}",
            "title": "Balance intensity with practical grounding",
            "body": profile["master_context"] or number_sentence(record["value"]),
        })
        represented.add(record["value"])
    if not themes:
        lead = core_numbers["life_path"]["value"]
        profile = profile_for(lead)
        themes.append({
            "eyebrow": "A CENTRAL REFLECTION",
            "title": f"Make room for {profile['keyword'].lower()}",
            "body": number_sentence(lead) + " Use it as a question for reflection, not as a conclusion about who you are.",
        })
        represented.add(lead)
    for record in records:
        if len(themes) >= 3:
            break
        value = record["value"]
        if value in represented:
            continue
        profile = profile_for(record["value"])
        themes.append({
            "eyebrow": f"{record['label'].upper()} {number_display(value)}",
            "title": f"{record['label']}: {profile['keyword']}",
            "body": (
                f"{record['label']} {number_display(value)} adds a distinct symbolic lens on {profile['theme']}. "
                f"{profile['strength']} {profile['growth']}"
            ),
        })
        represented.add(value)
    if len(themes) < 3 and personal_year not in represented:
        profile = profile_for(personal_year)
        themes.append({
            "eyebrow": f"{forecast_year} PERSONAL YEAR {personal_year}",
            "title": f"Bring {profile['keyword'].lower()} into the year",
            "body": (
                f"This calendar-year cycle offers a symbolic prompt around {profile['theme']}. "
                f"{profile['practice']}"
            ),
        })
        represented.add(personal_year)
    while len(themes) < 3:
        value = core_numbers["life_path"]["value"]
        profile = profile_for(value)
        focus = "strength" if len(themes) == 1 else "growth"
        text = profile[focus]
        themes.append({
            "eyebrow": "A PRACTICAL REFLECTION",
            "title": "Use the shared theme with intention" if focus == "strength" else "Keep the theme flexible",
            "body": (
                f"Several indicators share {number_display(value)}. They come from different calculations; "
                f"compare the theme with lived experience. {text}"
            ),
        })
    return themes[:3]


def _extended_number_sections(numbers: dict[str, Any]) -> list[dict[str, Any]]:
    extended = numbers["extended_numbers"]
    context_by_key = {
        "maturity": (
            "Maturity combines the Life Path and Expression calculations, so use it as a broad "
            "reflection on how date- and name-based themes might work together."
        ),
        "balance": (
            "Balance is calculated from the initials. Treat its theme as a question about how you "
            "respond when priorities compete, not as a measured trait."
        ),
        "rational_thought": (
            "Rational Thought combines the first-name total with the raw birth day. It is not a "
            "measure of intelligence or decision-making ability."
        ),
    }
    tailored_copy = {
        "maturity": {
            "strength": "Choose one sustained goal and define a first step that can be reviewed.",
            "growth": "Independent action still benefits from collaboration and feedback.",
        },
        "balance": {
            "strength": "Review one shared responsibility and make the support or boundary explicit.",
            "growth": "This number does not mean you should take on more responsibility for others.",
        },
        "rational_thought": {
            "strength": "Before a decision, list the relevant facts, constraints and open questions.",
            "growth": "Use actual information and sound judgment; do not treat this number as proof of either.",
        },
    }
    sections = []
    for key in ("maturity", "balance", "rational_thought"):
        record = extended[key]
        profile = {
            **profile_for(record["value"]),
            **tailored_copy[key],
        }
        sections.append({
            "label": record["label"],
            "display": (
                f"{record['raw_value']}/{record['value']}"
                if key == "maturity" and record["raw_value"] != record["value"]
                else record["display"]
            ),
            "calculation": record["calculation"],
            "profile": profile,
            "context": context_by_key[key],
        })
    return sections


def _life_area_pages(numbers: dict[str, Any]) -> list[dict[str, Any]]:
    core = numbers["core_numbers"]
    configurations = [
        ("career", "Career & business", ["life_path", "expression", "personality"]),
        ("money", "Money & resources", ["life_path", "soul_urge", "balance"]),
        ("relationships", "Love & relationships", ["expression", "soul_urge", "personality"]),
        ("wellbeing", "Health & well-being", ["balance", "birthday", "personal_year"]),
    ]
    pages = []
    for area, title, source_keys in configurations:
        values = []
        source_values = []
        for key in source_keys:
            available = True
            if key == "personal_year":
                value = numbers["personal_year"]
                label = f"Personal Year {value}"
            elif key == "balance":
                record = numbers["extended_numbers"]["balance"]
                value = record["value"]
                label = f"Balance {record['display']}"
            else:
                record = core[key]
                value = record["value"]
                available = record.get("available", True)
                label = (
                    f"{record['label']} {record['display']}"
                    if available else f"{record['label']} unavailable"
                )
            values.append(label)
            if available:
                source_values.append(value)
        profiles = [profile_for(value) for value in source_values]
        lead = profiles[0]
        supporting_profiles = []
        personal_year_base = profile_for(numbers["personal_year"])["base"]
        seen_bases = {lead["base"], personal_year_base}
        for profile in profiles[1:]:
            if profile["base"] in seen_bases:
                continue
            seen_bases.add(profile["base"])
            supporting_profiles.append(profile)
        lead_action = LIFE_AREA_ACTIONS[area][lead["base"]]
        year_action = LIFE_AREA_ACTIONS[area][profile_for(numbers["personal_year"])["base"]]
        if supporting_profiles:
            supporting_title = "Supporting theme" if len(supporting_profiles) == 1 else "Supporting themes"
            supporting_names = " and ".join(
                profile["keyword"] for profile in supporting_profiles
            )
            supporting_actions = [
                LIFE_AREA_ACTIONS[area][profile["base"]]
                for profile in supporting_profiles
            ]
            supporting_body = " ".join(supporting_actions)
            supporting_prompt = supporting_profiles[0]["prompt"]
        else:
            supporting_title = f"Repeated indicators: {lead['keyword']}"
            supporting_body = (
                f"Several listed calculations share the {lead['keyword'].lower()} theme but use different inputs. "
                "Compare how the theme appears in each context; repetition is not proof of a fixed trait."
            )
            supporting_prompt = (
                f"How does {lead['keyword'].lower()} show up differently across these separate calculations?"
            )
        title_cards = [
            {
                "title": f"{values[0]} / {lead['keyword']} lens in {title.lower()}",
                "body": _LIFE_AREA_FRAMING[area],
            },
            {
                "title": f"{supporting_title}: {supporting_names}" if supporting_profiles else supporting_title,
                "body": supporting_body,
            },
            {
                "title": f"{numbers['forecast_year']} Personal Year {numbers['personal_year']} focus",
                "body": year_action,
            },
        ]
        pages.append({
            "key": area,
            "title": title,
            "numbers_line": " / ".join(values),
            "cards": title_cards,
            "micro_action": lead_action,
            "prompts": [lead["prompt"], supporting_prompt],
            "limitation": (
                "Numerology does not determine outcomes. Use real circumstances, consent and appropriate professional guidance "
                "for consequential decisions."
            ),
        })
    return pages


def _pinnacle_profiles(timing: dict[str, Any]) -> dict[str, Any]:
    stages = []
    for item in timing["pinnacles"]:
        pinnacle_profile = profile_for(item["pinnacle"])
        challenge_profile = profile_for(item["challenge"])
        stages.append({
            **item,
            "pinnacle_profile": pinnacle_profile,
            "challenge_profile": challenge_profile,
            "integration": f"{pinnacle_profile['keyword']} alongside {challenge_profile['keyword'].lower()}",
        })
    return {**timing, "pinnacles": stages}


def _period_profiles(timing: dict[str, Any]) -> list[dict[str, Any]]:
    periods = []
    for item in timing["periods"]:
        periods.append({**item, "profile": profile_for(item["number"])})
    return periods


def _month_pages(numbers: dict[str, Any]) -> list[dict[str, Any]]:
    pages = []
    for item in numbers["personal_months"]:
        number = item["personal_month"]
        profile = profile_for(number)
        days_by_date = {entry["date"]: entry for entry in item["days"]}
        weeks = []
        for week in item["weeks"]:
            cells = []
            for day in week:
                entry = days_by_date.get(day) if day else None
                cells.append({
                    "date": day or None,
                    "personal_day": entry["personal_day"] if entry else None,
                    "repeats_personal_month": entry["repeats_personal_month"] if entry else False,
                })
            weeks.append(cells)
        pages.append({
            **item,
            "headline": MONTH_HEADLINES[number],
            "profile": profile,
            "summary": (
                f"Personal Month {number} brings a symbolic prompt around {profile['theme']}. "
                f"{profile['practice']}"
            ),
            "areas": [
                {"label": label, "text": text}
                for label, text in (
                    ("Career", LIFE_AREA_ACTIONS["career"][number]),
                    ("Money", LIFE_AREA_ACTIONS["money"][number]),
                    ("Relationships", LIFE_AREA_ACTIONS["relationships"][number]),
                    ("Well-being", LIFE_AREA_ACTIONS["wellbeing"][number]),
                )
            ],
            "calendar_weeks": weeks,
            "micro_action": MONTH_MICRO_ACTIONS[number],
        })
    return pages


def _personal_day_examples(numbers: dict[str, Any]) -> list[dict[str, Any]]:
    from .calculator import reduce_number

    examples = []
    for month, day in ((1, 1), (4, 14), (9, 14)):
        pmonth = numbers["personal_months"][month - 1]["personal_month"]
        day_value = reduce_number(pmonth + day, preserve_masters=False)
        example_date = date(numbers["forecast_year"], month, day)
        examples.append({
            "date": f"{example_date.day} {calendar.month_abbr[month]} {example_date.year}",
            "personal_month": pmonth,
            "calculation": f"{pmonth}+{day}={reduce_number(pmonth + day, preserve_masters=False)}",
            "personal_day": day_value,
        })
    return examples


def _action_plan(numbers: dict[str, Any]) -> list[dict[str, Any]]:
    """Bind each weekly number, label and practice to the same symbolic theme."""
    sources = (
        ("Life Path", numbers["core_numbers"]["life_path"]["value"]),
        ("Expression", numbers["core_numbers"]["expression"]["value"]),
        ("Birthday", numbers["core_numbers"]["birthday"]["value"]),
        ("Personal Year", numbers["personal_year"]),
    )
    plan = []
    for week, (source, value) in enumerate(sources, start=1):
        profile = profile_for(value)
        plan.append({
            "week": week,
            "source": source,
            "number": value,
            "display": number_display(value),
            "keyword": profile["keyword"],
            "theme": profile["theme"],
            "action": profile["practice"],
        })
    return plan


def _methodology(numbers: dict[str, Any]) -> dict[str, Any]:
    return {
        "core_and_name": (
            "Use the recorded full birth name in Latin A-Z letters, case-insensitive. Spaces and punctuation are ignored; "
            "A, E, I, O and U are vowels, and Y is a consonant. Letter values repeat from 1 to 9. Preserve 11, 22 and 33 "
            "in final core-number reductions. Transliteration or alternate spellings require confirmation. "
            "Life Path adds the single-digit month, day and birth-year components, then reduces the sum. Expression, also "
            "called Destiny in some numerology schools, is the "
            "full-name total; Soul Urge is the vowel total and is unavailable when no A/E/I/O/U vowels are present; Personality is the consonant total and is unavailable when no consonants are present. Birthday reduces the raw day. "
            "Attitude adds reduced month and day. Maturity adds Life Path and retained Expression. Balance adds initials. "
            "Rational Thought adds the first-name raw total and raw birth day. Hidden Passion is the most frequent letter value, "
            "including ties; Karmic Lessons are absent values from 1-9; Subconscious Self counts distinct present values. "
            "Cornerstone, Capstone and First Vowel use the first letter, last letter and first A/E/I/O/U vowel respectively; if the name has no A/E/I/O/U vowel, the report says none is present. "
            "Age is completed birthday age; a February 29 birthday advances on March 1 in non-leap years."
        ),
        "cycles": (
            "M, D and Y below are the single-digit birth month, day and year. Pinnacles use M+D, D+Y, first+second and M+Y; "
            "the first three may retain master values. Challenges use "
            "|M-D|, |D-Y|, the difference between the first two challenges, and |M-Y|. The first Pinnacle ends at age "
            "36 minus the single-digit Life Path; the next two last nine years each, and the fourth continues thereafter. "
            "Period cycles use reduced M, D and Y across the first Pinnacle span, the following 27 years, and the remaining "
            "life. Personal Year uses reduced month + reduced day + reduced calendar year. Personal Month adds the calendar "
            "month; Personal Day adds the calendar day. Personal cycles reduce to 1-9 and follow the Gregorian calendar "
            "from January 1."
        ),
        "special_numbers": (
            "Karmic-debt compounds 13, 14, 16 and 19 are reported when a reduction path reaches one of those exact values "
            "in Life Path, Expression/Destiny, Soul Urge, Personality, Birthday, Maturity or a Pinnacle. Master numbers "
            "11, 22 and 33 are listed when retained as a result in a core number, extended number or Pinnacle. Numerology "
            "schools differ; these are descriptive conventions, not evidence of debt, rank or a predicted outcome."
        ),
        "interpretation": (
            "Arithmetic is reproducible under this product convention. Interpretations are symbolic editorial prompts, not "
            "scientific personality assessments or guarantees. Do not use numerology to determine medical care, financial "
            "decisions, relationship outcomes or safety."
        ),
        "name_letters": numbers["extended_numbers"]["name_letter_count"],
    }


def build_numerology_report(
    *,
    birth_date: date,
    full_birth_name: str,
    forecast_year: int,
    as_of_date: date,
) -> dict[str, Any]:
    """Build all structured report material from the deterministic calculator."""
    numbers = calculate_numerology(
        birth_date,
        full_birth_name,
        forecast_year=forecast_year,
        as_of_date=as_of_date,
    )
    core_numbers = numbers["core_numbers"]
    core_sections = [
        _core_section(key, core_numbers[key], numbers)
        for key in ("life_path", "expression", "soul_urge", "personality", "birthday", "attitude")
    ]
    primary_name = numbers["full_birth_name"]
    letter_parts = []
    for part in numbers["name_parts"]:
        letter_parts.append({
            **part,
            "letters_text": "  ".join(f"{item['letter']} ({item['value']})" for item in part["letters"]),
        })
    ext = numbers["extended_numbers"]
    cornerstone = ext["cornerstone"]
    capstone = ext["capstone"]
    first_vowel = ext["first_vowel"]
    frequency_rows = [
        {"value": value, "count": count, "profile": profile_for(value)}
        for value, count in ext["name_frequency"].items()
    ]
    maximum_frequency = max(ext["name_frequency"].values())
    lower_frequencies = [
        count for count in ext["name_frequency"].values()
        if 0 < count < maximum_frequency
    ]
    second_frequency = max(lower_frequencies) if lower_frequencies else 0
    secondary_frequency = [
        value for value, count in ext["name_frequency"].items()
        if second_frequency and count == second_frequency
    ]
    theme = profile_for(core_numbers["life_path"]["value"])
    annual = profile_for(numbers["personal_year"])
    personal_years = [
        {**item, "profile": profile_for(item["number"])}
        for item in numbers["personal_years"]
    ]
    previous_personal_years = [
        {**item, "profile": profile_for(item["number"])}
        for item in numbers["previous_personal_years"]
    ]
    birth_day = birth_date.day
    birthday_value = core_numbers["birthday"]["value"]
    birthday_display = (
        number_display(birthday_value)
        if birth_day in MASTER_NUMBERS or birth_day == birthday_value
        else f"{birth_day}/{number_display(birthday_value)}"
    )
    debt_sources = [
        ("Life Path", core_numbers["life_path"]),
        ("Expression / Destiny", core_numbers["expression"]),
        ("Soul Urge", core_numbers["soul_urge"]),
        ("Personality", core_numbers["personality"]),
        ("Birthday", core_numbers["birthday"]),
        ("Maturity", ext["maturity"]),
        *(
            (
                f"Pinnacle {stage['stage']}",
                {
                    "value": stage["pinnacle"],
                    "raw_value": stage["pinnacle_raw_value"],
                    "reduction_path": stage["pinnacle_reduction_path"],
                },
            )
            for stage in numbers["timing"]["pinnacles"]
        ),
    ]
    karmic_debts = []
    for position, record in debt_sources:
        if not record.get("available", True):
            continue
        path = record.get("reduction_path", [record["raw_value"], record["value"]])
        for compound in path:
            if compound in KARMIC_DEBT_NUMBERS:
                karmic_debts.append({
                    "position": position,
                    "compound": compound,
                    "result": record["value"],
                    "display": f"{compound}/{number_display(record['value'])}",
                    "reduction_path": path,
                })
    master_sources = [
        (
            "Expression / Destiny" if key == "expression" else record["label"],
            record["value"],
        )
        for key, record in core_numbers.items()
    ] + [
        (record["label"], record["value"])
        for record in (ext["maturity"], ext["balance"], ext["rational_thought"])
    ] + [
        (f"Pinnacle {stage['stage']}", stage["pinnacle"])
        for stage in numbers["timing"]["pinnacles"]
    ]
    master_numbers = [
        {"position": position, "number": value, "display": number_display(value)}
        for position, value in master_sources
        if value in MASTER_NUMBERS
    ]
    special_numbers = {
        "karmic_debt": karmic_debts,
        "master_numbers": master_numbers,
        "karmic_debt_rule": _methodology(numbers)["special_numbers"],
    }
    compound_notes = [
        f"{item['position']} {item['display']}"
        for item in karmic_debts
    ]
    name_vibration = {
        "label": "Expression / Destiny",
        "display": core_numbers["expression"]["display"],
        "raw_total": ext["name_total"],
        "calculation": core_numbers["expression"]["calculation"],
    }
    name_optimization_tips = [
        "Confirm that the exact recorded full birth name, including every given and family name, is spelled as intended.",
        "Use one confirmed Latin transliteration consistently; alternate spellings produce separate arithmetic results.",
        "Treat a name change as a new symbolic calculation, not an evidence-based way to improve outcomes. Do not alter legal records or pay for remedies based only on a numerology claim.",
    ]

    return {
        "report_version": NUMEROLOGY_REPORT_VERSION,
        "method": numbers["method"],
        "profile": {
            "name": primary_name,
            "birth_date": numbers["birth_date"],
            "birth_date_display": _date_display(birth_date),
            "full_birth_name": primary_name,
            "forecast_year": forecast_year,
            "prepared_date": numbers["as_of_date"],
            "prepared_date_display": _date_display(as_of_date),
            "age": numbers["age"],
            "fictional_sample": False,
        },
        "calculations": numbers,
        "core_numbers": core_numbers,
        "core_sections": core_sections,
        "defining_themes": _defining_themes(
            core_numbers, numbers["personal_year"], forecast_year
        ),
        "date_components": numbers["date_components"],
        "letter_parts": letter_parts,
        "extended_numbers": ext,
        "extended_sections": _extended_number_sections(numbers),
        "frequency_rows": frequency_rows,
        "secondary_frequency": {
            "count": second_frequency,
            "values": secondary_frequency,
        },
        "name_audit": {
            "total": ext["name_total"],
            "vowel_sum": ext["vowel_sum"],
            "consonant_sum": ext["consonant_sum"],
            "letter_count": ext["name_letter_count"],
            "initials": ext["initials"],
            "cornerstone": cornerstone,
            "capstone": capstone,
            "first_vowel": first_vowel,
        },
        "life_area_pages": _life_area_pages(numbers),
        "timing": _pinnacle_profiles(numbers["timing"]),
        "periods": _period_profiles(numbers["timing"]),
        "current_pinnacle": numbers["current_pinnacle"],
        "current_period": numbers["current_period"],
        "personal_year": numbers["personal_year"],
        "personal_year_profile": annual,
        "personal_years": personal_years,
        "previous_personal_years": previous_personal_years,
        "monthly_pages": _month_pages(numbers),
        "personal_day_examples": _personal_day_examples(numbers),
        "action_plan": _action_plan(numbers),
        "birthday_display": birthday_value,
        "birthday_display_text": birthday_display,
        "compound_notes": compound_notes,
        "special_numbers": special_numbers,
        "name_vibration": name_vibration,
        "name_optimization_tips": name_optimization_tips,
        "lucky_associations": {
            "dates": "Not assigned by this report's Pythagorean method; Personal Days are reflective prompts, not lucky dates.",
            "colors": "Not calculated by this report's Pythagorean method.",
            "directions": "Not calculated by this report's Pythagorean method.",
        },
        "life_path_profile": theme,
        "methodology": _methodology(numbers),
        "cycle_labels": {value: profile_for(value)["keyword"] for value in range(1, 10)},
        "year_transition": {
            "previous": personal_years[0]["year"] - 1 if personal_years[0]["year"] > 1 else None,
            "previous_number": reduce_number(
                numbers["date_components"]["month"]["reduced"]
                + numbers["date_components"]["day"]["reduced"]
                + reduce_number(max(0, personal_years[0]["year"] - 1), preserve_masters=False),
                preserve_masters=False,
            ) if personal_years[0]["year"] > 1 else None,
            "next": personal_years[0]["year"] + 1,
            "next_number": reduce_number(
                numbers["date_components"]["month"]["reduced"]
                + numbers["date_components"]["day"]["reduced"]
                + reduce_number(personal_years[0]["year"] + 1, preserve_masters=False),
                preserve_masters=False,
            ),
        },
    }
