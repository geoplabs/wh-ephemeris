"""QA Editor for Yearly Forecast Narratives.

This module applies quality assurance checks and polishing to LLM-generated
yearly forecast content before it's rendered into PDF.
"""
from __future__ import annotations

import logging
import re
from datetime import date as calendar_date
from typing import Dict, Any, List

from .report_editorial_quality import sentence_quality_issues
from .yearly_interpretation_layer import strip_internal_ids_recursive

logger = logging.getLogger(__name__)

# Import QA polish functions from daily forecast system
try:
    from .option_b_cleaner.phrasebank_integration import (
        apply_qa_polish,
        get_qa_metrics,
    )
    QA_AVAILABLE = True
except ImportError:
    QA_AVAILABLE = False
    logger.warning("Phrasebank QA system not available for yearly forecast QA")


def polish_narrative_text(
    text: str,
    area: str = "general",
    *,
    check_cliches: bool = True,
    check_length: bool = True,
    ensure_readable: bool = True,
) -> str:
    """Apply QA polish to narrative text.
    
    Args:
        text: Raw narrative text from LLM
        area: Content area (career, love, health, general)
        check_cliches: Remove clichés
        check_length: Check sentence length
        ensure_readable: Ensure readability (break long sentences)
        
    Returns:
        Polished, publication-ready text
    """
    if not text or not text.strip():
        return text
    original_text = str(text)
    
    # Apply phrasebank QA if available
    if QA_AVAILABLE:
        try:
            text = apply_qa_polish(
                text,
                area=area,
                check_cliches=check_cliches,
                check_length=check_length,
            )
        except Exception as e:
            logger.warning(f"QA polish failed: {e}")
    
    # Additional readability improvements
    if ensure_readable:
        text = _improve_readability(text)
    
    # Remove any remaining artifacts
    text = _remove_artifacts(text)
    
    polished = text.strip()

    # The phrasebank editor is a final style pass, not an interpretation
    # engine. Keep it from damaging accepted prose or removing evidence that
    # was already validated upstream.
    evidence_pattern = re.compile(
        r"\b(?:Sun|Moon|Mercury|Venus|Mars|Jupiter|Saturn|Uranus|Neptune|Pluto|"
        r"Chiron|TrueNode|North Node|South Node|Midheaven|Ascendant|MC|ASC|IC|DSC|"
        r"Aries|Taurus|Gemini|Cancer|Leo|Virgo|Libra|Scorpio|Sagittarius|Capricorn|"
        r"Aquarius|Pisces|conjunction|opposition|square|trine|sextile|quincunx|"
        r"retrograde|direct|applying|separating)\b|"
        r"\bhouse\s+\d{1,2}\b|\b\d{1,2}(?:st|nd|rd|th)\s+house\b|"
        r"\b\d{1,2}(?:\s+[A-Za-z]{3,9})?(?:\s+\d{4})?\b|"
        r"\b\d+(?:\.\d+)?\s*(?:degrees?|°)\b",
        re.IGNORECASE,
    )
    original_evidence = [item.casefold() for item in evidence_pattern.findall(original_text)]
    polished_evidence = [item.casefold() for item in evidence_pattern.findall(polished)]
    evidence_preserved = all(
        polished_evidence.count(item) >= original_evidence.count(item)
        for item in set(original_evidence)
    )
    original_issues = sentence_quality_issues(original_text)
    polished_issues = sentence_quality_issues(polished)
    if not evidence_preserved or len(polished_issues) > len(original_issues):
        logger.info("yearly_qa_polish_kept_source reason=evidence_or_quality_regression")
        return original_text.strip()
    if original_issues:
        logger.warning("yearly_copy_editorial_findings issues=%s", ",".join(original_issues))
    return polished


def _improve_readability(text: str) -> str:
    """Improve text readability.
    
    - Break up run-on sentences
    - Fix awkward phrasing
    - Ensure proper punctuation
    """
    # Fix common LLM artifacts
    text = re.sub(r'\s+', ' ', text)  # Normalize whitespace
    text = re.sub(r'\.\.+', '.', text)  # Fix multiple periods
    text = re.sub(r',\s*,', ',', text)  # Fix doubled commas
    text = re.sub(r'\s+([.,!?;:])', r'\1', text)  # Fix spacing before punctuation
    
    # Ensure sentences end with punctuation
    sentences = text.split('. ')
    fixed_sentences = []
    for sentence in sentences:
        sentence = sentence.strip()
        if sentence and not sentence[-1] in '.!?':
            sentence += '.'
        if sentence:
            fixed_sentences.append(sentence)
    
    text = ' '.join(fixed_sentences)
    
    # Capitalize first letter
    if text and text[0].islower():
        text = text[0].upper() + text[1:]
    
    return text


def _repair_monthly_overview_join_artifacts(text: str) -> str:
    """Repair two visible sentence-join errors without changing evidence.

    Monthly LLM prose can concatenate an area label with an aspect sentence,
    producing forms such as "For career, The square ..." or "A separate For
    learning, The trine ...". This final customer-copy pass only repairs that
    grammar; dates, contacts, and chart claims are retained verbatim.
    """
    value = str(text or "")
    aspects = r"conjunction|opposition|square|trine|sextile|quincunx"
    value = re.sub(
        rf"\bA\s+separate\s+For\s+([^,]{{2,70}}),\s*The\s+({aspects})\b",
        lambda match: (
            f"A separate link concerns {match.group(1).strip().casefold()}: "
            f"the {match.group(2).casefold()}"
        ),
        value,
        flags=re.IGNORECASE,
    )
    value = re.sub(
        rf"\bFor\s+([^,]{{2,70}}),\s*The\s+({aspects})\b",
        lambda match: (
            f"For {match.group(1).strip().casefold()}, "
            f"the {match.group(2).casefold()}"
        ),
        value,
        flags=re.IGNORECASE,
    )
    return value


def _repair_monthly_join_artifacts_recursive(value: Any) -> Any:
    """Repair the known monthly sentence-join artifact in nested report copy.

    The same generated sentence can appear in overview, activation cards, or
    life-area readings. Restricting the repair to ``overview`` leaves the
    identical grammar defect visible in the other customer-facing fields.
    This walk changes only matching prose strings; evidence identifiers,
    dates, and structured calculation values are preserved.
    """
    if isinstance(value, dict):
        return {
            key: _repair_monthly_join_artifacts_recursive(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_repair_monthly_join_artifacts_recursive(item) for item in value]
    if isinstance(value, tuple):
        return tuple(_repair_monthly_join_artifacts_recursive(item) for item in value)
    if isinstance(value, str):
        return _repair_monthly_overview_join_artifacts(value)
    return value


def _remove_artifacts(text: str) -> str:
    """Remove LLM artifacts and unwanted patterns."""
    # Remove meta-commentary
    patterns_to_remove = [
        r'\[.*?\]',  # [Note: ...]
        r'\(AI generated\)',
        r'As an AI.*?[.!?]',
        r'Please note.*?[.!?]',
    ]
    
    for pattern in patterns_to_remove:
        text = re.sub(pattern, '', text, flags=re.IGNORECASE)
    
    # Remove excessive enthusiasm (multiple exclamation marks)
    text = re.sub(r'!{2,}', '!', text)

    # Planet names do not take an article in these chart-reading sentences
    # (for example, "The Venus also rules..."). Preserve capitalization so a
    # repaired sentence still starts correctly.
    text = re.sub(
        r"\bthe\s+(Mercury|Venus|Mars|Jupiter|Saturn|Uranus|Neptune|Pluto|Chiron)\b",
        lambda match: match.group(1),
        text,
        flags=re.IGNORECASE,
    )
    
    return text.strip()


def qa_edit_monthly_section(
    section: Dict[str, Any], *, preserve_action_text: bool = False,
) -> Dict[str, Any]:
    """Apply QA editing to a monthly section.
    
    Args:
        section: MonthlySection dict with narrative content
        
    Returns:
        Edited section with polished narratives
    """
    edited = section.copy()
    
    # Polish main narrative sections
    if 'overview' in edited:
        edited['overview'] = polish_narrative_text(edited['overview'], area='general')
        edited['overview'] = _repair_monthly_overview_join_artifacts(edited['overview'])

    if 'key_insight' in edited and edited['key_insight']:
        edited['key_insight'] = polish_narrative_text(edited['key_insight'], area='general')
    
    # Core life areas
    if 'career_and_finance' in edited:
        edited['career_and_finance'] = polish_narrative_text(edited['career_and_finance'], area='career')
    
    if 'love_and_romance' in edited:
        edited['love_and_romance'] = polish_narrative_text(edited['love_and_romance'], area='love')
    
    if 'home_and_family' in edited:
        edited['home_and_family'] = polish_narrative_text(edited['home_and_family'], area='family')
    
    if 'health_and_routines' in edited:
        edited['health_and_routines'] = polish_narrative_text(edited['health_and_routines'], area='health')
    
    # Growth areas
    if 'growth_and_learning' in edited:
        edited['growth_and_learning'] = polish_narrative_text(edited['growth_and_learning'], area='education')
    
    if 'inner_work' in edited:
        edited['inner_work'] = polish_narrative_text(edited['inner_work'], area='spiritual')
    
    if 'rituals_and_journal' in edited:
        edited['rituals_and_journal'] = polish_narrative_text(edited['rituals_and_journal'], area='general')

    if 'reflection_prompt' in edited and edited['reflection_prompt']:
        edited['reflection_prompt'] = polish_narrative_text(edited['reflection_prompt'], area='general')

    # Western Section 05 uses structured evidence-linked story blocks. Polish
    # only the prose fields; retain the calculated evidence references as-is.
    story = edited.get('reader_story')
    if isinstance(story, dict):
        for key in ('opportunity', 'area_for_care'):
            if story.get(key):
                story[key] = polish_narrative_text(story[key], area='general')
        for collection in ('primary_activations', 'secondary_dates'):
            for activation in story.get(collection) or []:
                if not isinstance(activation, dict):
                    continue
                if activation.get('interpretation'):
                    activation['interpretation'] = polish_narrative_text(
                        activation['interpretation'], area='general'
                    )
                evidence = activation.get('evidence')
                if isinstance(evidence, dict) and evidence.get('interpretation'):
                    evidence['interpretation'] = activation.get('interpretation', evidence['interpretation'])
        for area_reading in story.get('life_areas') or []:
            if not isinstance(area_reading, dict):
                continue
            if area_reading.get('interpretation'):
                area_reading['interpretation'] = polish_narrative_text(
                    area_reading['interpretation'], area='general'
                )
            if area_reading.get('practical_action'):
                area_reading['practical_action'] = polish_narrative_text(
                    area_reading['practical_action'], area='general'
                )
        if story.get('practical_actions'):
            for action in story['practical_actions']:
                if isinstance(action, dict) and action.get('text'):
                    action['text'] = polish_narrative_text(action['text'], area='general')

        # Prevent the same complete sentence from appearing in both the
        # monthly overview and a contact/life-area card. Keep the first copy,
        # which is normally the high-level synthesis, and remove only exact
        # sentence repeats. Calculated evidence objects and event references
        # are never changed.
        _deduplicate_monthly_story_sentences(edited, story)
    
    # Polish planner actions (bullet points)
    if 'planner_actions' in edited and edited['planner_actions']:
        edited['planner_actions'] = [
            _polish_bullet_point(action, max_chars=None if preserve_action_text else 100)
            for action in edited['planner_actions']
        ]
    
    return _repair_monthly_join_artifacts_recursive(edited)


def _deduplicate_monthly_story_sentences(
    month: Dict[str, Any], story: Dict[str, Any],
) -> None:
    seen: set[str] = set()

    def sentence_key(sentence: str) -> str:
        return re.sub(r"[^a-z0-9]+", " ", sentence.casefold()).strip()

    def evidence_rewrite(references: Any, *, area: str = "", role: str = "reading") -> str:
        rows = references if isinstance(references, list) else [references]
        reference = next((row for row in rows if isinstance(row, dict) and row.get("transit_body")), None)
        if not reference:
            return ""
        body = _reader_point_name(reference.get("transit_body"))
        aspect = str(reference.get("aspect") or "").casefold().strip()
        target = _reader_point_name(reference.get("natal_body"))
        midpoint = str(reference.get("midpoint_of") or "").strip()
        if midpoint:
            target_phrase = f"the {_reader_point_name(midpoint.split('/')[0])}/{_reader_point_name(midpoint.split('/')[-1])} midpoint"
        elif target:
            target_phrase = f"your natal {target}"
        else:
            return ""
        verbs = {
            "conjunction": "conjoins", "opposition": "opposes", "square": "squares",
            "trine": "trines", "sextile": "forms a sextile to",
            "quincunx": "forms a quincunx to", "inconjunct": "forms an inconjunct to",
        }
        verb = verbs.get(aspect)
        if not verb:
            return ""
        context = re.sub(
            rf"^\s*(?:Natal\s+)?{re.escape(str(reference.get('natal_body') or ''))}\s*",
            "", str(reference.get("natal_context") or ""), flags=re.IGNORECASE,
        ).strip(" ,")
        placement = f" {context}" if context and not midpoint else ""
        quality = str(reference.get("timing_quality") or "").casefold()
        raw_date = str(reference.get("date") or reference.get("window_start_date") or "").strip()[:10]
        date_text = raw_date
        try:
            date_text = calendar_date.fromisoformat(raw_date).strftime("%d %b %Y").lstrip("0")
        except (TypeError, ValueError):
            pass
        # Use the calculated contact identity to vary deterministic repair
        # prose. This keeps repeated monthly copy chart-grounded while avoiding
        # the same house sentence and action after every similar contact.
        variation_key = "|".join((
            raw_date, body.casefold(), aspect, target.casefold(),
            str(reference.get("stream") or "transit").casefold(),
            str(reference.get("method_label") or "").casefold(),
        ))
        variation_seed = sum((index + 1) * ord(character) for index, character in enumerate(variation_key))

        def choose_variant(options: Any) -> str:
            values = tuple(options) if isinstance(options, (list, tuple)) else (str(options),)
            return values[variation_seed % len(values)] if values else ""

        if date_text:
            if quality == "verified_exact" or bool(reference.get("exact_contact_verified")):
                timing = f"At the verified contact on {date_text}, "
            elif quality == "chart_snapshot":
                timing = f"In the chart dated {date_text}, "
            else:
                timing = f"Sampled on {date_text} (exact contact unverified), "
        else:
            timing = "In this selected contact, "
        method = re.sub(r"\s+", " ", str(reference.get("method_label") or "")).strip().casefold()
        method_phrase = {
            "secondary progressed": "in secondary progression",
            "secondary progression": "in secondary progression",
            "solar-arc directed": "by solar-arc direction",
            "solar arc directed": "by solar-arc direction",
            "solar-return chart": "in the solar-return chart",
        }.get(method, "")
        if method_phrase:
            timing = f"{timing.rstrip(', ')} {method_phrase}, "
        clean_area = re.sub(r"[_-]+", " ", str(area or "").strip()).casefold().replace("&", "and")
        house_match = re.search(r"\bhouse\s+(\d{1,2})\b", str(reference.get("natal_context") or ""), re.IGNORECASE)
        house_themes = {
            1: "self-direction", 2: "personal resources", 3: "communication and everyday learning",
            4: "home and foundations", 5: "creative expression", 6: "daily work and routines",
            7: "partnerships and agreements", 8: "shared resources and obligations",
            9: "learning and wider perspectives", 10: "career and public responsibilities",
            11: "networks and shared goals", 12: "private priorities and work behind the scenes",
        }
        house_theme = house_themes.get(int(house_match.group(1))) if house_match else ""
        if clean_area.startswith("natal ") or " house " in clean_area or " in " in clean_area:
            clean_area = ""
        area_aliases = {
            "career and finance": "career", "career_and_finance": "career",
            "growth and learning": "learning", "growth_and_learning": "learning",
            "learning and communication": "learning", "learning and wider plans": "learning",
            "health and routines": "routines", "health_and_routines": "routines",
            "home and family": "home", "home_and_family": "home",
            "love and relationships": "relationships", "love and romance": "relationships",
            "love_and_romance": "relationships", "inner work and innovation": "reflection",
            "inner_work_and_innovation": "reflection",
        }
        clean_area = area_aliases.get(clean_area, clean_area)
        area_actions = {
            "career": (
                "name the responsibility that needs agreement and the support required to carry it out",
                "compare the proposed scope with your time, authority, and available support",
                "write down the decision owner and the next review date",
                "identify which current duty would need to shift before adding another",
            ),
            "finance": (
                "check the figures, dates, and responsibilities before changing a shared arrangement",
                "separate recurring costs from one-time expenses before agreeing to a change",
                "confirm who contributes what and when the arrangement will be reviewed",
                "compare the proposed commitment with your current budget and priorities",
            ),
            "money": (
                "check the figures, dates, and responsibilities before changing a shared arrangement",
                "separate recurring costs from one-time expenses before agreeing to a change",
                "confirm who contributes what and when the arrangement will be reviewed",
                "compare the proposed commitment with your current budget and priorities",
            ),
            "relationships": (
                "state what you can offer and ask what the other person expects",
                "confirm whether the plan leaves room for both people's priorities",
                "name one point that needs agreement before either person commits",
                "ask a direct question about timing or responsibility before deciding",
            ),
            "home": (
                "agree who will handle one practical household change and when to review it",
                "check the timing and cost of a home task before confirming the plan",
                "identify which household responsibility needs an owner or additional support",
                "discuss one practical home need before it becomes time-sensitive",
            ),
            "routines": (
                "test one small routine adjustment against your actual time and energy",
                "choose one repeated task to simplify so the schedule remains workable",
                "protect a realistic recovery break between demanding commitments",
                "check which routine can be maintained consistently this month",
            ),
            "health": (
                "test one small routine adjustment against your actual time and energy",
                "choose one repeated task to simplify so the schedule remains workable",
                "protect a realistic recovery break between demanding commitments",
                "check which routine can be maintained consistently this month",
            ),
            "learning": (
                "choose one question to resolve and schedule a short time to practise",
                "check the course requirements and time commitment before enrolling",
                "share one piece of work and ask for feedback on a specific skill",
                "set a date to test whether the learning goal is useful in practice",
            ),
            "personal growth": (
                "choose one development goal and define its first observable step",
                "identify one skill to practise regularly and decide how to track progress",
                "set a modest milestone that can be reviewed before expanding the goal",
                "turn one useful insight into an action you can revisit next month",
            ),
            "identity": (
                "name the priority that matters most before taking on another commitment",
                "decide which personal preference needs to be represented in the plan",
                "set one boundary around a responsibility that no longer fits your priorities",
                "write down the choice you want to make before seeking others' input",
            ),
            "community": (
                "clarify who owns the next step and agree when to check progress",
                "follow up with one useful contact and state what support would help",
                "confirm the shared goal before taking on additional group work",
                "choose one contribution you can sustain alongside existing commitments",
            ),
            "reflection": (
                "write down what is known and identify the assumption that still needs checking",
                "set aside quiet time to review the decision before acting",
                "identify one missing piece of information that would make the choice clearer",
                "test one small change while keeping the support that already works",
            ),
        }
        house_actions = {
            1: ("name the priority that needs your attention first", "decide which preference should guide the next step", "set one boundary around competing demands"),
            2: ("check available resources before making a new commitment", "compare the cost with your current needs and reserves", "confirm which expense is yours and which is shared"),
            3: ("write down the key question and confirm what needs to be communicated", "prepare the main points before replying or making a plan", "verify one detail before sharing information with others"),
            4: ("agree who will handle one practical home responsibility", "check timing and cost before confirming a household change", "ask what support would make a family task manageable"),
            5: ("make room for a creative or enjoyable activity without overcommitting", "choose one low-pressure activity that fits your available time", "give a creative idea a small trial before making a larger commitment"),
            6: ("choose a routine adjustment that fits your actual schedule", "simplify one repeated task so the routine is easier to maintain", "protect time for recovery between regular duties"),
            7: ("state expectations and confirm what each person can commit to", "ask a direct question about timing or responsibility", "agree one shared next step and when to revisit it"),
            8: ("clarify shared costs, responsibilities, or terms before proceeding", "write down who is responsible for each recurring obligation", "confirm the timing and conditions attached to a shared commitment"),
            9: ("choose one wider learning goal and schedule a realistic first step", "check travel or course requirements before fixing a date", "ask what evidence would show that the study plan is useful"),
            10: ("clarify one public responsibility and the support needed to carry it out", "compare the role's demands with your time and authority", "define one deliverable and the resources needed to complete it"),
            11: ("clarify who owns the next step in a shared goal and when to review it", "follow up with one contact who can help move the goal forward", "choose a contribution you can sustain within the group"),
            12: ("set aside private preparation time and separate known facts from assumptions", "identify what still needs verification before making a private decision", "protect a quiet interval to consider the next step without adding obligations"),
        }
        target_key = re.sub(r"[^a-z0-9]+", "", target.casefold())
        angle_actions = {
            "asc": ("name the personal priority that needs your attention first", "decide which personal preference should guide the next step"),
            "ascendant": ("name the personal priority that needs your attention first", "decide which personal preference should guide the next step"),
            "dsc": ("ask what each person expects and confirm what each can commit to", "agree one shared next step and when to revisit it"),
            "descendant": ("ask what each person expects and confirm what each can commit to", "agree one shared next step and when to revisit it"),
            "mc": ("clarify role scope, decision authority, and available support", "define one deliverable and the resources needed to complete it"),
            "midheaven": ("clarify role scope, decision authority, and available support", "define one deliverable and the resources needed to complete it"),
            "ic": ("agree who will handle one practical home responsibility and when to review it", "check timing and cost before confirming a household change"),
            "imumcoeli": ("agree who will handle one practical home responsibility and when to review it", "check timing and cost before confirming a household change"),
        }
        action_options = area_actions.get(clean_area)
        if action_options is None:
            action_options = house_actions.get(int(house_match.group(1)) if house_match else 0)
        if action_options is None:
            action_options = angle_actions.get(
                target_key,
                ("identify the decision this contact brings into focus and choose one manageable next step",),
            )
        action = choose_variant(action_options)

        transit_themes = {
            "sun": "purpose and self-direction", "moon": "emotional needs and responses",
            "mercury": "thinking and communication", "venus": "values and cooperation",
            "mars": "initiative and effort", "jupiter": "growth and wider aims",
            "saturn": "responsibility and limits", "uranus": "independence and change",
            "neptune": "ideals and imagination", "pluto": "power and deep change",
            "chiron": "sensitive priorities", "north node": "developmental direction",
            "true node": "developmental direction", "mean node": "developmental direction",
            "south node": "familiar patterns", "asc": "self-presentation and initiative",
            "ascendant": "self-presentation and initiative",
            "dsc": "agreements and reciprocity", "descendant": "agreements and reciprocity",
            "mc": "public direction and responsibility",
            "midheaven": "public direction and responsibility",
            "ic": "home and personal foundations", "imum coeli": "home and personal foundations",
        }
        transit_key = re.sub(r"[^a-z ]+", "", body.casefold()).strip()
        target_key = re.sub(r"[^a-z ]+", "", target.casefold()).strip()
        transit_theme = transit_themes.get(transit_key, "a changing emphasis")
        target_theme = transit_themes.get(target_key, "a personal priority")
        aspect_sentences = {
            "square": (
                f"{body} emphasizes {transit_theme}, while {target} emphasizes {target_theme}. The square can make their competing demands clearer.",
                f"The square highlights a conflict in focus: {body} emphasizes {transit_theme}; {target} emphasizes {target_theme}.",
                f"Compare {body}'s focus on {transit_theme} with {target}'s focus on {target_theme}; this square may show where a plan needs adjustment.",
            ),
            "opposition": (
                f"The opposition places {body}'s {transit_theme} across from {target}'s {target_theme}; look for a workable balance.",
                f"This opposition brings {transit_theme} and {target_theme} into contrast, making competing needs easier to notice.",
                f"The contact asks you to make room for both {transit_theme} and {target_theme} before choosing a response.",
            ),
            "trine": (
                f"The trine can help {body}'s {transit_theme} support {target}'s {target_theme}.",
                f"This trine offers room to bring {transit_theme} and {target_theme} together in a constructive way.",
                f"The contact can make it easier to use {transit_theme} in support of {target_theme}.",
            ),
            "sextile": (
                f"The sextile offers an opening to apply {transit_theme} to a question involving {target_theme}.",
                f"This contact suggests a useful way to connect {transit_theme} with {target_theme}; start with one practical step.",
                f"The sextile can support a practical exchange between {transit_theme} and {target_theme}.",
            ),
            "conjunction": (
                f"The conjunction links {body}'s {transit_theme} with {target}'s {target_theme}.",
                f"Here, {transit_theme} and {target_theme} converge around the same concern.",
                f"This contact links {transit_theme} with {target_theme}.",
            ),
            "quincunx": (
                f"The quincunx can expose a mismatch between {body}'s {transit_theme} and {target}'s {target_theme}.",
                f"This contact may call for an adjustment in how {transit_theme} and {target_theme} fit together.",
                f"The quincunx invites you to reconsider how {transit_theme} and {target_theme} can coexist.",
            ),
            "inconjunct": (
                f"The inconjunct can expose a mismatch between {body}'s {transit_theme} and {target}'s {target_theme}.",
                f"This contact may call for an adjustment in how {transit_theme} and {target_theme} fit together.",
                f"The inconjunct invites you to reconsider how {transit_theme} and {target_theme} can coexist.",
            ),
        }
        aspect_interpretation = choose_variant(aspect_sentences.get(
            aspect, (f"The contact connects {transit_theme} with {target_theme}.",),
        ))
        chart_context = ""
        if house_match:
            house_number = house_match.group(1)
            context_options = (
                f"House {house_number} links this to {house_theme or 'that life area'}.",
                f"Through House {house_number}, this concerns {house_theme or 'that life area'}.",
                f"The House {house_number} link concerns {house_theme or 'that life area'}.",
                f"This connects with {house_theme or 'that life area'} through House {house_number}.",
            )
            chart_context = choose_variant(context_options)
        elif target_key in {"asc", "ascendant", "dsc", "descendant", "mc", "midheaven", "ic", "imumcoeli"}:
            angle_meanings = {
                "asc": "self-presentation", "ascendant": "self-presentation",
                "dsc": "close agreements", "descendant": "close agreements",
                "mc": "public direction", "midheaven": "public direction",
                "ic": "home foundations", "imumcoeli": "home foundations",
            }
            angle_meaning = angle_meanings[target_key]
            chart_context = choose_variant((
                f"Natal {target} links this contact with {angle_meaning}.",
                f"This contact reaches natal {target}, bringing {angle_meaning} into focus.",
                f"The natal {target} ties this contact to {angle_meaning}.",
            ))

        interpretation = aspect_interpretation
        if role == "action":
            return f"Use this {aspect} contact with {target_phrase} to {action}."
        if role == "opportunity":
            return f"{timing}{body} {verb} {target_phrase}{placement}. {interpretation} Use this opening to {action}."
        if role == "care":
            return f"{timing}{body} {verb} {target_phrase}{placement}. {interpretation} Take care to {action}."
        practical_step = action[:1].upper() + action[1:]
        action_sentence = f"Practical check: {practical_step}."
        return " ".join(part for part in (
            f"{timing}{body} {verb} {target_phrase}{placement}.",
            interpretation,
            chart_context,
            action_sentence,
        ) if part)

    def _reader_point_name(value: Any) -> str:
        raw = re.sub(r"\s+", " ", str(value or "")).strip()
        compact = re.sub(r"[^a-z0-9]+", "", raw.casefold())
        if compact in {"truenode", "meannode", "northnode"}:
            return "North Node"
        if compact == "southnode":
            return "South Node"
        return raw

    def cleaned(value: Any, *, register_only: bool = False, references: Any = None,
                area: str = "", role: str = "reading") -> str:
        text = re.sub(r"\s+", " ", str(value or "")).strip()
        if not text:
            return text
        sentences = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9])", text)
        kept: List[str] = []
        removed = False
        for sentence in sentences:
            sentence = sentence.strip()
            key = sentence_key(sentence)
            substantive = len(key.split()) >= 5
            if substantive and key in seen:
                removed = True
                continue
            kept.append(sentence)
            if substantive:
                seen.add(key)
        if register_only or not removed:
            return text
        # Do not leave an empty card/action when its entire text was a repeat.
        result = " ".join(part for part in kept if part).strip()
        return result or evidence_rewrite(references, area=area, role=role) or text

    # Overview has priority because it synthesizes the month's main story.
    for key in ("overview", "key_insight"):
        if month.get(key):
            cleaned(month[key], register_only=True)
    for key in ("opportunity", "area_for_care"):
        if story.get(key):
            evidence_key = "opportunity_evidence" if key == "opportunity" else "area_for_care_evidence"
            role = "opportunity" if key == "opportunity" else "care"
            story[key] = cleaned(story[key], references=story.get(evidence_key), role=role)
    for collection in ("primary_activations", "secondary_dates"):
        for activation in story.get(collection) or []:
            if not isinstance(activation, dict):
                continue
            current = activation.get("interpretation") or ""
            if current:
                activation["interpretation"] = cleaned(
                    current, references=activation.get("evidence"),
                    role="reading",
                )
            evidence = activation.get("evidence")
            if isinstance(evidence, dict) and evidence.get("interpretation"):
                evidence["interpretation"] = activation.get(
                    "interpretation", evidence["interpretation"],
                )
    for area in story.get("life_areas") or []:
        if not isinstance(area, dict):
            continue
        for key in ("interpretation", "practical_action"):
            if area.get(key):
                area[key] = cleaned(
                    area[key], references=area.get("evidence"),
                    area=str(area.get("area") or ""),
                    role="action" if key == "practical_action" else "reading",
                )
    for action in story.get("practical_actions") or []:
        if isinstance(action, dict) and action.get("text"):
            action["text"] = cleaned(
                action["text"], references=action.get("evidence"), role="action",
            )


def _deduplicate_monthly_copy_across_months(months: List[Dict[str, Any]]) -> None:
    """Remove exact repeated sentences from the same narrative layer in later months.

    Run after editorial polishing, which can normalize two differently worded
    inputs into identical customer-facing sentences. Contact references and
    dates are left untouched; overview, life-area prose, and actions are
    compared only with their corresponding layer or area.
    """
    seen_overviews: set[str] = set()
    seen_legacy_areas: Dict[str, set[str]] = {}
    seen_area_readings: Dict[str, set[str]] = {}
    seen_area_actions: Dict[str, set[str]] = {}
    area_fields = (
        ("career_and_finance", "career_and_finance"),
        ("love_and_romance", "love_and_romance"),
        ("home_and_family", "home_and_family"),
        ("health_and_routines", "health_and_routines"),
        ("growth_and_learning", "growth_and_learning"),
        ("inner_work", "inner_work"),
    )

    def key(sentence: str) -> str:
        return re.sub(r"[^a-z0-9]+", " ", str(sentence or "").casefold()).strip()

    def clean(text: Any, seen: set[str]) -> str:
        original = re.sub(r"\s+", " ", str(text or "")).strip()
        # LLM copy occasionally omits the space after a comma. Repair this
        # customer-facing punctuation after polishing, without changing the
        # calculated dates, contact labels, or the approved PDF layout.
        original = re.sub(r",(?=[A-Za-z])", ", ", original)
        if not original:
            return original
        sentences = [
            sentence.strip()
            for sentence in re.split(r"(?<=[.!?])\s+(?=[A-Z0-9])", original)
            if sentence.strip()
        ]
        kept = [sentence for sentence in sentences if not (key(sentence) and key(sentence) in seen)]
        revised = " ".join(kept).strip()
        if len(revised.split()) >= 8:
            result = revised
        else:
            # Keep short cards and one-sentence overviews readable.
            result = original
        for sentence in sentences:
            sentence_key = key(sentence)
            if len(sentence_key.split()) >= 5:
                seen.add(sentence_key)
        return result

    for month in sorted(
        (row for row in months if isinstance(row, dict)),
        key=lambda row: str(row.get("month") or ""),
    ):
        if month.get("overview"):
            month["overview"] = clean(month["overview"], seen_overviews)

        story = month.get("reader_story")
        if isinstance(story, dict) and isinstance(story.get("life_areas"), list):
            for area in story["life_areas"]:
                if not isinstance(area, dict):
                    continue
                area_key = str(area.get("area") or "").casefold()
                if area.get("interpretation"):
                    area["interpretation"] = clean(
                        area["interpretation"],
                        seen_area_readings.setdefault(area_key, set()),
                    )
                if area.get("practical_action"):
                    area["practical_action"] = clean(
                        area["practical_action"],
                        seen_area_actions.setdefault(area_key, set()),
                    )
        else:
            for field, area_key in area_fields:
                if month.get(field):
                    month[field] = clean(
                        month[field], seen_legacy_areas.setdefault(area_key, set()),
                    )

        # Activation prose is intentionally not deduplicated across different
        # evidence cards, but it still needs the same narrow punctuation repair
        # as the overview and life-area copy. Keep the displayed interpretation
        # and its nested evidence copy synchronized for downstream renderers.
        if isinstance(story, dict):
            for collection in ("primary_activations", "secondary_dates"):
                for activation in story.get(collection) or []:
                    if not isinstance(activation, dict):
                        continue
                    interpretation = activation.get("interpretation")
                    if isinstance(interpretation, str):
                        interpretation = re.sub(r",(?=[A-Za-z])", ", ", interpretation)
                        activation["interpretation"] = interpretation
                    evidence = activation.get("evidence")
                    if isinstance(evidence, dict) and isinstance(evidence.get("interpretation"), str):
                        evidence["interpretation"] = interpretation or re.sub(
                            r",(?=[A-Za-z])", ", ", evidence["interpretation"],
                        )


def _polish_bullet_point(text: str, *, max_chars: int | None = 100) -> str:
    """Polish a bullet point text.

    Retains the legacy 100-character cap by default. LLM-written yearly actions
    can opt out so complete recommendations survive report editing.
    """
    text = text.strip()
    
    # Remove bullet markers if present
    text = re.sub(r'^[•\-\*]\s*', '', text)
    
    # Remove trailing punctuation for bullets
    if text.endswith('.'):
        text = text[:-1]
    
    # Keep the legacy concise bullet limit unless the caller explicitly asks
    # to preserve a complete LLM-written recommendation.
    if max_chars is not None and len(text) > max_chars:
        text = text[:max_chars - 3] + '...'
    
    # Capitalize first letter
    if text and text[0].islower():
        text = text[0].upper() + text[1:]
    
    return text


def qa_edit_year_overview(commentary: str) -> str:
    """Apply QA editing to year-at-a-glance commentary.
    
    Args:
        commentary: Year overview text from LLM
        
    Returns:
        Polished year overview
    """
    return polish_narrative_text(commentary, area='general', ensure_readable=True)


def _repair_annual_area_phrasing(text: str) -> str:
    """Repair common chart-link fragments without leaving generator syntax."""
    clean = re.sub(r"\s+", " ", str(text or "")).strip()

    def ordinal(value: str) -> str:
        number = int(value)
        suffix = "th" if 10 <= number % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(number % 10, "th")
        return f"{number}{suffix}"

    clean = re.sub(
        r"\bIt connects with\s+(?:your\s+)?Natal\s+([A-Z][A-Za-z'-]*)\s+is in house\s+(\d+)"
        r"(?:,\s*(?:associated with\s+)?([^.;]+))?",
        lambda match: (
            f"The chart links {match.group(3).strip().lower()} through your natal {match.group(1)} "
            f"in the {ordinal(match.group(2))} house"
            if match.group(3) else
            f"Your natal {match.group(1)} is in the {ordinal(match.group(2))} house"
        ),
        clean,
        flags=re.IGNORECASE,
    )
    clean = re.sub(
        r"\bIt connects with\s+(?:your\s+)?Natal\s+([A-Z][A-Za-z'-]*)\s+rules\s+house\s+(\d+)"
        r"(?:,\s*associated with\s+([^.;]+))?",
        lambda match: (
            f"{match.group(1)}'s role as ruler of the {ordinal(match.group(2))} house "
            f"ties this contact to {match.group(3).rstrip()}"
            if match.group(3) else
            f"This contact reaches {match.group(1)}, ruler of the {ordinal(match.group(2))} house"
        ),
        clean,
        flags=re.IGNORECASE,
    )
    clean = re.sub(
        r";\s*(?:your\s+)?Natal\s+([A-Z][A-Za-z'-]*)\s+in\s+([A-Z][A-Za-z'-]*)"
        r"(?:,\s*house\s+(\d+))?",
        lambda match: (
            f". Your natal {match.group(1)} is in {match.group(2)}"
            + (f", in the {ordinal(match.group(3))} house" if match.group(3) else "")
        ),
        clean,
        flags=re.IGNORECASE,
    )
    return clean


def _has_annual_area_phrasing_artifact(text: str) -> bool:
    return bool(re.search(
        r"\bIt connects with\s+(?:your\s+)?Natal\b"
        r"|\bNatal\s+[A-Z][A-Za-z'-]*\s+rules\s+house\s+\d+\b"
        r"|;\s*(?:your\s+)?Natal\b"
        r"|\b(?:aspect style|primary focus|priority rank|contact score)\s*:"
        r"|\bselected by\s+(?:the\s+)?(?:shared\s+)?(?:monthly|annual)\s+(?:topic|selection|ranking)\s+rule\b"
        r"|\b(Sun|Moon|Mercury|Venus|Mars|Jupiter|Saturn|Uranus|Neptune|Pluto)\s+in\s+\1\s+in\b",
        str(text or ""),
        flags=re.IGNORECASE,
    ))


def _safe_annual_area_copy(area_title: str, field: str) -> str:
    if field == "overview":
        return (
            f"The chart interpretation for {area_title} is limited. Use practical evidence and your current circumstances "
            "to guide decisions."
        )
    if field == "opportunities":
        return (
            f"Review practical options in {area_title} against your real circumstances; symbolic timing does not promise an outcome."
        )
    return "Check the relevant expectations, resources, and responsibilities before making a commitment."


def qa_edit_yearly_report(report: Dict[str, Any]) -> Dict[str, Any]:
    """Apply comprehensive QA editing to entire yearly report.
    
    This is the main entry point for QA editing.
    
    Args:
        report: YearlyForecastReport dict
        
    Returns:
        Fully edited and polished report
    """
    logger.info("Applying QA editing to yearly forecast report")
    
    edited = report.copy()
    preserve_llm_actions = bool(edited.get('llm_narratives_requested'))
    
    # Western Sections 01 and 03 have already been grounded against calculated
    # evidence by the interpreter. A second free-form polish pass can remove
    # contact names/dates or change the interpretation after validation, so
    # preserve that accepted copy. The legacy Vedic QA path remains unchanged.
    western_report = str((edited.get('meta') or {}).get('system') or '').casefold() == 'western'
    if not western_report and 'year_at_glance' in edited and 'commentary' in edited['year_at_glance']:
        edited['year_at_glance']['commentary'] = qa_edit_year_overview(
            edited['year_at_glance']['commentary']
        )

    if 'year_at_glance' in edited and not western_report:
        year_summary = edited['year_at_glance']
        for key in ('defining_themes', 'opportunities', 'challenges'):
            for insight in year_summary.get(key, []) or []:
                if insight.get('title'):
                    insight['title'] = polish_narrative_text(
                        insight['title'], area='general', check_length=False
                    )
                if insight.get('explanation'):
                    insight['explanation'] = polish_narrative_text(
                        insight['explanation'], area='general'
                    )
        for month in year_summary.get('significant_months', []) or []:
            if month.get('explanation'):
                month['explanation'] = polish_narrative_text(
                    month['explanation'], area='general'
                )

    if not western_report:
        for forecast in edited.get('annual_life_forecasts', []) or []:
            area = str(forecast.get('area') or 'general')
            qa_area = {'career': 'career', 'finance': 'general', 'love': 'love',
                       'family': 'family', 'health': 'health', 'personal_growth': 'education'}.get(area, 'general')
            for key in ('title', 'overview', 'opportunities', 'challenges'):
                if forecast.get(key):
                    polished = polish_narrative_text(
                        forecast[key], area=qa_area, check_length=(key != 'title')
                    )
                    if key != 'title':
                        polished = _repair_annual_area_phrasing(polished)
                        if _has_annual_area_phrasing_artifact(polished):
                            logger.warning(
                                "yearly_section_03_copy_replaced area=%s field=%s reason=editorial_artifact",
                                area, key,
                            )
                            polished = _safe_annual_area_copy(
                                str(forecast.get('title') or area.replace('_', ' ')), key,
                            )
                    forecast[key] = polished
            if forecast.get('practical_actions'):
                forecast['practical_actions'] = [
                    _polish_bullet_point(
                        action, max_chars=None if preserve_llm_actions else 100
                    )
                    for action in forecast['practical_actions']
                ]

    if isinstance(edited.get('natal_chart'), dict):
        chart = edited['natal_chart']
        if chart.get('yearly_interpretation'):
            chart['yearly_interpretation'] = polish_narrative_text(
                chart['yearly_interpretation'], area='general'
            )

    if edited.get('section_narratives'):
        edited['section_narratives'] = {
            key: polish_narrative_text(text, area='general') if text else text
            for key, text in edited['section_narratives'].items()
        }

    if edited.get('annual_planner_recommendations'):
        for recommendation in edited['annual_planner_recommendations']:
            if isinstance(recommendation, dict) and recommendation.get('action'):
                recommendation['action'] = _polish_bullet_point(
                    recommendation['action'], max_chars=None
                )

    if edited.get('section_narratives'):
        for point in edited.get('major_turning_points', []) or []:
            if isinstance(point, dict) and point.get('practical_implication'):
                point['practical_implication'] = polish_narrative_text(
                    point['practical_implication'], area='general'
                )
    
    # Polish eclipse guidance
    if 'eclipses_and_lunations' in edited:
        for i, eclipse in enumerate(edited['eclipses_and_lunations']):
            if 'guidance' in eclipse:
                edited['eclipses_and_lunations'][i]['guidance'] = polish_narrative_text(
                    eclipse['guidance'],
                    area='spiritual'
                )
    
    # Polish all monthly sections
    if 'months' in edited:
        edited['months'] = [
            qa_edit_monthly_section(
                month, preserve_action_text=preserve_llm_actions
            )
            for month in edited['months']
        ]
        if western_report:
            _deduplicate_monthly_copy_across_months(edited['months'])
    
    # Log QA metrics
    _log_qa_metrics(edited)
    
    logger.info("QA editing complete")
    # Prompt evidence tokens are internal join keys. Strip them from every
    # customer-facing string after all editorial polishing has finished.
    return strip_internal_ids_recursive(edited)


def _log_qa_metrics(report: Dict[str, Any]) -> None:
    """Log quality metrics for monitoring."""
    if not QA_AVAILABLE:
        return
    
    try:
        # Sample one monthly section for metrics
        if report.get('months'):
            sample_month = report['months'][0]
            overview = sample_month.get('overview', '')
            
            if overview:
                metrics = get_qa_metrics(overview)
                logger.info(
                    "yearly_qa_metrics",
                    extra={
                        "avg_sentence_length": metrics.get("avg_sentence_length"),
                        "has_cliches": metrics.get("has_cliches", False),
                        "passes_checks": metrics.get("passes_checks", True),
                    }
                )
    except Exception as e:
        logger.debug(f"Could not log QA metrics: {e}")


__all__ = [
    'qa_edit_yearly_report',
    'qa_edit_monthly_section',
    'qa_edit_year_overview',
    'polish_narrative_text',
]

