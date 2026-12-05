"""Versioned traditional career-signature library and deterministic matcher.

The rules below describe symbolic correspondences within named traditions.
They are curated interpretive conventions, not empirically validated career
tests. New traditions must receive a separate rule set; chart-system labels are
never silently combined.
"""

from __future__ import annotations

import re
from math import isfinite
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from .aspects import MAJOR
from .constants import SIGN_NAMES
from .dashas_vimshottari import DASHA_ORDER
from .dignities import RULERS, dignity_for
from .divisional_charts import DIVISIONAL_CHART_VERSION
from .vedic import NAKSHATRAS, nakshatra_from_lon_sidereal
from .jyotisha_assessments import calculate_jyotisha_assessments
from .rule_execution import fact_ids_from_evidence, rule_execution_evidence


SIGNATURE_VERSION = "career-signatures-1.12.3"
MATCHER_VERSION = "career-signature-matcher-1.10.2"
ARCHETYPE_RANKING_VERSION = "context-free-career-archetype-ranking-1.0.0"
PLANET_CONDITION_VERSION = "career-planet-condition-1.3.0"

SOURCE_REFERENCES = {
    "ptolemy_tetrabiblos_iv": {
        "title": "Claudius Ptolemy, Tetrabiblos, Book IV, chapter 4 (Quality of Action)",
        "tradition": "Hellenistic / Western",
        "url": "https://original.sacred-texts.com/astro/ptb/ptb67.htm",
        "scope": "Midheaven and planetary testimony in traditional profession interpretation.",
    },
    "lilly_christian_astrology_ii": {
        "title": "William Lilly, Christian Astrology (1647), Book II, 10th house",
        "tradition": "Early modern Western",
        "url": "https://www.skyscript.co.uk/pdf/ca1.pdf",
        "scope": "Traditional house meanings including profession, office, honour and preferment.",
    },
    "lilly_profession": {
        "title": "William Lilly, An Introduction to Astrology, section on profession or employment",
        "tradition": "Early modern Western",
        "url": "https://tianmu.org/good-work-library/aquarian/occult-revival-and-neo-hermeticism/an-introduction-to-astrology-william-lilly",
        "scope": "Traditional consideration of the Ascendant and 10th-house rulers, Moon, Mars and Venus in employment questions.",
    },
    "bphs_bhavas_grahas": {
        "title": "Brihat Parashara Hora Shastra, sections on bhavas, grahas and yogas (edition numbering varies)",
        "tradition": "Jyotisha / Vedic",
        "url": "https://sanskritdocuments.org/iast/jyotisha/",
        "scope": "Traditional house-lord and planetary interpretation. Divisional-chart calculations use a separate, explicitly versioned rule record.",
    },
    "bphs_shodashavarga_ch6": {
        "title": "Brihat Parashara Hora Shastra, chapter 6 (the sixteen divisions)",
        "tradition": "Jyotisha / Vedic",
        "url": "https://divyachadhava.com/en/sanatan-sahitya/bphs-chapter-6-the-sixteen-divisions-of-a-r-i",
        "scope": "Selected Navamsa and Dashamsa sign-assignment conventions. Career relevance rules built on those charts are separately identified as WhatHoroscope editorial rules.",
    },
    "bphs_graha_drishti_ch26": {
        "title": "Brihat Parashara Hora Shastra, chapter 26, verses 1-5 (Graha Drishti)",
        "tradition": "Jyotisha / Vedic",
        "url": "https://www.siva.sh/brihat-parashara-hora-shastra/26/1-5",
        "scope": "Traditional sign-counted planetary aspects; the selected reading applies the general fractional series to nodes, gives Mars/Jupiter/Saturn their special aspects, and does not calculate degree-sensitive Drishti Bala.",
    },
    "bphs_planetary_sign_conditions_ch3": {
        "title": "Brihat Parashara Hora Shastra, chapter 3, verses 49-60 (sign condition and planetary relationships)",
        "tradition": "Jyotisha / Vedic",
        "url": "https://parashara.net/index.php?page=chapter3",
        "scope": "Sign dignity, Moolatrikona ranges, natural relationships and temporary relationships; this implementation reports these as context and does not calculate Shadbala.",
    },
    "bphs_shadbala_ch27": {
        "title": "Brihat Parashara Hora Shastra, chapter 27 (planetary strengths)",
        "tradition": "Jyotisha / Vedic",
        "url": "https://www.siva.sh/brihat-parashara-hora-shastra/27/1-5",
        "scope": "Six distinct planetary-strength components; this product currently exposes selected components and does not claim a complete Shadbala total.",
    },
    "bphs_avastha_ch45": {
        "title": "Brihat Parashara Hora Shastra, chapter 45 (planetary states)",
        "tradition": "Jyotisha / Vedic",
        "url": "https://www.siva.sh/brihat-parashara-hora-shastra/45/5",
        "scope": "Baladi and Jagradadi states are calculated as context; other Avastha systems remain unavailable.",
    },
    "phaladipika_ashtakavarga_ch23": {
        "title": "Mantreshwara, Phaladeepika, chapter 23 (Ashtakavarga)",
        "tradition": "Jyotisha / Vedic",
        "url": "https://www.siva.sh/phaladeepika/23",
        "scope": "Versioned unreduced Bhinna and Sarva Ashtakavarga sign-point tables; no reductions or timing interpretation are applied.",
    },
    "jyotisha_functional_lordship_product_method": {
        "title": "WhatHoroscope Jyotisha functional-lordship summary method",
        "tradition": "Jyotisha / Vedic, classical sign ownership",
        "url": "",
        "scope": "A limited house-ownership classification for context, not a complete functional beneficence or yoga judgment.",
    },
    "jyotisha_combustion_product_method": {
        "title": "WhatHoroscope configured Jyotisha combustion thresholds",
        "tradition": "Jyotisha / Vedic product convention",
        "url": "",
        "scope": "Versioned planet- and motion-sensitive angular-distance thresholds; conventions vary by source and lineage.",
    },
    "library_method": {
        "title": "WhatHoroscope career-signature library, editorial method note",
        "tradition": "WhatHoroscope",
        "url": "",
        "scope": "Documents the product's explicit, limited rule mappings and matching rubric; not a historical source.",
    },
}

# Reporting hierarchy supplied by the product owner. These labels organize
# interpretation and are not claimed to be classical rankings or scores.
CAREER_HOUSE_FRAMEWORK = {
    "version": "career-house-framework-1.0.0",
    "priority_note": "Critical / High / Supporting are WhatHoroscope's reporting priorities, not classical numerical rankings or empirical measures.",
    "houses": {
        1: {"priority": "critical", "career_significance": "Personality, initiative, personal capacity and leadership temperament."},
        2: {"priority": "high", "career_significance": "Income, accumulated wealth, speech and financial stability."},
        3: {"priority": "high", "career_significance": "Communication, initiative, courage, media, writing and enterprise."},
        4: {"priority": "supporting", "career_significance": "Education, foundations, institutional support, property and home environment."},
        5: {"priority": "high", "career_significance": "Intellect, creativity, strategy, entertainment, innovation and speculation."},
        6: {"priority": "critical", "career_significance": "Employment, service, competition, colleagues and professional obstacles."},
        7: {"priority": "high", "career_significance": "Business, partnerships, clients, contracts and public dealings."},
        8: {"priority": "supporting", "career_significance": "Research, transformation, uncertainty, crises and hidden systems."},
        9: {"priority": "high", "career_significance": "Fortune, mentors, higher learning, ethics and opportunities."},
        10: {"priority": "critical", "career_significance": "Profession, authority, reputation, status and achievement."},
        11: {"priority": "critical", "career_significance": "Career gains, promotions, networks, earnings and fulfilled ambitions."},
        12: {"priority": "supporting", "career_significance": "Foreign connections, multinational organizations, expenses and behind-the-scenes work."},
    },
    "combinations": {
        "career_identity_1_10": {"title": "Career identity (1 + 10)", "houses": [1, 10], "minimum_linked_lords": 1, "priority": "critical", "rationale": "A calculated connection between the ruler of the 1st house and the 10th-house career domain links personal direction with vocation."},
        "employment_growth_6_10_11": {"title": "Employment growth (6 + 10 + 11)", "houses": [6, 10, 11], "minimum_linked_lords": 2, "priority": "critical", "rationale": "Connections among work, profession and gains houses are considered for employment and advancement themes."},
        "career_wealth_2_10_11": {"title": "Career and livelihood (2 + 10 + 11)", "houses": [2, 10, 11], "minimum_linked_lords": 2, "priority": "high", "rationale": "Connections among resources, profession and gains houses are considered for livelihood themes, not as a wealth forecast."},
        "dharma_karma_9_10": {"title": "Recognition and authority (9 + 10)", "houses": [9, 10], "minimum_linked_lords": 1, "priority": "high", "rationale": "A calculated connection between the 9th and 10th-house rulers is included as a traditional recognition, authority and professional-direction theme."},
        "enterprise_3_7_10": {"title": "Enterprise and partnership (3 + 7 + 10)", "houses": [3, 7, 10], "minimum_linked_lords": 2, "priority": "high", "rationale": "Connections among initiative, clients or partners, and profession are considered for independent-business themes; they do not measure business viability."},
        "creative_visibility_5_10_11": {"title": "Creative visibility (5 + 10 + 11)", "houses": [5, 10, 11], "minimum_linked_lords": 2, "priority": "high", "rationale": "Connections among creative expression, profession and networks or gains are considered for creative-recognition themes, not as a fame prediction."},
        "research_application_8_9_10": {"title": "Research and application (8 + 9 + 10)", "houses": [8, 9, 10], "minimum_linked_lords": 2, "priority": "high", "rationale": "Connections among inquiry, advanced learning and profession are included as a curated research and technical-specialization theme, not a measure of research ability."},
    },
}

# Versioned planet symbolism for report context. Contemporary job examples are
# illustrative translations only: the matcher uses the separate, explicit
# archetype rules below and never treats one planet as a profession verdict.
_JYOTISHA_CAREER_PLANETS: Dict[str, Dict[str, Any]] = {
    "Sun": {"traditional_name": "Surya", "themes": ["authority", "power", "visibility", "status"], "illustrative_work_contexts": ["executive and public leadership", "government and senior responsibility"], "career_houses": [1, 5, 10, 11]},
    "Moon": {"traditional_name": "Chandra", "themes": ["public connection", "emotional responsiveness", "adaptability"], "illustrative_work_contexts": ["hospitality", "public-facing work", "media and care settings"], "career_houses": [4, 6, 7, 10, 11]},
    "Mars": {"traditional_name": "Mangala", "themes": ["drive", "courage", "technical action", "competition"], "illustrative_work_contexts": ["engineering", "surgery", "military and operations"], "career_houses": [1, 3, 6, 10, 11]},
    "Mercury": {"traditional_name": "Budha", "themes": ["intelligence", "commerce", "analysis", "communication"], "illustrative_work_contexts": ["technology", "consulting", "finance and product work"], "career_houses": [2, 3, 5, 6, 7, 10, 11]},
    "Jupiter": {"traditional_name": "Guru", "themes": ["wisdom", "judgment", "teaching", "counsel", "ethics"], "illustrative_work_contexts": ["strategy", "law", "education and advisory work"], "career_houses": [5, 9, 10, 11]},
    "Venus": {"traditional_name": "Shukra", "themes": ["art", "beauty", "aesthetics", "relationships"], "illustrative_work_contexts": ["cinema and performance", "fashion", "design and luxury fields"], "career_houses": [2, 5, 7, 10, 11]},
    "Saturn": {"traditional_name": "Shani", "themes": ["discipline", "structure", "responsibility", "perseverance"], "illustrative_work_contexts": ["administration", "manufacturing", "large organizations"], "career_houses": [6, 10, 11]},
    "Rahu": {"traditional_name": "Rahu", "themes": ["unconventional ambition", "disruption", "foreign influences"], "illustrative_work_contexts": ["emerging technology", "digital media", "global business"], "career_houses": [3, 9, 10, 11, 12]},
    "Ketu": {"traditional_name": "Ketu", "themes": ["specialization", "detachment", "investigation"], "illustrative_work_contexts": ["research", "technical specialization", "spiritual pursuits"], "career_houses": [6, 8, 9, 12]},
}
_WESTERN_TRADITIONAL_PLANETS: Dict[str, Dict[str, Any]] = {
    planet: {**config, "traditional_name": None}
    for planet, config in _JYOTISHA_CAREER_PLANETS.items()
    if planet not in {"Rahu", "Ketu"}
}
_WESTERN_MODERN_PLANETS: Dict[str, Dict[str, Any]] = {
    **_WESTERN_TRADITIONAL_PLANETS,
    "Uranus": {"traditional_name": None, "themes": ["innovation", "independence", "systems change"], "illustrative_work_contexts": ["technology and emerging systems"], "career_houses": [3, 6, 10, 11]},
    "Neptune": {"traditional_name": None, "themes": ["imagination", "image", "ambiguity"], "illustrative_work_contexts": ["visual media and imaginative work"], "career_houses": [5, 10, 11, 12]},
    "Pluto": {"traditional_name": None, "themes": ["intensity", "research", "transformation"], "illustrative_work_contexts": ["investigation and work involving major change"], "career_houses": [8, 10, 11]},
}
CAREER_PLANET_FRAMEWORK: Dict[str, Any] = {
    "version": "career-planet-framework-1.3.0",
    "interpretation_note": (
        "Planet themes and contemporary work examples are broad symbolic associations curated for this product. "
        "They do not identify aptitude, prove suitability or uniquely determine an occupation."
    ),
    "traditions": {
        "jyotisha_sidereal_traditional": {
            "planets": _JYOTISHA_CAREER_PLANETS,
            "assessment_dimensions": {
                "rule_matching": ["calculated house placement", "calculated house rulership and lord placement", "same-house co-location when a selected rule uses it"],
                "calculated_context_only": ["exact sidereal longitude and degree within sign", "sign dispositor and its calculated condition", "sign dignity and Moolatrikona status for the seven classical planets", "natural and temporary planetary relationships", "same-sign conjunction separation", "Parashari sign-counted Graha Drishti to classical planets, nodes and house signs", "functional house lordship groupings", "configured planet-specific combustion status", "Graha Yuddha close-longitude contacts (winner not assessed)", "Baladi and Jagradadi Avasthas", "unreduced Bhinna and Sarva Ashtakavarga", "selected Shadbala components without a total"],
                "available_without_interpretive_scoring": ["retrograde flag and longitudinal speed", "Nakshatra, pada and Vimshottari lord", "angular distance from the Sun"],
                "not_calculated": ["complete Shadbala total", "degree-sensitive Drishti Bala", "Graha Yuddha winner", "Deeptadi, Lajjitadi and Sayanaadi Avasthas", "Ashtakavarga reductions", "complete functional-beneficence judgment", "Rahu/Ketu intrinsic sign dignity or relationship rules", "Western major aspects"],
            },
            "strength_method": "Selected Shadbala components are calculated and exposed individually. The complete six-part Shadbala total is unavailable; no total is inferred from the partial components.",
            "connection_method": "Use calculated sign, house, sign lordship, same-house co-location, and separately labeled Parashari sign-counted Graha Drishti. Rahu and Ketu use the general fractional sign-aspect scheme; the special additional aspects are assigned only to Mars, Jupiter and Saturn. Node aspects do not affect alignment scores. No Western aspect rules are substituted.",
            "source_reference_ids": ["bphs_bhavas_grahas", "bphs_graha_drishti_ch26", "bphs_planetary_sign_conditions_ch3", "bphs_shadbala_ch27", "bphs_avastha_ch45", "phaladipika_ashtakavarga_ch23", "library_method"],
        },
        "western_tropical_traditional": {
            "planets": _WESTERN_TRADITIONAL_PLANETS,
            "assessment_dimensions": {
                "rule_matching": ["calculated house placement", "calculated house rulership and lord placement", "selected major aspects within each rule's orb"],
                "calculated_context_only": ["exact tropical longitude and degree within sign", "sign dispositor and its calculated condition", "retrograde flag and longitudinal speed", "conjunction separation", "solar angular distance"],
                "context_only": ["traditional sign dignity"],
                "not_calculated": ["complete planetary strength scoring", "combustion classification"],
            },
            "strength_method": "Report sign dignity only for the seven traditional planets; it is not a complete planetary-strength judgment.",
            "connection_method": "Use calculated sign, house, sign lordship, and supplied major aspects with their recorded orbs.",
            "source_reference_ids": ["ptolemy_tetrabiblos_iv", "lilly_profession", "library_method"],
        },
        "western_tropical_modern": {
            "planets": _WESTERN_MODERN_PLANETS,
            "assessment_dimensions": {
                "rule_matching": ["calculated house placement", "calculated house rulership and lord placement", "selected major aspects within each rule's orb"],
                "calculated_context_only": ["exact tropical longitude and degree within sign", "sign dispositor and its calculated condition", "retrograde flag and longitudinal speed", "conjunction separation", "solar angular distance"],
                "context_only": ["traditional sign dignity for the seven traditional planets"],
                "not_calculated": ["complete planetary strength scoring", "combustion classification", "outer-planet dignity scoring"],
            },
            "strength_method": "Report sign dignity only for the seven traditional planets; no dignity score is assigned to outer planets.",
            "connection_method": "Use calculated sign, house, sign lordship, and supplied major aspects with their recorded orbs; outer-planet symbolism is explicitly modern.",
            "source_reference_ids": ["ptolemy_tetrabiblos_iv", "lilly_profession", "library_method"],
        },
    },
}


# Broad profession families classify free-text context; they do not select a
# profession-specific report template. Multiple matches are retained.
CAREER_ARCHETYPES: Dict[str, Dict[str, Any]] = {
    "performing_arts_entertainment": {"title": "Performing arts and entertainment", "aliases": ("actor", "actress", "acting", "performer", "television", "feature film", "movie", "film actor", "film actress", "screen", "theatre", "theater", "singer", "dancer", "presenter", "entertainment", "फिल्म अभिनेत्री", "फ़िल्म अभिनेत्री", "सिनेमा अभिनेत्री", "फिल्मों में अभिनेत्री", "सिनेमाई अभिनेत्री", "సినిమా నటి", "సినీ నటి", "సినిమాల్లో నటిగా", "సినిమా నటిగా")},
    "creative_arts_media": {"title": "Creative arts and media", "aliases": ("artist", "designer", "writer", "author", "filmmaker", "film director", "creative director", "producer", "photographer", "journalist", "media", "creative", "music", "composer", "illustrator", "content creator")},
    "business_entrepreneurship": {"title": "Business and entrepreneurship", "aliases": ("entrepreneur", "founder", "startup", "start-up", "business owner", "business", "company", "enterprise", "self-employed", "independent business", "start a hospital", "start a clinic", "launch a hospital", "launch a clinic", "own practice")},
    "corporate_management_leadership": {"title": "Corporate management and leadership", "aliases": ("manager", "management", "team lead", "team leader", "director", "executive", "ceo", "chief executive", "vp", "vice president", "head of", "leadership", "corporate", "administrator")},
    "organizational_employment": {"title": "Organizational employment and service", "aliases": ("employee", "employment", "employed", "job", "staff role", "organization", "organisation", "organizational role", "organisational role", "service role")},
    "technology_engineering": {"title": "Technology and engineering", "aliases": ("software", "engineer", "engineering", "developer", "programmer", "technology", "tech", "data scientist", "ai strategist", "ai engineer", "product analyst", "product data analyst", "product metrics", "product analytics", "product manager", "systems analyst", "cybersecurity", "architect")},
    "science_research": {"title": "Science and research", "aliases": ("scientist", "researcher", "research", "academia", "laboratory", "lab", "physicist", "chemist", "biologist", "mathematician", "scholar")},
    "medicine_healthcare": {"title": "Medicine and healthcare", "aliases": ("doctor", "physician", "surgeon", "nurse", "medical", "medicine", "healthcare", "health care", "hospital", "therapist", "clinician", "dentist", "pharmacist")},
    "finance_commerce": {"title": "Finance and commerce", "aliases": ("finance", "financial", "banker", "accountant", "accounting", "investment", "trader", "commerce", "economist", "actuary", "auditor")},
    "law_government_public": {"title": "Law, government and public administration", "aliases": ("lawyer", "attorney", "judge", "legal", "government", "civil service", "public administration", "policy", "diplomat", "politician", "public servant")},
    "education_academia": {"title": "Education and academia", "aliases": ("teacher", "professor", "lecturer", "educator", "education", "academic", "school", "university", "instructor", "tutor")},
    "sports_athletics": {"title": "Sports and athletics", "aliases": ("athlete", "sports", "sportsperson", "player", "footballer", "cricketer", "runner", "swimmer", "champion", "coach", "olympic")},
    "public_leadership_communication": {"title": "Public leadership and communication", "aliases": ("public speaker", "speaker", "advocate", "activist", "influencer", "public figure", "community leader", "communication", "communications", "spokesperson", "campaigner")},
    "skilled_professions_independent_practice": {"title": "Skilled professions and independent practice", "aliases": ("consultant", "freelancer", "craft", "artisan", "electrician", "plumber", "mechanic", "architect", "independent practice", "practitioner", "tradesperson", "contractor")},
}

# Broad possible role and setting expressions are reference material, not a
# claim that a chart proves aptitude or ranks specific jobs. The executive
# section displays them only alongside a calculated archetype assessment.
CAREER_EXPRESSION_GUIDANCE: Dict[str, Dict[str, Any]] = {
    "performing_arts_entertainment": {"role_contexts": ["Screen and television performance", "Stage, voice and live performance"], "work_style_themes": ["Creative collaboration", "Public or audience-facing work"]},
    "creative_arts_media": {"role_contexts": ["Writing, design and production", "Editorial, arts and media work"], "work_style_themes": ["Project-based creation", "Communication and visual expression"]},
    "business_entrepreneurship": {"role_contexts": ["Business ownership and founding", "Independent consulting or practice"], "work_style_themes": ["Autonomy with commercial responsibility", "Client and partner relationships"]},
    "corporate_management_leadership": {"role_contexts": ["Team and department leadership", "Program or organizational management"], "work_style_themes": ["Coordination and accountability", "Decision-making within organizations"]},
    "organizational_employment": {"role_contexts": ["Specialist and team roles", "Service-oriented organizational work"], "work_style_themes": ["Shared structures and responsibilities", "Ongoing team or institutional settings"]},
    "technology_engineering": {"role_contexts": ["Engineering, software and product roles", "Technical analysis and systems work"], "work_style_themes": ["Problem-solving and iteration", "Structured collaboration"]},
    "science_research": {"role_contexts": ["Research and scientific analysis", "Academic or laboratory work"], "work_style_themes": ["Investigation and method", "Long-form inquiry"]},
    "medicine_healthcare": {"role_contexts": ["Clinical and healthcare practice", "Care, diagnostics and health systems"], "work_style_themes": ["Service and responsibility", "Team-based care environments"]},
    "finance_commerce": {"role_contexts": ["Finance and accounting", "Commerce and business analysis"], "work_style_themes": ["Resource stewardship", "Structured decisions and exchange"]},
    "law_government_public": {"role_contexts": ["Legal, policy and public administration", "Government and regulatory work"], "work_style_themes": ["Rules and public responsibility", "Argument, negotiation or representation"]},
    "education_academia": {"role_contexts": ["Teaching and learning design", "Academic and scholarly work"], "work_style_themes": ["Knowledge-sharing", "Mentoring or structured learning"]},
    "sports_athletics": {"role_contexts": ["Competitive sport and performance", "Coaching and athletic development"], "work_style_themes": ["Practice and performance cycles", "Team or individual competition"]},
    "public_leadership_communication": {"role_contexts": ["Public communication and advocacy", "Speaking, representation and campaigns"], "work_style_themes": ["Visible communication", "Collective or community engagement"]},
    "skilled_professions_independent_practice": {"role_contexts": ["Specialist practice and skilled trades", "Consulting and independent service"], "work_style_themes": ["Applied craft and responsibility", "Client, project or practice-based work"]},
}

ACHIEVEMENT_ARCHETYPES: Dict[str, Dict[str, Any]] = {
    "public_recognition": {"title": "Public recognition", "aliases": ("recognition", "recognized", "known", "fame", "famous", "visibility", "public profile", "public acclaim", "renowned", "successful movie actress", "successful feature film actress", "successful film actress", "successful actor", "successful actress", "सफल फिल्म अभिनेत्री", "सफल फ़िल्म अभिनेत्री", "प्रसिद्ध फिल्म अभिनेत्री", "విజయవంతమైన సినీ నటి", "ప్రసిద్ధ సినీ నటి")},
    "leadership_authority": {"title": "Leadership and authority", "aliases": ("leadership", "leader", "manager", "team lead", "team leader", "director", "ceo", "chief executive", "authority", "executive", "head of")},
    "professional_advancement": {"title": "Professional advancement", "aliases": ("promotion", "promoted", "advance", "advancement", "senior role", "move up", "career growth", "progression", "next level")},
    "financial_growth": {"title": "Financial growth", "aliases": ("financial growth", "wealth", "higher income", "earn more", "increase earnings", "financial success", "profit", "revenue growth")},
    "business_expansion": {"title": "Business expansion", "aliases": ("business expansion", "expand my business", "scale my business", "grow my business", "rapid expansion", "expand the company", "scale the company")},
    "commercial_success": {"title": "Commercial success", "aliases": ("commercial success", "commercially successful", "sustained commercial success", "commercial viability", "commercially viable", "box office success", "box-office success", "commercial returns")},
    "independent_career_development": {"title": "Independent career development", "aliases": ("independent", "self-employed", "own practice", "own business", "entrepreneur", "founder", "found a business", "start a business", "start my own", "start a hospital", "start a clinic", "launch a hospital", "launch a clinic")},
    "creative_recognition": {"title": "Creative recognition", "aliases": ("award", "award-winning", "creative recognition", "successful movie actress", "successful feature film actress", "successful film actress", "successful actor", "successful actress", "successful artist", "successful filmmaker", "hit film", "leading role", "lead role", "सफल फिल्म अभिनेत्री", "सफल फ़िल्म अभिनेत्री", "प्रसिद्ध फिल्म अभिनेत्री", "విజయవంతమైన సినీ నటి", "ప్రసిద్ధ సినీ నటి")},
    "international_expansion": {"title": "International professional expansion", "aliases": ("international", "global", "abroad", "overseas", "foreign market", "move abroad", "international career", "worldwide")},
    "career_stability": {"title": "Career stability", "aliases": ("stability", "stable career", "secure job", "job security", "consistent work", "long-term security", "sustainable business", "business sustainability", "business stability", "long-term business viability")},
    "major_professional_transition": {"title": "Major professional transition", "aliases": ("change careers", "career change", "switch career", "transition into", "move into", "move from", "change profession", "new profession", "feature film", "feature films", "movies", "film career", "start a hospital", "start a clinic", "launch a hospital", "launch a clinic", "फिल्मों में जाना", "फ़िल्मों में जाना", "सिनेमाई करियर", "సినిమాల్లో నటిగా", "సినీ రంగంలోకి")},
    "exceptional_career_achievement": {"title": "Exceptional career achievement", "aliases": ("national champion", "world champion", "top of my field", "best in the world", "exceptional achievement", "breakthrough success", "major award", "record-breaking")},
    "employment": {"title": "Securing employment", "aliases": ("find a job", "get a job", "secure employment", "seeking employment", "job search", "unemployed", "return to work", "new job")},
    "career_recovery": {"title": "Career recovery", "aliases": ("career recovery", "restart my career", "rebuild my career", "return after a break", "career setback", "recover career")},
}

TRANSITION_TYPES: Dict[str, Tuple[str, ...]] = {
    "professional_medium_change": ("television to film", "tv to film", "feature film", "feature films", "movies", "film career", "screen acting", "फिल्मों में जाना", "फ़िल्मों में जाना", "सिनेमा अभिनेत्री", "సినిమాల్లో నటిగా", "సినీ రంగంలోకి"),
    "promotion": ("promotion", "promoted", "advance", "move up", "next level", "senior role"),
    "leadership_move": ("leadership", "team lead", "team leader", "manager", "director", "ceo", "chief executive", "head of"),
    "career_change": ("change careers", "career change", "switch career", "new profession", "change profession", "transition into"),
    "entrepreneurship": ("entrepreneur", "founder", "found a business", "start a business", "start my own", "own business", "self-employed", "start a hospital", "start a clinic", "launch a hospital", "launch a clinic"),
    "employment_search": ("find a job", "get a job", "secure employment", "job search", "unemployed", "seeking employment"),
    "international_expansion": ("international", "global", "abroad", "overseas", "foreign market"),
    "recognition": ("recognition", "famous", "fame", "award", "recognized", "renowned"),
    "financial_advancement": ("financial growth", "earn more", "higher income", "wealth", "increase earnings"),
    "stability": ("stability", "stable career", "job security", "secure job"),
    "career_recovery": ("career recovery", "restart my career", "rebuild my career", "return after a break"),
    "profession_exploration": ("explore a career", "exploring a profession", "choose a career", "future profession", "student"),
}


def _clean(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _matches_any(text: str, terms: Iterable[str]) -> bool:
    # Treat hyphenated compounds as the same words as their space-separated
    # forms (e.g. "feature-film" and "feature film") for free-text matching.
    normalize = lambda value: re.sub(r"[\-\u2010-\u2015]+", " ", str(value).casefold())
    haystack = normalize(text)
    return any(
        re.search(rf"(?<!\w){re.escape(normalize(term))}(?!\w)", haystack)
        for term in terms
    )


def _classify(text: str, library: Dict[str, Dict[str, Any]]) -> List[str]:
    normalized = _clean(text)
    if not normalized:
        return []
    return [key for key, item in library.items() if _matches_any(normalized, item["aliases"])]


def _classify_profession(text: str) -> List[str]:
    """Classify work descriptions without mistaking function words for a career path.

    Broad descriptions such as "business analyst working on product metrics"
    contain words that also occur in entrepreneurship and academic research.
    In this context those words describe the analyst's work, not business
    ownership or a scientific-research profession.
    """
    normalized = _clean(text)
    archetypes = _classify(normalized, CAREER_ARCHETYPES)
    folded = normalized.casefold()
    analyst_role = _matches_any(folded, ("business analyst", "product analyst", "data analyst"))
    ownership_context = _matches_any(folded, (
        "founder", "entrepreneur", "business owner", "company owner", "start a business",
        "found a company", "own business", "self-employed", "independent business",
    ))
    if analyst_role and not ownership_context:
        archetypes = [item for item in archetypes if item != "business_entrepreneurship"]
    user_research_only = _matches_any(folded, ("user research", "market research", "customer research"))
    explicit_research_career = _matches_any(folded, (
        "researcher", "scientist", "research scientist", "academic researcher", "laboratory",
    ))
    if user_research_only and not explicit_research_career:
        archetypes = [item for item in archetypes if item != "science_research"]
    return archetypes


def normalize_planning_horizon(value: Any) -> Tuple[Optional[str], str]:
    raw = _clean(value)
    compact = raw.casefold().replace("-", " ").replace("_", " ")
    compact = re.sub(r"^next\s+", "", compact)
    aliases = {
        "6_months": ("6 months", "six months", "half year", "6 mo", "6 month"),
        "12_months": ("12 months", "twelve months", "one year", "1 year", "12 month", "year"),
        "24_months": ("24 months", "twenty four months", "two years", "2 years", "2 year", "24 month"),
        "3_years": ("3 years", "three years", "36 months", "3 year"),
    }
    for normalized, values in aliases.items():
        if compact == normalized.replace("_", " ") or compact in values:
            return normalized, raw
    return None, raw


def normalize_professional_context(context: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Normalize free-text profession, ambition, outcome and transition labels."""
    context = context or {}

    def supplied(value: Any) -> bool:
        if value is None:
            return False
        if isinstance(value, str):
            return bool(value.strip())
        if isinstance(value, (list, tuple, set, dict)):
            return bool(value)
        return True

    context_supplied = any(
        supplied(value) for key, value in context.items()
        if key != "planning_horizon"
    )
    current_profession = _clean(context.get("current_profession"))
    current_job_title = _clean(context.get("current_job_title"))
    career_history = context.get("career_history")
    current_role_claims: List[Tuple[str, str]] = []
    if current_profession:
        current_role_claims.append(("current_profession", current_profession))
    if current_job_title:
        current_role_claims.append(("current_job_title", current_job_title))
    if isinstance(career_history, list):
        for index, entry in enumerate(career_history):
            if not isinstance(entry, dict) or not (entry.get("current") is True or entry.get("is_current") is True):
                continue
            role = _clean(entry.get("profession") or entry.get("job_title") or entry.get("title"))
            if role:
                current_role_claims.append((f"career_history[{index}]", role))

    def is_unemployed_claim(value: str) -> bool:
        return _matches_any(value, ("unemployed", "between jobs", "job seeker", "not currently working"))

    claim_archetypes = [
        (field, value, _classify_profession(value), is_unemployed_claim(value))
        for field, value in current_role_claims
    ]
    conflicting_claims = []
    for index, left in enumerate(claim_archetypes):
        for right in claim_archetypes[index + 1:]:
            _, left_value, left_archetypes, left_unemployed = left
            _, right_value, right_archetypes, right_unemployed = right
            incompatible = (
                (left_unemployed and bool(right_archetypes))
                or (right_unemployed and bool(left_archetypes))
                or (bool(left_archetypes) and bool(right_archetypes) and not set(left_archetypes).intersection(right_archetypes))
            )
            if incompatible:
                conflicting_claims.append({"first": left_value, "second": right_value})
    context_warnings = []
    if conflicting_claims:
        context_warnings.append({
            "code": "conflicting_current_role_claims",
            "claims": conflicting_claims,
            "message": "The supplied current-role details conflict. Current-role personalization is withheld until the details are clarified.",
        })
    current = (
        "" if conflicting_claims
        else current_profession or current_job_title
        or next((value for _, value in current_role_claims), "")
        or _clean(context.get("career_stage"))
    )
    aspiration = _clean(context.get("primary_aspiration"))
    preferred = re.sub(r"\bemplyable\b", "employment", _clean(context.get("preferred_path")), flags=re.IGNORECASE)
    preferred_key = preferred.casefold()
    if _matches_any(preferred_key, ("promotion", "advancement", "manager", "management", "executive", "leadership", "team lead", "decision authority")):
        preferred_path_category = "leadership"
    elif _matches_any(preferred_key, ("entrepreneur", "business owner", "self employed", "independent business", "freelance")):
        preferred_path_category = "entrepreneurship"
    elif _matches_any(preferred_key, ("specialist", "expert", "individual contributor")):
        preferred_path_category = "specialist"
    elif _matches_any(preferred_key, ("employ", "organization", "organisation", "job", "employee", "learning department", "corporate", "team")):
        preferred_path_category = "employment"
    elif preferred_key in {"undecided", "not sure", "open"}:
        preferred_path_category = "undecided"
    else:
        preferred_path_category = None
    target_profession = _clean(context.get("desired_profession") or context.get("desired_role") or context.get("target_role") or context.get("target_profession"))
    current_industry = _clean(context.get("industry") or context.get("current_industry"))
    target_industry = _clean(context.get("target_industry"))
    raw_options = context.get("career_options") or context.get("compare_professions") or context.get("comparison_professions") or []
    if isinstance(raw_options, str):
        option_labels = [item.strip() for item in re.split(r"[;,\n]", raw_options) if item.strip()]
    elif isinstance(raw_options, (list, tuple)):
        option_labels = [_clean(item) for item in raw_options if _clean(item)]
    else:
        option_labels = []
    option_labels = option_labels[:6]
    career_option_records = []
    comparison_archetypes = []
    for option_label in option_labels:
        option_archetypes = _classify_profession(option_label)
        career_option_records.append({"label": option_label, "archetype_ids": option_archetypes})
        comparison_archetypes.extend(option_archetypes)
    target_text = " ".join(item for item in (target_profession, aspiration, preferred, target_industry) if item)
    normalized_horizon, horizon_raw = normalize_planning_horizon(context.get("planning_horizon"))
    current_archetypes = _classify_profession(" ".join(item for item in (current, current_industry) if item))
    # If the request supplies a target occupation explicitly, classify that as
    # the profession and keep achievement language (e.g. leadership or fame)
    # in the separate achievement assessment. Without an explicit target role,
    # the stated ambition and preferred path remain the profession clues.
    profession_text = (
        " ".join(item for item in (target_profession, target_industry) if item)
        if target_profession
        else " ".join(item for item in (aspiration, preferred, target_industry) if item)
    )
    target_archetypes = _classify_profession(profession_text)
    # When a free-text target says only "movies", the current occupation can
    # clarify the professional family without asserting any unprovided facts.
    if not target_archetypes and any(token in target_text.casefold() for token in ("movie", "film", "acting", "screen")):
        target_archetypes = [item for item in current_archetypes if item == "performing_arts_entertainment"]
    achievement = _classify(target_text, ACHIEVEMENT_ARCHETYPES)
    # A current job title is context, not evidence of a desired transition.
    transition_text = " ".join(item for item in (target_text, _clean(context.get("transition_type"))) if item)
    transition = [key for key, aliases in TRANSITION_TYPES.items() if _matches_any(transition_text, aliases)]
    if current and target_archetypes and current_archetypes and not set(current_archetypes).intersection(target_archetypes):
        transition.insert(0, "career_change")
    # Keep a change of medium visible even when television and film work share
    # the same broad performing-arts archetype. This only classifies the
    # user-supplied context; it does not affect which chart rules are matched.
    current_is_television = _matches_any(current, ("television", "tv"))
    target_is_film = _matches_any(profession_text, ("film", "movie", "cinema"))
    if (
        current_is_television
        and target_is_film
        and "performing_arts_entertainment" in current_archetypes
        and "performing_arts_entertainment" in target_archetypes
        and "professional_medium_change" not in transition
    ):
        transition.insert(0, "professional_medium_change")
    if not transition and target_archetypes and not current:
        transition = ["profession_entry"]
    if not transition and current and not target_text:
        transition = ["career_direction_unspecified"]
    careers = list(dict.fromkeys(current_archetypes + target_archetypes))
    comparison_archetypes = list(dict.fromkeys(current_archetypes + target_archetypes + comparison_archetypes))
    return {
        "current_profession": current or None,
        "context_warnings": context_warnings,
        "primary_aspiration": aspiration or None,
        "preferred_path": preferred or None,
        "preferred_path_category": preferred_path_category,
        "professional_context_supplied": context_supplied,
        "planning_horizon": normalized_horizon,
        "planning_horizon_label": {
            "6_months": "Six months", "12_months": "12 months", "24_months": "Two years", "3_years": "Three years"
        }.get(normalized_horizon, horizon_raw or "Not supplied"),
        "career_archetype": careers,
        "current_career_archetypes": current_archetypes,
        "target_career_archetypes": target_archetypes,
        "comparison_career_archetypes": comparison_archetypes,
        "career_option_records": career_option_records,
        "achievement_archetype": achievement,
        "transition_type": list(dict.fromkeys(transition)),
        "target_profession": target_profession or None,
        "current_industry": current_industry or None,
        "target_industry": target_industry or None,
        "raw_context": dict(context),
        "goal_supplied": bool(aspiration or preferred or target_profession),
    }


# Each rule is a small conventional association, with independent citations
# and explicit evidence requirements. House data is considered inapplicable
# (not absent) when birth-time-dependent houses are unavailable.
def _rule(rule_id: str, title: str, family: str, weight: int, rationale: str, **criteria: Any) -> Dict[str, Any]:
    related_houses = set(criteria.get("houses") or [])
    related_houses.update(criteria.get("house_lord_houses") or [])
    if criteria.get("ruler_house") is not None:
        try:
            related_houses.add(int(criteria["ruler_house"]))
        except (TypeError, ValueError):
            pass
    house_priority_rank = {"supporting": 1, "high": 2, "critical": 3}
    house_priorities = sorted({
        CAREER_HOUSE_FRAMEWORK["houses"][number]["priority"]
        for number in sorted(related_houses)
        if isinstance(number, int) and number in CAREER_HOUSE_FRAMEWORK["houses"]
    }, key=lambda value: house_priority_rank[value], reverse=True)
    return {
        "id": rule_id, "title": title, "family": family, "weight": weight,
        "priority": "primary" if weight >= 3 else "secondary" if weight == 2 else "contextual",
        "house_reporting_priorities": house_priorities,
        "house_reporting_priority_rank": max((house_priority_rank[value] for value in house_priorities), default=0),
        "rationale": rationale,
        "alternative_expression": criteria.pop(
            "alternative_expression",
            "This is one symbolic reading only; the rule does not select a fixed lived outcome or disqualify other paths.",
        ),
        "source_references": criteria.pop("source_references", ["lilly_profession", "library_method"]),
        **criteria,
    }


def _house_connection_rule(
    rule_id: str,
    combination_id: str,
    family: str,
    weight: int,
    tradition: str,
) -> Dict[str, Any]:
    combination = CAREER_HOUSE_FRAMEWORK["combinations"][combination_id]
    if tradition == "jyotisha":
        source_references = ["bphs_bhavas_grahas", "library_method"]
        method_note = (
            "In this limited Jyotisha product rule, a configured number of listed house lords must occupy another house in the same group. "
            "This is a limited house-lord relationship, not a claim that a named classical yoga was calculated."
        )
    else:
        source_references = ["lilly_profession", "library_method"]
        method_note = (
            "In this limited Western product rule, a configured number of listed house rulers must occupy another house in the same group. "
            "This is a curated house-ruler connection, not a complete traditional judgment of the chart."
        )
    return _rule(
        rule_id,
        combination["title"],
        family,
        weight,
        combination["rationale"] + " " + method_note,
        kind="house_lord_connection",
        houses=list(combination["houses"]),
        house_lord_houses=list(combination["houses"]),
        minimum_linked_lords=int(combination["minimum_linked_lords"]),
        combination_id=combination_id,
        source_references=source_references,
    )


_WESTERN_COMMON = [
    _rule("career.mc_ruler", "Midheaven ruler in an angular house", "career_axis", 2, "The Midheaven and its ruler are considered as Western vocational significators; angular placement is an emphasis, not an outcome claim.", kind="mc_ruler_in_houses", houses=[1, 4, 7, 10], source_references=["ptolemy_tetrabiblos_iv", "lilly_christian_astrology_ii"]),
    _rule("career.ruler10", "Tenth-house ruler in an angular house", "career_axis", 3, "The 10th-house ruler is a traditional profession significator; angular placement gives this indicator career relevance.", kind="ruler_in_houses", ruler_house=10, houses=[1, 4, 7, 10], source_references=["ptolemy_tetrabiblos_iv", "lilly_profession"]),
    _house_connection_rule("career.house_combo.identity_1_10", "career_identity_1_10", "career_axis", 2, "western"),
]

WESTERN_RULES: Dict[str, List[Dict[str, Any]]] = {
    "performing_arts_entertainment": [
        *_WESTERN_COMMON,
        _rule("performing.5th", "Creative-expression house", "craft", 3, "The 5th house is used here as a traditional creative-expression context; it does not indicate acting ability.", kind="ruler_in_houses", ruler_house=5, houses=[5, 10, 11], source_references=["lilly_christian_astrology_ii", "library_method"]),
        _rule("performing.venus", "Venus linked with creative or career houses", "craft", 2, "Venus is a traditional significator of aesthetic and artistic matters; house context is required for this rule.", kind="planet_in_houses", planets=["Venus"], houses=[5, 10], source_references=["ptolemy_tetrabiblos_iv", "lilly_profession"]),
        _rule("performing.expression", "Luminary or Mercury in creative / public houses", "craft", 1, "Sun, Moon and Mercury are considered with the 5th and 10th houses as possible expression or communication themes.", kind="planet_in_houses", planets=["Sun", "Moon", "Mercury"], houses=[5, 10], source_references=["ptolemy_tetrabiblos_iv", "library_method"]),
        _rule("performing.audience", "Career ruler connected with audience networks", "audience", 1, "The 11th house is included as a secondary audience and professional-network context, not as a measure of popularity.", kind="ruler_in_houses", ruler_house=10, houses=[11], source_references=["lilly_christian_astrology_ii", "library_method"]),
        _rule("performing.tension", "Saturn square or opposition to creative significators", "tension", 1, "Within this product's selected Western convention, a close Saturn square or opposition can be read as constraint, discipline or delay; a conjunction or other aspect is not counted by this tension rule and no aspect negates creative work.", kind="hard_aspect_from", source="Saturn", targets=["Venus", "Sun", "Moon", "Mercury"], aspects=["square", "opposition"], max_orb=6, polarity="tension", source_references=["lilly_profession", "library_method"]),
    ],
    "creative_arts_media": [
        *_WESTERN_COMMON,
        _rule("creative.5th", "Creative-expression house", "craft", 3, "The 5th house is used as a traditional context for creative expression, not proof of talent.", kind="ruler_in_houses", ruler_house=5, houses=[5, 10, 11], source_references=["lilly_christian_astrology_ii", "library_method"]),
        _rule("creative.venus", "Venus in creative or public houses", "craft", 2, "Venus is a traditional artistic significator when considered with relevant house context.", kind="planet_in_houses", planets=["Venus"], houses=[5, 10], source_references=["ptolemy_tetrabiblos_iv", "lilly_profession"]),
        _rule("creative.mercury", "Mercury in communication or career houses", "communication", 2, "Mercury is considered for communication and craft when connected to relevant houses.", kind="planet_in_houses", planets=["Mercury"], houses=[3, 5, 10], source_references=["ptolemy_tetrabiblos_iv", "library_method"]),
        _rule("creative.tension", "Saturn square or opposition to Venus or Mercury", "tension", 1, "Within this product's selected Western convention, a close Saturn square or opposition can symbolize constraint, revision or disciplined craft as a tension, not disqualification; a conjunction or other aspect is not counted by this rule.", kind="hard_aspect_from", source="Saturn", targets=["Venus", "Mercury"], aspects=["square", "opposition"], max_orb=6, polarity="tension", source_references=["lilly_profession", "library_method"]),
    ],
    "business_entrepreneurship": [
        *_WESTERN_COMMON,
        _rule("business.ruler1", "Chart ruler in a career or resource house", "initiative", 2, "Traditional chart-ruler placement is considered as a symbolic link between personal agency and vocational or resource matters.", kind="ruler_in_houses", ruler_house=1, houses=[2, 10, 11], source_references=["lilly_profession", "library_method"]),
        _rule("business.ruler10", "Career ruler in an independent or resource house", "enterprise", 2, "The 10th-house ruler's placement is considered alongside the 2nd and 1st houses; it does not predict business success.", kind="ruler_in_houses", ruler_house=10, houses=[1, 2, 7, 10, 11], source_references=["ptolemy_tetrabiblos_iv", "library_method"]),
        _house_connection_rule("business.house_combo.enterprise_3_7_10", "enterprise_3_7_10", "enterprise", 2, "western"),
        _rule("business.mars", "Mars in initiative or career houses", "initiative", 1, "Mars is treated as a traditional significator of action when connected to vocational context.", kind="planet_in_houses", planets=["Mars"], houses=[1, 2, 10], source_references=["ptolemy_tetrabiblos_iv", "lilly_profession"]),
        _rule("business.tension", "Saturn square or opposition to career ruler", "tension", 1, "Within this product's selected Western convention, a close Saturn square or opposition to the career ruler may symbolize structural limits or sustained responsibility; it is not a business-outcome prediction, and a conjunction or other aspect is not counted by this rule.", kind="hard_aspect_to_ruler", ruler_house=10, source="Saturn", aspects=["square", "opposition"], max_orb=6, polarity="tension", source_references=["lilly_profession", "library_method"]),
    ],
    "corporate_management_leadership": [
        *_WESTERN_COMMON,
        _rule("leadership.authority", "Sun, Jupiter or Saturn in angular houses", "authority", 3, "Traditional interpretations associate the Sun with authority, Jupiter with honor, and Saturn with responsibility; angular placement makes this a career-relevant emphasis.", kind="planet_in_houses", planets=["Sun", "Jupiter", "Saturn"], houses=[1, 4, 7, 10], source_references=["ptolemy_tetrabiblos_iv", "lilly_christian_astrology_ii"]),
        _rule("leadership.ruler10", "Career ruler in an angular house", "authority", 2, "The 10th-house ruler in an angle links vocational symbolism with visible responsibility.", kind="ruler_in_houses", ruler_house=10, houses=[1, 4, 7, 10], source_references=["ptolemy_tetrabiblos_iv", "lilly_profession"]),
        _rule("leadership.sun", "Sun connected with the career ruler", "authority", 1, "A calculated major aspect links traditional solar authority themes with the vocational ruler.", kind="aspect_to_ruler", ruler_house=10, source="Sun", max_orb=6, source_references=["ptolemy_tetrabiblos_iv", "library_method"]),
        _rule("leadership.tension", "Saturn square or opposition to Sun or career ruler", "tension", 1, "Within this product's selected Western convention, a close Saturn square or opposition may symbolize tension around authority, responsibility or pace; it is not evidence against leadership, and a conjunction or other aspect is not counted by this rule.", kind="hard_aspect_from", source="Saturn", targets=["Sun"], aspects=["square", "opposition"], max_orb=6, polarity="tension", source_references=["lilly_profession", "library_method"]),
    ],
    "organizational_employment": [
        *_WESTERN_COMMON,
        _rule("employment.ruler6", "Sixth-house ruler linked with work or career houses", "service", 2, "The 6th-house ruler is considered for service and daily-work topics when connected with livelihood or career houses; this is not a hiring prediction.", kind="ruler_in_houses", ruler_house=6, houses=[2, 6, 10, 11], source_references=["lilly_christian_astrology_ii", "lilly_profession"]),
        _rule("employment.ruler10", "Career ruler linked with service or livelihood houses", "vocation", 2, "The 10th-house ruler is considered with service and livelihood houses as a symbolic employment context, not an employer decision.", kind="ruler_in_houses", ruler_house=10, houses=[2, 6, 10, 11], source_references=["lilly_christian_astrology_ii", "lilly_profession"]),
        _rule("employment.saturn", "Saturn in work or career houses", "structure", 1, "Saturn is traditionally associated with order and responsibility when placed in work or career houses; it does not indicate job security.", kind="planet_in_houses", planets=["Saturn"], houses=[2, 6, 10], source_references=["lilly_profession", "library_method"]),
    ],
    "technology_engineering": [
        *_WESTERN_COMMON,
        _rule("technology.mercury", "Mercury in work, communication or career houses", "analysis", 2, "Mercury's traditional association with calculation and communication is considered with relevant houses.", kind="planet_in_houses", planets=["Mercury"], houses=[3, 6, 10], source_references=["ptolemy_tetrabiblos_iv", "library_method"]),
        _rule("technology.saturn", "Saturn in work or career houses", "structure", 2, "Saturn's traditional association with structure and sustained responsibility is considered in vocational context.", kind="planet_in_houses", planets=["Saturn"], houses=[6, 10], source_references=["ptolemy_tetrabiblos_iv", "library_method"]),
        _rule("technology.mars", "Mars in work or craft houses", "craft", 1, "Mars is considered as an action and technical-work significator only when connected to relevant houses.", kind="planet_in_houses", planets=["Mars"], houses=[3, 6, 10], source_references=["ptolemy_tetrabiblos_iv", "lilly_profession"]),
        _rule("technology.tension", "Mercury in hard aspect to Saturn", "tension", 1, "This can represent a tension between speed and caution or analysis and constraint in the symbolic reading.", kind="aspect_pair", p1="Mercury", p2="Saturn", aspects=["square", "opposition"], max_orb=5, polarity="tension", source_references=["library_method"]),
    ],
    "science_research": [
        *_WESTERN_COMMON,
        _rule("research.mercury", "Mercury in study, work or career houses", "analysis", 2, "Mercury's traditional association with reasoning and learned craft is considered with relevant house context.", kind="planet_in_houses", planets=["Mercury"], houses=[3, 6, 9, 10], source_references=["ptolemy_tetrabiblos_iv", "library_method"]),
        _rule("research.jupiter", "Jupiter in study or career houses", "learning", 2, "Jupiter is traditionally associated with teaching and higher learning in relevant contexts.", kind="planet_in_houses", planets=["Jupiter"], houses=[5, 9, 10], source_references=["ptolemy_tetrabiblos_iv", "lilly_christian_astrology_ii"]),
        _rule("research.saturn", "Saturn in study, work or career houses", "method", 1, "Saturn is used as a secondary symbol for method, limits and sustained inquiry.", kind="planet_in_houses", planets=["Saturn"], houses=[6, 9, 10, 12], source_references=["library_method"]),
        _rule("research.tension", "Saturn in hard aspect to Mercury", "tension", 1, "This can symbolize friction between inquiry and constraint or rigor; it does not establish research aptitude.", kind="aspect_pair", p1="Saturn", p2="Mercury", aspects=["square", "opposition"], max_orb=5, polarity="tension", source_references=["library_method"]),
    ],
    "medicine_healthcare": [
        *_WESTERN_COMMON,
        _rule("healthcare.routine", "Sixth-house ruler in the career or service houses", "service", 2, "The 6th house is considered for service and daily work, linked to the 10th for vocational context.", kind="ruler_in_houses", ruler_house=6, houses=[6, 10, 12], source_references=["lilly_christian_astrology_ii", "library_method"]),
        _rule("healthcare.mercury", "Mercury in work, study or service houses", "analysis", 1, "Mercury is a secondary traditional symbol for diagnosis, learning and information handling.", kind="planet_in_houses", planets=["Mercury"], houses=[6, 9, 10, 12], source_references=["ptolemy_tetrabiblos_iv", "library_method"]),
        _rule("healthcare.moon", "Moon in service or career houses", "care", 1, "The Moon is considered as a contextual symbol of care and changing conditions, not a medical aptitude test.", kind="planet_in_houses", planets=["Moon"], houses=[6, 10, 12], source_references=["lilly_profession", "library_method"]),
        _rule("healthcare.tension", "Saturn in hard aspect to the Moon", "tension", 1, "This may symbolize emotional or institutional constraint in a traditional reading; it does not imply inability to care.", kind="aspect_pair", p1="Saturn", p2="Moon", aspects=["square", "opposition"], max_orb=5, polarity="tension", source_references=["library_method"]),
    ],
    "finance_commerce": [
        *_WESTERN_COMMON,
        _rule("finance.ruler2", "Second-house ruler in career or resource houses", "resources", 2, "The 2nd house is used for personal resources and the 10th for profession; their ruler placement is a symbolic association, not a wealth estimate.", kind="ruler_in_houses", ruler_house=2, houses=[2, 8, 10, 11], source_references=["lilly_christian_astrology_ii", "library_method"]),
        _rule("finance.mercury", "Mercury in resource, work or career houses", "calculation", 2, "Mercury's traditional association with calculation and exchange is considered with resource and vocational houses.", kind="planet_in_houses", planets=["Mercury"], houses=[2, 6, 8, 10], source_references=["ptolemy_tetrabiblos_iv", "library_method"]),
        _rule("finance.saturn", "Saturn in resource or career houses", "structure", 1, "Saturn is considered as a symbol of accounting, limits and structure, not a measure of financial outcome.", kind="planet_in_houses", planets=["Saturn"], houses=[2, 8, 10], source_references=["library_method"]),
        _rule("finance.tension", "Mars square or opposition to the second-house ruler", "tension", 1, "Within this product's selected Western convention, a close Mars square or opposition to the second-house ruler may symbolize competing urgency and resource restraint; it does not predict loss, and a conjunction or other aspect is not counted by this rule.", kind="hard_aspect_from", ruler_house=2, source="Mars", aspects=["square", "opposition"], max_orb=6, polarity="tension", source_references=["library_method"]),
    ],
    "law_government_public": [
        *_WESTERN_COMMON,
        _rule("public.jupiter", "Jupiter in study, authority or career houses", "law", 2, "Jupiter's traditional association with law, teaching and public affairs is considered within relevant houses.", kind="planet_in_houses", planets=["Jupiter"], houses=[9, 10], source_references=["ptolemy_tetrabiblos_iv", "lilly_christian_astrology_ii"]),
        _rule("public.saturn", "Saturn in authority or career houses", "administration", 2, "Saturn's traditional associations with order and responsibility are considered in vocational context.", kind="planet_in_houses", planets=["Saturn"], houses=[6, 10], source_references=["ptolemy_tetrabiblos_iv", "library_method"]),
        _rule("public.sun", "Sun in public or career houses", "authority", 1, "The Sun is considered as a traditional symbol of office and authority when connected with career houses.", kind="planet_in_houses", planets=["Sun"], houses=[10, 11], source_references=["lilly_christian_astrology_ii", "library_method"]),
        _rule("public.tension", "Jupiter in hard aspect to Saturn", "tension", 1, "This can symbolize tension between expansion and restraint in institutional roles.", kind="aspect_pair", p1="Jupiter", p2="Saturn", aspects=["square", "opposition"], max_orb=5, polarity="tension", source_references=["library_method"]),
    ],
    "education_academia": [
        *_WESTERN_COMMON,
        _rule("education.jupiter", "Jupiter in study, teaching or career houses", "learning", 2, "Jupiter is traditionally associated with higher learning and teaching in relevant contexts.", kind="planet_in_houses", planets=["Jupiter"], houses=[5, 9, 10], source_references=["ptolemy_tetrabiblos_iv", "lilly_christian_astrology_ii"]),
        _rule("education.mercury", "Mercury in communication, study or career houses", "communication", 2, "Mercury is used for communication and learned craft when linked to relevant houses.", kind="planet_in_houses", planets=["Mercury"], houses=[3, 5, 9, 10], source_references=["ptolemy_tetrabiblos_iv", "library_method"]),
        _rule("education.5th", "Fifth-house ruler in study or career houses", "teaching", 1, "The 5th-house ruler is considered as a secondary learning and instruction connection.", kind="ruler_in_houses", ruler_house=5, houses=[5, 9, 10], source_references=["lilly_christian_astrology_ii", "library_method"]),
        _rule("education.tension", "Saturn in hard aspect to Jupiter", "tension", 1, "This can symbolize friction between established structures and wider learning aims.", kind="aspect_pair", p1="Saturn", p2="Jupiter", aspects=["square", "opposition"], max_orb=5, polarity="tension", source_references=["library_method"]),
    ],
    "sports_athletics": [
        *_WESTERN_COMMON,
        _rule("sports.mars", "Mars in the first, fifth or tenth house", "action", 3, "Mars is a traditional significator of physical effort and action; relevant houses are required.", kind="planet_in_houses", planets=["Mars"], houses=[1, 5, 10], source_references=["ptolemy_tetrabiblos_iv", "lilly_profession"]),
        _rule("sports.sun", "Sun in self-expression or career houses", "visibility", 2, "The Sun is considered for vitality, public identity and expression in relevant houses.", kind="planet_in_houses", planets=["Sun"], houses=[1, 5, 10], source_references=["ptolemy_tetrabiblos_iv", "library_method"]),
        _rule("sports.ruler1", "Chart ruler in action or career houses", "initiative", 1, "The chart ruler links personal agency with action or vocation in this method.", kind="ruler_in_houses", ruler_house=1, houses=[1, 5, 10], source_references=["lilly_profession", "library_method"]),
        _rule("sports.tension", "Saturn in hard aspect to Mars", "tension", 1, "A hard contact can symbolize tension between effort and restraint; it does not assess athletic capacity.", kind="aspect_pair", p1="Saturn", p2="Mars", aspects=["square", "opposition"], max_orb=5, polarity="tension", source_references=["library_method"]),
    ],
    "public_leadership_communication": [
        *_WESTERN_COMMON,
        _rule("communication.mercury", "Mercury in communication, public or career houses", "communication", 3, "Mercury is a traditional significator of speech, exchange and information when tied to public or vocational houses.", kind="planet_in_houses", planets=["Mercury"], houses=[3, 10, 11], source_references=["ptolemy_tetrabiblos_iv", "lilly_profession"]),
        _rule("communication.sun", "Sun in public or career houses", "public_identity", 1, "The Sun is considered as a symbol of public office and visible expression.", kind="planet_in_houses", planets=["Sun"], houses=[10, 11], source_references=["lilly_christian_astrology_ii", "library_method"]),
        _rule("communication.venus", "Venus in communication or audience houses", "audience", 1, "Venus is considered secondarily for attraction and artistic expression when linked to communication or networks.", kind="planet_in_houses", planets=["Venus"], houses=[3, 5, 11], source_references=["ptolemy_tetrabiblos_iv", "library_method"]),
        _rule("communication.tension", "Saturn in hard aspect to Mercury", "tension", 1, "This can symbolize restraint or scrutiny in communication, not an inability to communicate.", kind="aspect_pair", p1="Saturn", p2="Mercury", aspects=["square", "opposition"], max_orb=5, polarity="tension", source_references=["library_method"]),
    ],
    "skilled_professions_independent_practice": [
        *_WESTERN_COMMON,
        _rule("skilled.mars", "Mars in craft, work or career houses", "craft", 2, "Mars is a traditional action significator considered with work and vocational houses.", kind="planet_in_houses", planets=["Mars"], houses=[2, 6, 10], source_references=["ptolemy_tetrabiblos_iv", "lilly_profession"]),
        _rule("skilled.saturn", "Saturn in work or career houses", "craft", 2, "Saturn is considered for sustained structure and skilled practice in work context.", kind="planet_in_houses", planets=["Saturn"], houses=[2, 6, 10], source_references=["lilly_profession", "library_method"]),
        _rule("skilled.ruler10", "Career ruler in a work or resource house", "vocation", 1, "The 10th-house ruler's placement connects profession with service or livelihood houses.", kind="ruler_in_houses", ruler_house=10, houses=[2, 6, 10], source_references=["lilly_profession", "library_method"]),
        _rule("skilled.tension", "Mars in hard aspect to Saturn", "tension", 1, "This can symbolize tension between initiative and restriction or a need to pace effort.", kind="aspect_pair", p1="Mars", p2="Saturn", aspects=["square", "opposition"], max_orb=5, polarity="tension", source_references=["library_method"]),
    ],
}

# Jyotisha rules are distinct by archetype and use house-lord/placement factors
# only. They intentionally do not consume Western major-aspect calculations.
_VEDIC_CAREER_THEMES: Dict[str, Tuple[str, List[str], List[int], Optional[int], List[int]]] = {
    "performing_arts_entertainment": ("Venus, Moon, Mercury or Sun in performance, audience or career houses", ["Venus", "Moon", "Mercury", "Sun"], [3, 5, 7, 10, 11], 5, [10, 11]),
    "creative_arts_media": ("Venus or Mercury in creative or communication houses", ["Venus", "Mercury", "Sun"], [3, 5, 10, 11], 5, [10, 11]),
    "business_entrepreneurship": ("Mercury, Mars, Sun or Saturn in initiative, partnership, career or gains houses", ["Mercury", "Mars", "Sun", "Saturn"], [2, 3, 7, 10, 11], 1, [2, 10, 11]),
    "corporate_management_leadership": ("Sun, Saturn, Jupiter, Mercury or Mars in leadership, work, opportunity or gains houses", ["Sun", "Saturn", "Jupiter", "Mercury", "Mars"], [1, 6, 9, 10, 11], 10, [1, 6, 9, 10, 11]),
    "organizational_employment": ("Saturn, Mercury or Moon in work or livelihood houses", ["Saturn", "Mercury", "Moon"], [2, 6, 10, 11], 6, [2, 6, 10, 11]),
    "technology_engineering": ("Mercury, Jupiter, Mars or Saturn in analytical, research or career houses", ["Mercury", "Jupiter", "Mars", "Saturn"], [5, 8, 9, 10], 9, [5, 8, 9, 10]),
    "science_research": ("Mercury, Jupiter, Mars or Saturn in analytical, research or career houses", ["Mercury", "Jupiter", "Mars", "Saturn"], [5, 8, 9, 10], 9, [5, 8, 9, 10]),
    "medicine_healthcare": ("Moon, Mercury or Jupiter in service or career-related houses", ["Moon", "Mercury", "Jupiter"], [6, 10, 11, 12], 6, [6, 10, 12]),
    "finance_commerce": ("Mercury, Venus or Saturn in money or career-related houses", ["Mercury", "Venus", "Saturn"], [2, 8, 10, 11], 2, [2, 10, 11]),
    "law_government_public": ("Jupiter, Saturn or Sun in study or public-career houses", ["Jupiter", "Saturn", "Sun"], [9, 10, 11], 9, [9, 10, 11]),
    "education_academia": ("Jupiter or Mercury in teaching or learning-related houses", ["Jupiter", "Mercury"], [5, 9, 10, 11], 5, [5, 9, 10]),
    "sports_athletics": ("Mars or Sun in action or public-career houses", ["Mars", "Sun"], [1, 5, 10, 11], 1, [1, 5, 10]),
    "public_leadership_communication": ("Mercury, Sun or Venus in communication or public-career houses", ["Mercury", "Sun", "Venus"], [3, 10, 11], 3, [3, 10, 11]),
    "skilled_professions_independent_practice": ("Mars or Saturn in work or livelihood-related houses", ["Mars", "Saturn"], [2, 6, 10, 11], 6, [2, 6, 10]),
}
VEDIC_RULES: Dict[str, List[Dict[str, Any]]] = {}
for _archetype, (_theme_title, _theme_planets, _theme_houses, _associated_ruler, _associated_houses) in _VEDIC_CAREER_THEMES.items():
    VEDIC_RULES[_archetype] = [
        _rule(f"jyotisha.{_archetype}.10lord", "Planet ruling the career house in a key house", "career_axis", 3, "In this Jyotisha method, the planet that rules the 10th house is considered in connection with career and public responsibility.", kind="ruler_in_houses", ruler_house=10, houses=[1, 4, 7, 10], source_references=["bphs_bhavas_grahas", "library_method"]),
        _rule(f"jyotisha.{_archetype}.theme", _theme_title, "archetype_context", 2, "This is a traditional Jyotisha link between the listed planets, chart houses and career theme. It is a symbolic association, not a prediction.", kind="planet_in_houses", planets=_theme_planets, houses=_theme_houses, source_references=["bphs_bhavas_grahas", "library_method"]),
        _rule(f"jyotisha.{_archetype}.associated_lord", "Planets ruling related houses in connected houses", "archetype_relation", 1, "This method considers where planets that rule related houses are placed for added context. It does not add uncalculated chart techniques.", kind="ruler_in_houses", ruler_house=_associated_ruler, houses=_associated_houses, source_references=["bphs_bhavas_grahas", "library_method"]),
        _house_connection_rule(f"jyotisha.{_archetype}.career_identity_1_10", "career_identity_1_10", "career_axis", 2, "jyotisha"),
    ]

_VEDIC_NODE_CAREER_RULES: Dict[str, List[Dict[str, Any]]] = {
    "performing_arts_entertainment": [
        _rule("jyotisha.performing.rahu_media", "Rahu in performance or public-reach houses", "media_context", 1, "This product's Jyotisha reference uses Rahu's unconventional and foreign-influence themes as a secondary media context when connected with houses 3, 5, 7, 10 or 11. This alone does not indicate acting ability or recognition.", kind="planet_in_houses", planets=["Rahu"], houses=[3, 5, 7, 10, 11], source_references=["bphs_bhavas_grahas", "library_method"]),
    ],
    "creative_arts_media": [
        _rule("jyotisha.creative.rahu_media", "Rahu in communication or public-reach houses", "media_context", 1, "This product's Jyotisha reference treats Rahu's unconventional and foreign-influence themes as a secondary media context when connected with communication or public houses. It does not establish creative ability or fame.", kind="planet_in_houses", planets=["Rahu"], houses=[3, 10, 11, 12], source_references=["bphs_bhavas_grahas", "library_method"]),
    ],
    "business_entrepreneurship": [
        _rule("jyotisha.business.rahu_enterprise", "Rahu in resource, initiative, partnership or career houses", "enterprise_context", 1, "This product's Jyotisha reference uses Rahu's unconventional-ambition theme as secondary context for enterprise when placed in houses 2, 3, 7, 10 or 11. It does not assess business viability.", kind="planet_in_houses", planets=["Rahu"], houses=[2, 3, 7, 10, 11], source_references=["bphs_bhavas_grahas", "library_method"]),
    ],
    "technology_engineering": [
        _rule("jyotisha.technology.rahu", "Rahu in research or technical-career houses", "innovation_context", 1, "This product's Jyotisha reference uses Rahu's unconventional-change theme as secondary context for modern technical work in houses 5, 8, 9 or 10. It does not prove technical skill.", kind="planet_in_houses", planets=["Rahu"], houses=[5, 8, 9, 10], source_references=["bphs_bhavas_grahas", "library_method"]),
        _rule("jyotisha.technology.ketu", "Ketu in research or specialization houses", "specialization_context", 1, "This product's Jyotisha reference uses Ketu's specialization and investigation themes as secondary context for technical work in houses 5, 8, 9 or 10. It does not prove expertise.", kind="planet_in_houses", planets=["Ketu"], houses=[5, 8, 9, 10], source_references=["bphs_bhavas_grahas", "library_method"]),
    ],
    "science_research": [
        _rule("jyotisha.research.rahu", "Rahu in research or technical-career houses", "innovation_context", 1, "This product's Jyotisha reference uses Rahu's unconventional-change theme as secondary context for research in houses 5, 8, 9 or 10. It does not prove research aptitude.", kind="planet_in_houses", planets=["Rahu"], houses=[5, 8, 9, 10], source_references=["bphs_bhavas_grahas", "library_method"]),
        _rule("jyotisha.research.ketu", "Ketu in research or inquiry houses", "investigation_context", 1, "This product's Jyotisha reference uses Ketu's investigation and specialization themes as secondary research context in houses 5, 8, 9 or 10. It does not prove research aptitude.", kind="planet_in_houses", planets=["Ketu"], houses=[5, 8, 9, 10], source_references=["bphs_bhavas_grahas", "library_method"]),
    ],
    "public_leadership_communication": [
        _rule("jyotisha.communication.rahu", "Rahu in communication or public-reach houses", "public_context", 1, "This product's Jyotisha reference uses Rahu's unconventional and foreign-influence themes as secondary context for communication across houses 3, 10 or 11. It does not predict popularity.", kind="planet_in_houses", planets=["Rahu"], houses=[3, 10, 11], source_references=["bphs_bhavas_grahas", "library_method"]),
    ],
    "skilled_professions_independent_practice": [
        _rule("jyotisha.skilled.ketu", "Ketu in work or specialization houses", "specialization_context", 1, "This product's Jyotisha reference uses Ketu's specialization and investigation themes as secondary context for skilled practice when connected with houses 6, 8 or 10. It does not establish expertise.", kind="planet_in_houses", planets=["Ketu"], houses=[6, 8, 10], source_references=["bphs_bhavas_grahas", "library_method"]),
    ],
}
for _archetype, _node_rules in _VEDIC_NODE_CAREER_RULES.items():
    VEDIC_RULES[_archetype].extend(_node_rules)

VEDIC_RULES["business_entrepreneurship"].append(
    _house_connection_rule("jyotisha.business_entrepreneurship.enterprise_3_7_10", "enterprise_3_7_10", "enterprise", 2, "jyotisha")
)

# These profile links are kept in the Jyotisha ruleset because the source
# profiles explicitly use the Vedic nine-graha framework. Western rules remain
# independently configured and never inherit Rahu/Ketu or Jyotisha lord rules.
_VEDIC_PROFILE_RULES: Dict[str, List[Dict[str, Any]]] = {
    "performing_arts_entertainment": [
        _rule("jyotisha.performing.communication_lord", "Third-house lord linked with performance or career houses", "communication_context", 1, "The 3rd house is included for communication and self-expression; its lord's placement is read as context, not evidence of artistic ability.", kind="ruler_in_houses", ruler_house=3, houses=[5, 7, 10, 11], source_references=["bphs_bhavas_grahas", "library_method"]),
        _rule("jyotisha.performing.public_lord", "Seventh-house lord linked with career or audience houses", "public_context", 1, "The 7th house is included for public interaction and professional exchange; this connection does not predict audience response.", kind="ruler_in_houses", ruler_house=7, houses=[3, 5, 10, 11], source_references=["bphs_bhavas_grahas", "library_method"]),
        _house_connection_rule("jyotisha.performing.creative_visibility_5_10_11", "creative_visibility_5_10_11", "creative_visibility", 1, "jyotisha"),
    ],
    "corporate_management_leadership": [
        _rule("jyotisha.leadership.authority_planets", "Authority planets in work, opportunity or career houses", "authority", 2, "The Sun, Saturn and Jupiter are considered for authority, responsibility and guidance themes; these placements do not prove management ability or rank.", kind="planet_in_houses", planets=["Sun", "Saturn", "Jupiter"], houses=[1, 6, 9, 10, 11], source_references=["bphs_bhavas_grahas", "library_method"]),
        _rule("jyotisha.leadership.executive_planets", "Mercury or Mars in work, opportunity or career houses", "execution_context", 1, "Mercury and Mars are considered as secondary decision, analysis and action themes in organizational work; they do not prove executive success.", kind="planet_in_houses", planets=["Mercury", "Mars"], houses=[1, 6, 9, 10, 11], source_references=["bphs_bhavas_grahas", "library_method"]),
        _house_connection_rule("jyotisha.leadership.employment_growth_6_10_11", "employment_growth_6_10_11", "advancement_context", 1, "jyotisha"),
        _house_connection_rule("jyotisha.leadership.dharma_karma_9_10", "dharma_karma_9_10", "authority_context", 1, "jyotisha"),
    ],
    "business_entrepreneurship": [
        _house_connection_rule("jyotisha.business_entrepreneurship.career_wealth_2_10_11", "career_wealth_2_10_11", "livelihood_context", 1, "jyotisha"),
    ],
    "organizational_employment": [
        _house_connection_rule("jyotisha.organizational_employment.employment_growth_6_10_11", "employment_growth_6_10_11", "employment_growth", 2, "jyotisha"),
    ],
    "technology_engineering": [
        _house_connection_rule("jyotisha.technology.research_application_8_9_10", "research_application_8_9_10", "specialization_context", 1, "jyotisha"),
    ],
    "science_research": [
        _house_connection_rule("jyotisha.research.research_application_8_9_10", "research_application_8_9_10", "research_context", 1, "jyotisha"),
    ],
}
for _archetype, _profile_rules in _VEDIC_PROFILE_RULES.items():
    VEDIC_RULES[_archetype].extend(_profile_rules)

_WESTERN_MODERN_ADDITIONS: Dict[str, List[Dict[str, Any]]] = {
    "performing_arts_entertainment": [
        _rule("modern.performing.neptune", "Neptune in creative or public houses", "imagination", 1, "A modern Western reading may use Neptune as a secondary symbol for imagery, imagination and screen media; it is not evidence of acting ability.", kind="planet_in_houses", planets=["Neptune"], houses=[5, 10, 11, 12], source_references=["library_method"]),
        _rule("modern.performing.uranus", "Uranus in creative or public houses", "medium_change", 1, "A modern Western reading may use Uranus as a secondary symbol for unconventional media or changes in professional form; it does not predict a transition.", kind="planet_in_houses", planets=["Uranus"], houses=[5, 10, 11], source_references=["library_method"]),
    ],
    "creative_arts_media": [
        _rule("modern.creative.neptune", "Neptune in creative, communication or public houses", "imagination", 1, "A modern Western reading may use Neptune as a secondary symbol for imagery and imaginative media work; it is not proof of talent.", kind="planet_in_houses", planets=["Neptune"], houses=[3, 5, 10, 11, 12], source_references=["library_method"]),
        _rule("modern.creative.uranus", "Uranus in communication or public houses", "innovation", 1, "A modern Western reading may use Uranus as a secondary symbol for experimentation and new media formats.", kind="planet_in_houses", planets=["Uranus"], houses=[3, 10, 11], source_references=["library_method"]),
    ],
    "technology_engineering": [
        _rule("modern.technology.uranus", "Uranus in technical or career houses", "innovation", 1, "A modern Western reading may use Uranus as a secondary symbol for technological change and experimentation.", kind="planet_in_houses", planets=["Uranus"], houses=[3, 6, 10, 11], source_references=["library_method"]),
    ],
    "science_research": [
        _rule("modern.research.uranus", "Uranus in study or research houses", "innovation", 1, "A modern Western reading may use Uranus as a secondary symbol for novel methods or unconventional inquiry.", kind="planet_in_houses", planets=["Uranus"], houses=[5, 9, 10, 11, 12], source_references=["library_method"]),
        _rule("modern.research.neptune", "Neptune in study or research houses", "imagination", 1, "A modern Western reading may use Neptune as a secondary symbol for imagination in inquiry, not a scientific aptitude claim.", kind="planet_in_houses", planets=["Neptune"], houses=[5, 9, 10, 12], source_references=["library_method"]),
    ],
    "public_leadership_communication": [
        _rule("modern.communication.neptune", "Neptune in communication or public houses", "imagery", 1, "A modern Western reading may use Neptune as a secondary symbol for imagery and mediated communication.", kind="planet_in_houses", planets=["Neptune"], houses=[3, 10, 11, 12], source_references=["library_method"]),
        _rule("modern.communication.uranus", "Uranus in communication or public houses", "innovation", 1, "A modern Western reading may use Uranus as a secondary symbol for unconventional communication formats.", kind="planet_in_houses", planets=["Uranus"], houses=[3, 10, 11], source_references=["library_method"]),
    ],
}
WESTERN_MODERN_RULES: Dict[str, List[Dict[str, Any]]] = {
    archetype: list(WESTERN_RULES[archetype]) + _WESTERN_MODERN_ADDITIONS.get(archetype, [])
    for archetype in WESTERN_RULES
}

ACHIEVEMENT_RULES: Dict[str, Dict[str, Any]] = {
    "public_recognition": {"title": "Public recognition", "rule_ids": ["career.mc_ruler", "career.ruler10", "achievement.sun_public", "achievement.jupiter_public"], "rules": [
        _rule("achievement.sun_public", "Sun in the public career axis", "visibility", 2, "Traditional solar themes of office and honor are considered when the Sun occupies the 10th or 11th house.", kind="planet_in_houses", planets=["Sun"], houses=[10, 11], source_references=["lilly_christian_astrology_ii", "library_method"]),
        _rule("achievement.jupiter_public", "Jupiter in the public career axis", "honor", 1, "Jupiter is considered in traditional readings of honor and public standing when linked to career houses.", kind="planet_in_houses", planets=["Jupiter"], houses=[10, 11], source_references=["ptolemy_tetrabiblos_iv", "library_method"]),
    ]},
    "leadership_authority": {"title": "Leadership and authority", "rules": [
        _rule("achievement.ruler10_angular", "Career ruler angular", "authority", 3, "A vocational ruler in an angle is a traditional emphasis for public responsibility.", kind="ruler_in_houses", ruler_house=10, houses=[1, 4, 7, 10], source_references=["ptolemy_tetrabiblos_iv", "lilly_profession"]),
        _rule("achievement.authority_planet", "Sun, Jupiter or Saturn angular", "authority", 2, "Traditional meanings of office, honor and responsibility are considered for angular placements.", kind="planet_in_houses", planets=["Sun", "Jupiter", "Saturn"], houses=[1, 4, 7, 10], source_references=["lilly_christian_astrology_ii", "library_method"]),
    ]},
    "professional_advancement": {"title": "Professional advancement", "rules": [
        _rule("achievement.ruler10_angular", "Career ruler angular", "advancement", 3, "A career ruler in an angle emphasizes the vocational axis in this symbolic method.", kind="ruler_in_houses", ruler_house=10, houses=[1, 4, 7, 10], source_references=["ptolemy_tetrabiblos_iv", "lilly_profession"]),
        _rule("achievement.jupiter10", "Jupiter connected with public career", "expansion", 1, "Jupiter's traditional honor and growth symbolism is considered with the 10th house.", kind="planet_in_houses", planets=["Jupiter"], houses=[10, 11], source_references=["ptolemy_tetrabiblos_iv", "library_method"]),
        _rule("achievement.saturn10", "Saturn in career house", "responsibility", 1, "Saturn in the 10th is a traditional responsibility and office theme, not a promised promotion.", kind="planet_in_houses", planets=["Saturn"], houses=[10], source_references=["lilly_christian_astrology_ii", "library_method"]),
    ]},
    "financial_growth": {"title": "Financial growth", "rules": [
        _rule("achievement.ruler2_resources", "Second-house ruler in resource or career houses", "resources", 2, "The 2nd-house ruler is considered in relation to livelihood and career; this is not a financial forecast.", kind="ruler_in_houses", ruler_house=2, houses=[2, 8, 10, 11], source_references=["lilly_christian_astrology_ii", "library_method"]),
        _rule("achievement.ruler10_resources", "Career ruler in resource houses", "livelihood", 1, "The career ruler's link with resource houses is a symbolic livelihood association, not an estimate of earnings.", kind="ruler_in_houses", ruler_house=10, houses=[2, 8, 11], source_references=["lilly_profession", "library_method"]),
    ]},
    "business_expansion": {"title": "Business expansion", "rules": [
        _rule("achievement.ruler2_business", "Second-house ruler in commercial or career houses", "resources", 2, "The 2nd-house ruler is considered for livelihood and resource themes linked with career; it does not forecast business growth.", kind="ruler_in_houses", ruler_house=2, houses=[2, 7, 8, 10, 11], source_references=["lilly_christian_astrology_ii", "library_method"]),
        _rule("achievement.ruler11_business", "Eleventh-house ruler in resource or career houses", "networks", 1, "The 11th-house ruler is a secondary symbolic association for gains and networks; no commercial result is promised.", kind="ruler_in_houses", ruler_house=11, houses=[2, 7, 10, 11], source_references=["lilly_christian_astrology_ii", "library_method"]),
        _rule("achievement.jupiter_business", "Jupiter in resource or public houses", "expansion", 1, "Jupiter's traditional growth symbolism is contextual, not a revenue estimate.", kind="planet_in_houses", planets=["Jupiter"], houses=[2, 10, 11], source_references=["ptolemy_tetrabiblos_iv", "library_method"]),
    ]},
    "commercial_success": {"title": "Commercial success", "rules": [
        _rule("achievement.commercial.rulers", "Second- and eleventh-house lords linked with career", "commercial_resources", 2, "The 2nd, 10th and 11th houses are considered together for resource, profession and gains themes. This is a symbolic comparison, not a forecast of sales, income or box-office performance.", kind="ruler_in_houses", ruler_house=2, houses=[2, 10, 11], source_references=["lilly_christian_astrology_ii", "library_method"]),
        _rule("achievement.commercial.career_ruler", "Career ruler connected with resources or gains", "commercial_career_link", 1, "A career-ruler link with the 2nd or 11th house is considered as a traditional livelihood theme, not evidence of commercial outcomes.", kind="ruler_in_houses", ruler_house=10, houses=[2, 11], source_references=["lilly_profession", "library_method"]),
    ]},
    "independent_career_development": {"title": "Independent career development", "rules": [
        _rule("achievement.ruler1_10", "Chart ruler in career or resource houses", "agency", 2, "The chart ruler links personal agency to career and resource topics in this interpretive model.", kind="ruler_in_houses", ruler_house=1, houses=[2, 10, 11], source_references=["lilly_profession", "library_method"]),
        _rule("achievement.ruler10_1", "Career ruler in the first or second house", "independence", 2, "A 10th-house ruler in the 1st or 2nd is treated as a possible personal-agency or livelihood connection.", kind="ruler_in_houses", ruler_house=10, houses=[1, 2], source_references=["library_method"]),
        _rule("achievement.mars_initiative", "Mars in the first or tenth house", "initiative", 1, "Mars is considered as a traditional action significator when placed in a personal or vocational house.", kind="planet_in_houses", planets=["Mars"], houses=[1, 10], source_references=["ptolemy_tetrabiblos_iv", "library_method"]),
    ]},
    "creative_recognition": {"title": "Creative recognition", "rules": [
        _rule("achievement.ruler5_10", "Fifth-house ruler in career or audience houses", "creative_visibility", 2, "This library links the 5th-house creative context with public career houses as a traditional symbolic correspondence.", kind="ruler_in_houses", ruler_house=5, houses=[10, 11], source_references=["lilly_christian_astrology_ii", "library_method"]),
        _rule("achievement.venus_public", "Venus in creative or public houses", "artistic_visibility", 2, "Venus is a traditional artistic significator considered with creative and public houses.", kind="planet_in_houses", planets=["Venus"], houses=[5, 10, 11], source_references=["ptolemy_tetrabiblos_iv", "lilly_profession"]),
        _rule("achievement.sun_creative", "Sun in creative or public career houses", "visibility", 1, "The Sun is considered as a traditional symbol of public expression and office when connected with creative or career houses.", kind="planet_in_houses", planets=["Sun"], houses=[5, 10, 11], source_references=["lilly_christian_astrology_ii", "library_method"]),
    ]},
    "international_expansion": {"title": "International professional expansion", "rules": [
        _rule("achievement.ruler9_10", "Ninth-house ruler in career or network houses", "international", 2, "The 9th house is used for wider travel and learning contexts linked to career; it does not predict relocation.", kind="ruler_in_houses", ruler_house=9, houses=[9, 10, 11, 12], source_references=["lilly_christian_astrology_ii", "library_method"]),
        _rule("achievement.jupiter9", "Jupiter in study or career houses", "expansion", 1, "Jupiter is traditionally associated with wider learning and foreign contexts in some delineations.", kind="planet_in_houses", planets=["Jupiter"], houses=[9, 10, 11], source_references=["ptolemy_tetrabiblos_iv", "library_method"]),
    ]},
    "career_stability": {"title": "Career stability", "rules": [
        _rule("achievement.saturn_career", "Saturn in work or career houses", "structure", 2, "Saturn is treated as a symbolic marker of order and sustained responsibility, not guaranteed security.", kind="planet_in_houses", planets=["Saturn"], houses=[2, 6, 10], source_references=["lilly_profession", "library_method"]),
        _rule("achievement.ruler10_stable", "Career ruler in a work or resource house", "continuity", 1, "Career and livelihood ruler placement is considered for symbolic continuity themes.", kind="ruler_in_houses", ruler_house=10, houses=[2, 6, 10], source_references=["library_method"]),
    ]},
    "major_professional_transition": {"title": "Major professional transition", "rules": [
        _rule("achievement.ruler10_change", "Career ruler in a change, learning or network house", "transition", 2, "This is a limited house-based symbolic association for reorientation; it does not forecast a change event.", kind="ruler_in_houses", ruler_house=10, houses=[3, 8, 9, 11, 12], source_references=["library_method"]),
        _rule("achievement.ruler1_10", "Chart ruler in career or resource houses", "agency", 1, "The chart ruler's vocational connection can frame personal participation in a stated transition.", kind="ruler_in_houses", ruler_house=1, houses=[2, 9, 10, 11], source_references=["lilly_profession", "library_method"]),
    ]},
    "exceptional_career_achievement": {"title": "Exceptional career achievement", "rules": [
        _rule("achievement.ruler10_angular", "Career ruler angular", "prominence", 2, "Angular emphasis is considered for visibility and responsibility in traditional practice; it does not establish exceptional success.", kind="ruler_in_houses", ruler_house=10, houses=[1, 4, 7, 10], source_references=["ptolemy_tetrabiblos_iv", "library_method"]),
        _rule("achievement.sun_public", "Sun in public career houses", "prominence", 1, "Solar office symbolism is considered as one possible prominence theme, not a fame prediction.", kind="planet_in_houses", planets=["Sun"], houses=[10, 11], source_references=["lilly_christian_astrology_ii", "library_method"]),
        _rule("achievement.jupiter_public", "Jupiter in public career houses", "honor", 1, "Jupiter's traditional association with honor is considered only as one symbolic factor.", kind="planet_in_houses", planets=["Jupiter"], houses=[10, 11], source_references=["ptolemy_tetrabiblos_iv", "library_method"]),
    ]},
    "employment": {"title": "Securing employment", "rules": [
        _rule("achievement.ruler10_work", "Career ruler in work, livelihood or public houses", "employment", 2, "The 10th-house ruler is considered with service and livelihood houses; it cannot indicate whether an employer will hire someone.", kind="ruler_in_houses", ruler_house=10, houses=[2, 6, 10, 11], source_references=["lilly_profession", "library_method"]),
        _rule("achievement.ruler6_work", "Sixth-house ruler in work or career houses", "work", 1, "The 6th house is used for service and employment context, not a job-offer prediction.", kind="ruler_in_houses", ruler_house=6, houses=[6, 10, 11], source_references=["lilly_christian_astrology_ii", "library_method"]),
    ]},
    "career_recovery": {"title": "Career recovery", "rules": [
        _rule("achievement.ruler10_recovery", "Career ruler in work, resource or reorientation houses", "transition", 2, "The career ruler's relation to livelihood and reorientation topics is considered as a reflection theme, not a recovery prediction.", kind="ruler_in_houses", ruler_house=10, houses=[2, 6, 9, 10, 11, 12], source_references=["library_method"]),
        _rule("achievement.saturn_career", "Saturn in work or career houses", "structure", 1, "Saturn's structural symbolism can frame continuity and limits without predicting recovery.", kind="planet_in_houses", planets=["Saturn"], houses=[2, 6, 10], source_references=["lilly_profession", "library_method"]),
    ]},
}

_WESTERN_ACHIEVEMENT_HOUSE_COMBINATIONS = {
    "public_recognition": ["dharma_karma_9_10", "creative_visibility_5_10_11"],
    "leadership_authority": ["dharma_karma_9_10"],
    "professional_advancement": ["employment_growth_6_10_11", "dharma_karma_9_10"],
    "financial_growth": ["career_wealth_2_10_11"],
    "commercial_success": ["career_wealth_2_10_11"],
    "business_expansion": ["career_wealth_2_10_11", "enterprise_3_7_10"],
    "independent_career_development": ["enterprise_3_7_10"],
    "creative_recognition": ["creative_visibility_5_10_11"],
    "employment": ["employment_growth_6_10_11"],
}
for _achievement_id, _combination_ids in _WESTERN_ACHIEVEMENT_HOUSE_COMBINATIONS.items():
    for _combination_id in _combination_ids:
        ACHIEVEMENT_RULES[_achievement_id]["rules"].append(
            _house_connection_rule(
                f"achievement.house_combo.{_combination_id}",
                _combination_id,
                "house_combination",
                2,
                "western",
            )
        )

_VEDIC_ACHIEVEMENT_THEMES: Dict[str, Tuple[List[str], List[int], int, List[int], str]] = {
    "public_recognition": (["Sun", "Jupiter"], [10, 11], 10, [10, 11], "Public visibility and professional standing"),
    "leadership_authority": (["Sun", "Saturn", "Jupiter"], [1, 4, 7, 10], 10, [1, 4, 7, 10], "Authority and responsibility"),
    "professional_advancement": (["Jupiter", "Saturn"], [10, 11], 10, [1, 4, 7, 10, 11], "Professional advancement"),
    "financial_growth": (["Mercury", "Venus", "Jupiter"], [2, 8, 10, 11], 2, [2, 10, 11], "Livelihood and resource development"),
    "business_expansion": (["Mercury", "Venus", "Jupiter"], [2, 7, 10, 11], 11, [2, 7, 10, 11], "Business resources and networks"),
    "commercial_success": (["Mercury", "Venus", "Jupiter"], [2, 10, 11], 2, [2, 10, 11], "Commercial resources and professional gains"),
    "independent_career_development": (["Mars", "Sun"], [1, 2, 10, 11], 1, [1, 2, 10, 11], "Personal agency and independent work"),
    "creative_recognition": (["Venus", "Sun", "Moon"], [5, 10, 11], 5, [10, 11], "Creative expression and public recognition"),
    "international_expansion": (["Jupiter", "Mercury"], [9, 10, 11, 12], 9, [9, 10, 11, 12], "Wider professional environments"),
    "career_stability": (["Saturn", "Jupiter"], [2, 6, 10], 10, [2, 6, 10], "Continuity and professional structure"),
    "major_professional_transition": (["Mars", "Mercury"], [3, 8, 9, 10, 11, 12], 10, [3, 8, 9, 11, 12], "Reorientation and professional transition"),
    "exceptional_career_achievement": (["Sun", "Jupiter", "Saturn"], [1, 10, 11], 10, [1, 4, 7, 10, 11], "Prominence and responsibility"),
    "employment": (["Saturn", "Mercury"], [2, 6, 10, 11], 6, [6, 10, 11], "Service and employment context"),
    "career_recovery": (["Saturn", "Jupiter"], [2, 6, 9, 10, 11], 10, [2, 6, 9, 10, 11], "Continuity and reorientation"),
}
VEDIC_ACHIEVEMENT_RULES: Dict[str, Dict[str, Any]] = {}
for _achievement, (_planets, _houses, _lord_house, _lord_houses, _title) in _VEDIC_ACHIEVEMENT_THEMES.items():
    VEDIC_ACHIEVEMENT_RULES[_achievement] = {
        "title": ACHIEVEMENT_ARCHETYPES[_achievement]["title"],
        "rules": [
            _rule(f"jyotisha.achievement.{_achievement}.lord", f"Tenth-house lord and {_title.casefold()}", "achievement_axis", 3, "The 10th-house lord is interpreted within this Jyotisha achievement context; this is symbolic correspondence, not an outcome prediction.", kind="ruler_in_houses", ruler_house=10, houses=_lord_houses, source_references=["bphs_bhavas_grahas", "library_method"]),
            _rule(f"jyotisha.achievement.{_achievement}.planet", _title, "achievement_context", 2, "The listed planets and houses are traditional symbols linked with this goal in Jyotisha. They are not proof of future success.", kind="planet_in_houses", planets=_planets, houses=_houses, source_references=["bphs_bhavas_grahas", "library_method"]),
            _rule(f"jyotisha.achievement.{_achievement}.related_lord", "Achievement-related house lord", "achievement_relation", 1, "A related house-lord placement adds context; this rule set does not use Western aspect or dignity rules.", kind="ruler_in_houses", ruler_house=_lord_house, houses=_lord_houses, source_references=["bphs_bhavas_grahas", "library_method"]),
        ],
    }

_VEDIC_NODE_ACHIEVEMENT_RULES: Dict[str, List[Dict[str, Any]]] = {
    "public_recognition": [
        _rule("jyotisha.achievement.public_recognition.rahu", "Rahu in public career houses", "visibility_context", 1, "This product's Jyotisha reference uses Rahu's unconventional-visibility theme as secondary context when placed in houses 10 or 11. It does not predict fame or public acclaim.", kind="planet_in_houses", planets=["Rahu"], houses=[10, 11], source_references=["bphs_bhavas_grahas", "library_method"]),
    ],
    "creative_recognition": [
        _rule("jyotisha.achievement.creative_recognition.rahu", "Rahu in creative or public career houses", "visibility_context", 1, "This product's Jyotisha reference uses Rahu's unconventional-visibility theme as secondary context when connected with houses 5, 10 or 11. It does not predict fame or creative success.", kind="planet_in_houses", planets=["Rahu"], houses=[5, 10, 11], source_references=["bphs_bhavas_grahas", "library_method"]),
    ],
    "international_expansion": [
        _rule("jyotisha.achievement.international_expansion.rahu", "Rahu in wider-reach or international houses", "international_context", 1, "This product's Jyotisha reference uses Rahu's foreign-influence theme as secondary context when connected with houses 9, 11 or 12. It does not predict relocation or international work.", kind="planet_in_houses", planets=["Rahu"], houses=[9, 11, 12], source_references=["bphs_bhavas_grahas", "library_method"]),
    ],
    "major_professional_transition": [
        _rule("jyotisha.achievement.transition.ketu", "Ketu in inquiry or reorientation houses", "transition_context", 1, "This product's Jyotisha reference uses Ketu's detachment and investigation themes as secondary context for a stated professional transition when connected with houses 8, 9 or 12. It does not predict a change event.", kind="planet_in_houses", planets=["Ketu"], houses=[8, 9, 12], source_references=["bphs_bhavas_grahas", "library_method"]),
    ],
}
for _achievement_id, _node_rules in _VEDIC_NODE_ACHIEVEMENT_RULES.items():
    VEDIC_ACHIEVEMENT_RULES[_achievement_id]["rules"].extend(_node_rules)

_VEDIC_ACHIEVEMENT_HOUSE_COMBINATIONS = {
    "public_recognition": ["dharma_karma_9_10", "creative_visibility_5_10_11"],
    "leadership_authority": ["dharma_karma_9_10"],
    "professional_advancement": ["employment_growth_6_10_11", "dharma_karma_9_10"],
    "financial_growth": ["career_wealth_2_10_11"],
    "commercial_success": ["career_wealth_2_10_11"],
    "business_expansion": ["career_wealth_2_10_11", "enterprise_3_7_10"],
    "independent_career_development": ["enterprise_3_7_10"],
    "creative_recognition": ["creative_visibility_5_10_11"],
    "employment": ["employment_growth_6_10_11"],
}
for _achievement_id, _combination_ids in _VEDIC_ACHIEVEMENT_HOUSE_COMBINATIONS.items():
    for _combination_id in _combination_ids:
        VEDIC_ACHIEVEMENT_RULES[_achievement_id]["rules"].append(
            _house_connection_rule(
                f"jyotisha.achievement.house_combo.{_combination_id}",
                _combination_id,
                "house_combination",
                2,
                "jyotisha",
            )
        )

WESTERN_MODERN_ACHIEVEMENT_RULES: Dict[str, Dict[str, Any]] = {
    archetype: {**config, "rules": list(config["rules"])}
    for archetype, config in ACHIEVEMENT_RULES.items()
}
WESTERN_MODERN_ACHIEVEMENT_RULES["public_recognition"]["rules"].append(
    _rule("modern.achievement.neptune_recognition", "Neptune in creative or public houses", "imagery", 1, "A modern Western reading may use Neptune as a secondary symbol for image and mediated visibility; it does not predict fame.", kind="planet_in_houses", planets=["Neptune"], houses=[5, 10, 11, 12], source_references=["library_method"])
)
WESTERN_MODERN_ACHIEVEMENT_RULES["creative_recognition"]["rules"].extend([
    _rule("modern.achievement.neptune_creative", "Neptune in creative or public houses", "imagination", 1, "A modern Western reading may use Neptune as a secondary symbol for imaginative media and imagery; it does not predict acclaim.", kind="planet_in_houses", planets=["Neptune"], houses=[5, 10, 11, 12], source_references=["library_method"]),
    _rule("modern.achievement.uranus_creative", "Uranus in creative or public houses", "innovation", 1, "A modern Western reading may use Uranus as a secondary symbol for unconventional creative expression.", kind="planet_in_houses", planets=["Uranus"], houses=[5, 10, 11], source_references=["library_method"]),
])
WESTERN_MODERN_ACHIEVEMENT_RULES["major_professional_transition"]["rules"].append(
    _rule("modern.achievement.uranus_transition", "Uranus in personal or career houses", "change", 1, "A modern Western reading may use Uranus as a secondary symbol for change or experimentation; it does not predict a transition event.", kind="planet_in_houses", planets=["Uranus"], houses=[1, 10, 11], source_references=["library_method"])
)

def _signature_catalog(
    rule_map: Dict[str, List[Dict[str, Any]]],
    archetypes: Dict[str, Dict[str, Any]],
    methodological_tradition: str,
    dignity_rules_enabled: bool = False,
) -> Dict[str, Dict[str, Any]]:
    """Expose the rule tables as a documented, versionable library catalog."""
    catalog = {}
    for archetype_id, rules in rule_map.items():
        source_ids = list(dict.fromkeys(
            source_id
            for rule in rules
            for source_id in rule.get("source_references") or ["library_method"]
        ))
        houses = sorted({
            int(house)
            for rule in rules
            for house in (
                list(rule.get("houses", []))
                + list(rule.get("house_lord_houses", []))
                + ([rule.get("ruler_house")] if rule.get("ruler_house") is not None else [])
            )
            if isinstance(house, int)
        })
        planets = list(dict.fromkeys(
            planet
            for rule in rules
            for planet in ([rule.get("source")] + list(rule.get("targets") or []) + list(rule.get("planets") or []) + [rule.get("p1"), rule.get("p2")])
            if planet
        ))
        rulers = sorted({
            int(rule["ruler_house"])
            for rule in rules
            if rule.get("ruler_house") is not None
        } | {
            int(house)
            for rule in rules
            for house in rule.get("house_lord_houses", [])
            if isinstance(house, int)
        })
        catalog[archetype_id] = {
            "archetype_id": archetype_id,
            "title": archetypes.get(archetype_id, {}).get("title", archetype_id),
            "methodological_tradition": methodological_tradition,
            "traditional_rationale": (
                "A curated set of distinct symbolic associations for this broad career archetype. "
                "Individual rules cite the historical convention or product editorial mapping they use."
            ),
            "relevant_houses": houses,
            "relevant_planets": planets,
            "relevant_house_rulers": rulers,
            "relevant_aspects": [
                {
                    "rule_id": rule["id"],
                    "types": list(rule.get("aspects") or []),
                    "max_orb_degrees": rule.get("max_orb"),
                }
                for rule in rules if rule.get("kind") in {"hard_aspect_from", "aspect_pair", "aspect_to_ruler", "hard_aspect_to_ruler"}
            ],
            "primary_indicators": [rule for rule in rules if rule["priority"] == "primary" and rule.get("polarity", "support") == "support"],
            "secondary_indicators": [rule for rule in rules if rule["priority"] == "secondary" and rule.get("polarity", "support") == "support"],
            "contextual_indicators": [rule for rule in rules if rule["priority"] == "contextual" and rule.get("polarity", "support") == "support"],
            "interpretive_tensions": [rule for rule in rules if rule.get("polarity") == "tension"],
            "alternative_expressions": [
                {"rule_id": rule["id"], "text": rule["alternative_expression"]}
                for rule in rules if rule.get("alternative_expression")
            ],
            "dignity_rules_enabled": dignity_rules_enabled,
            "dignity_rubric_version": "western-sign-dignity-credit-1.0.0" if dignity_rules_enabled else None,
            "source_reference_ids": source_ids,
            "rules": rules,
        }
    return catalog


def _achievement_catalog(
    rule_map: Dict[str, Dict[str, Any]], methodological_tradition: str,
    dignity_rules_enabled: bool = False,
) -> Dict[str, Dict[str, Any]]:
    catalog = {}
    for archetype_id, config in rule_map.items():
        rules = config.get("rules") or []
        catalog[archetype_id] = {
            "archetype_id": archetype_id,
            "title": config.get("title") or ACHIEVEMENT_ARCHETYPES.get(archetype_id, {}).get("title", archetype_id),
            "methodological_tradition": methodological_tradition,
            "traditional_rationale": "A separate, curated achievement-signature set; it does not measure the probability of real-world success.",
            "relevant_houses": sorted({
                house for rule in rules
                for house in (
                    list(rule.get("houses", []))
                    + list(rule.get("house_lord_houses", []))
                    + ([rule.get("ruler_house")] if rule.get("ruler_house") is not None else [])
                )
                if isinstance(house, int)
            }),
            "relevant_planets": list(dict.fromkeys(planet for rule in rules for planet in (list(rule.get("planets") or []) + [rule.get("source"), rule.get("p1"), rule.get("p2")]) if planet)),
            "relevant_house_rulers": sorted(
                {int(rule["ruler_house"]) for rule in rules if rule.get("ruler_house") is not None}
                | {
                    int(house)
                    for rule in rules
                    for house in rule.get("house_lord_houses", [])
                    if isinstance(house, int)
                }
            ),
            "relevant_aspects": [
                {"rule_id": rule["id"], "types": list(rule.get("aspects") or []), "max_orb_degrees": rule.get("max_orb")}
                for rule in rules if rule.get("kind") in {"hard_aspect_from", "aspect_pair", "aspect_to_ruler", "hard_aspect_to_ruler"}
            ],
            "primary_indicators": [rule for rule in rules if rule["priority"] == "primary" and rule.get("polarity", "support") == "support"],
            "secondary_indicators": [rule for rule in rules if rule["priority"] == "secondary" and rule.get("polarity", "support") == "support"],
            "contextual_indicators": [rule for rule in rules if rule["priority"] == "contextual" and rule.get("polarity", "support") == "support"],
            "interpretive_tensions": [rule for rule in rules if rule.get("polarity") == "tension"],
            "alternative_expressions": [
                {"rule_id": rule["id"], "text": rule["alternative_expression"]}
                for rule in rules if rule.get("alternative_expression")
            ],
            "dignity_rules_enabled": dignity_rules_enabled,
            "dignity_rubric_version": "western-sign-dignity-credit-1.0.0" if dignity_rules_enabled else None,
            "source_reference_ids": list(dict.fromkeys(source for rule in rules for source in rule.get("source_references") or ["library_method"])),
            "rules": rules,
        }
    return catalog


CAREER_SIGNATURE_LIBRARY: Dict[str, Any] = {
    "version": SIGNATURE_VERSION,
    "career_house_framework": CAREER_HOUSE_FRAMEWORK,
    "career_planet_framework": CAREER_PLANET_FRAMEWORK,
    "divisional_chart_framework": {
        "version": "jyotisha-career-varga-rules-1.0.0",
        "chart_calculation_version": DIVISIONAL_CHART_VERSION,
        "tradition": "Jyotisha sidereal only",
        "charts": ["D1 Rashi", "D9 Navamsa", "D10 Dashamsa"],
        "d9_indicators": [
            "Condition and dignity of the D1 10th-house ruler in D9, when calculated.",
        ],
        "d10_indicators": [
            "D10 Ascendant, 10th house and 10th-house ruler.",
            "D10 10th-house ruler and D1 10th-house ruler in D10 kendra/trikona houses.",
            "D10 Ascendant ruler placed in the D10 10th house.",
        ],
        "scoring_policy": "D9/D10 factors are shown as a separate career-foundation cross-check. They do not inflate or replace profession-specific D1 alignment categories.",
        "source_reference_ids": ["bphs_shodashavarga_ch6", "bphs_planetary_sign_conditions_ch3", "library_method"],
    },
    "archetypes": CAREER_ARCHETYPES,
    "career_expression_guidance": CAREER_EXPRESSION_GUIDANCE,
    "achievement_archetypes": ACHIEVEMENT_ARCHETYPES,
    "source_references": SOURCE_REFERENCES,
    "matching_rubric": {
        "primary_weight": 3,
        "secondary_weight": 2,
        "contextual_weight": 1,
        "exact_indicator_credit": 1.0,
        "wider_orb_indicator_credit": 0.55,
        "wider_orb_range_degrees": [3, 6],
        "western_traditional_sign_dignity": {
            "version": "western-sign-dignity-credit-1.0.0",
            "applies_to": "directly evidenced supportive rules in Western tropical traditional and modern method sets",
            "exaltation_and_domicile_multiplier": 1.10,
            "detriment_and_fall_multiplier": 0.90,
            "neutral_multiplier": 1.0,
            "scope": "Adjusts the weighted credit of an existing supportive rule only. It cannot create a match, affect Jyotisha rules, or add a standalone factor.",
        },
        "thresholds": {
            "strong_symbolic_alignment": "support ratio >= 0.70, at least two matched rules including a primary, at least two distinct calculated planetary factors, at least two rule families, and an archetype-specific support match",
            "moderate_symbolic_alignment": "support ratio >= 0.38, at least two matched or partial archetype-specific rules, and at least two distinct calculated planetary factors",
            "mixed_indications": "support and tension ratios >= 0.30, differing by no more than 0.22",
            "limited_conventional_support": "applicable factors exist but other thresholds are not met",
            "insufficient_data": "no applicable factors, no supported goal archetype, or required chart data unavailable",
        },
        "display_policy": "Never display ratios or weights as a probability or measure of real-world career success.",
    },
    "timing_methods": {
        "western_tropical_traditional": {
            "technique": "transits",
            "chart_system": "western",
            "zodiac": "tropical",
            "transit_bodies": ["Jupiter", "Saturn"],
            "aspect_types": ["conjunction", "sextile", "square", "trine", "opposition"],
            "maximum_orb_degrees": 1.0,
            "sampling_step_days": 1,
            "supported_horizons_months": [6, 12, 24, 36],
            "natal_target_policy": "Only calculated planets and angles referenced by the selected profession or achievement signature rules.",
            "interpretation_limit": "Sampled symbolic contacts; no career event or outcome is predicted.",
            "source_reference_ids": ["library_method"],
        },
        "western_tropical_modern": {
            "technique": "transits",
            "chart_system": "western",
            "zodiac": "tropical",
            "transit_bodies": ["Jupiter", "Saturn", "Uranus", "Neptune", "Pluto"],
            "aspect_types": ["conjunction", "sextile", "square", "trine", "opposition"],
            "maximum_orb_degrees": 1.0,
            "sampling_step_days": 1,
            "supported_horizons_months": [6, 12, 24, 36],
            "natal_target_policy": "Only calculated planets and angles referenced by the selected profession or achievement signature rules.",
            "interpretation_limit": "Sampled symbolic contacts; no career event or outcome is predicted.",
            "source_reference_ids": ["library_method"],
        },
        "jyotisha_sidereal_traditional": {
            "technique": "vimshottari_dasha",
            "chart_system": "vedic",
            "zodiac": "sidereal",
            "enabled_by": "include_dasha",
            "requires_known_birth_time": True,
            "natal_target_policy": "A calculated period lord must link to an evaluated profession or achievement rule.",
            "source_reference_ids": ["bphs_bhavas_grahas", "library_method"],
        },
    },
    "methods": {
        "western_tropical_traditional": {
            "chart_system": "western",
            "zodiac": "tropical",
            "rule_library": WESTERN_RULES,
            "achievement_rule_library": ACHIEVEMENT_RULES,
            "profession_signatures": _signature_catalog(WESTERN_RULES, CAREER_ARCHETYPES, "Western tropical, traditional rulership", True),
            "achievement_signatures": _achievement_catalog(ACHIEVEMENT_RULES, "Western tropical, traditional rulership", True),
            "aspect_method": "Only supplied calculated major aspects and their recorded orbs; max-orb limits are defined per rule.",
            "dignity_rules_enabled": True,
            "dignity_rubric_version": "western-sign-dignity-credit-1.0.0",
        },
        "western_tropical_modern": {
            "chart_system": "western",
            "zodiac": "tropical",
            "rule_library": WESTERN_MODERN_RULES,
            "achievement_rule_library": WESTERN_MODERN_ACHIEVEMENT_RULES,
            "profession_signatures": _signature_catalog(WESTERN_MODERN_RULES, CAREER_ARCHETYPES, "Western tropical, modern symbolic layer", True),
            "achievement_signatures": _achievement_catalog(WESTERN_MODERN_ACHIEVEMENT_RULES, "Western tropical, modern symbolic layer", True),
            "aspect_method": "Only supplied calculated major aspects and their recorded orbs; modern outer-planet house factors are used only when explicitly selected.",
            "dignity_rules_enabled": True,
            "dignity_rubric_version": "western-sign-dignity-credit-1.0.0",
        },
        "jyotisha_sidereal_traditional": {
            "chart_system": "vedic",
            "zodiac": "sidereal",
            "rule_library": VEDIC_RULES,
            "achievement_rule_library": VEDIC_ACHIEVEMENT_RULES,
            "profession_signatures": _signature_catalog(VEDIC_RULES, CAREER_ARCHETYPES, "Jyotisha / Vedic sidereal"),
            "achievement_signatures": _achievement_catalog(VEDIC_ACHIEVEMENT_RULES, "Jyotisha / Vedic sidereal"),
            "aspect_method": "No aspect rules currently enabled; Western major-aspect calculations are not reused.",
            "dignity_rules_enabled": False,
        },
    },
}


def _name(value: Any) -> str:
    normalized = re.sub(r"[^a-z]", "", str(value or "").casefold())
    # Rahu is calculated by the ephemeris as TrueNode; Ketu is supplied by the
    # existing nodes() helper as the opposite point. Keep both names usable by
    # the Vedic reference rules without duplicating planetary calculations.
    return {"rahu": "truenode", "meannode": "truenode", "northnode": "truenode", "ketu": "ketu", "southnode": "ketu"}.get(normalized, normalized)


def _house_number(value: Any) -> Optional[int]:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return int(number) if isfinite(number) and number.is_integer() and 1 <= number <= 12 else None


def _chart_facts(profile: Dict[str, Any], chart: Dict[str, Any]) -> Tuple[Dict[str, Dict[str, Any]], Dict[int, Dict[str, Any]], Dict[str, Any]]:
    bodies = {_name(item.get("name")): dict(item) for item in chart.get("bodies") or [] if isinstance(item, dict) and item.get("name")}
    for raw_name, position in (profile.get("career_planet_positions") or {}).items():
        if not isinstance(position, dict):
            continue
        canonical_name = _name(raw_name)
        if canonical_name:
            existing = bodies.get(canonical_name) or {}
            bodies[canonical_name] = {
                **position, **{key: value for key, value in existing.items() if value is not None},
                "name": existing.get("name") or position.get("name") or raw_name,
            }
    for position in bodies.values():
        longitude = _longitude(position)
        if longitude is not None:
            position["sign"] = SIGN_NAMES[int(longitude // 30.0)]
        position["house"] = _house_number(position.get("house"))
    houses = {int(item.get("num")): item for item in chart.get("houses") or [] if isinstance(item, dict) and str(item.get("num", "")).isdigit() and int(item.get("num")) in range(1, 13)}
    career_rulers: Dict[str, Any] = {}
    legacy_keys = {
        1: "first_house", 2: "second_house", 5: "fifth_house", 6: "sixth_house",
        7: "seventh_house", 9: "ninth_house", 10: "tenth_house", 11: "eleventh_house",
        12: "twelfth_house",
    }
    career_houses = profile.get("career_houses") or {}
    for number in range(1, 13):
        section = career_houses.get(str(number)) or career_houses.get(number) or profile.get(legacy_keys.get(number, "")) or {}
        ruler = section.get("ruler") if isinstance(section, dict) else None
        if profile.get("house_data_available") and isinstance(ruler, dict) and ruler.get("name"):
            placement = bodies.get(_name(ruler["name"])) or {}
            career_rulers[str(number)] = {
                **ruler,
                "sign": placement.get("sign") or ruler.get("sign"),
                "house": _house_number(placement.get("house")) or _house_number(ruler.get("house")),
            }
    return bodies, houses, career_rulers


def _career_house_context(profile: Dict[str, Any], chart: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Pair calculated house data with the product's documented career relevance labels."""
    career_houses = profile.get("career_houses") or {}
    legacy_keys = {
        1: "first_house", 2: "second_house", 5: "fifth_house", 6: "sixth_house",
        7: "seventh_house", 9: "ninth_house", 10: "tenth_house", 11: "eleventh_house",
        12: "twelfth_house",
    }
    occupants_by_house: Dict[int, List[str]] = {number: [] for number in range(1, 13)}
    house_records = {
        int(item.get("num")): item
        for item in chart.get("houses") or []
        if isinstance(item, dict)
        and str(item.get("num", "")).isdigit()
        and int(item.get("num")) in range(1, 13)
    }
    if profile.get("house_data_available"):
        for body in chart.get("bodies") or []:
            if isinstance(body, dict) and isinstance(body.get("house"), int) and body["house"] in occupants_by_house:
                if body.get("name"):
                    occupants_by_house[body["house"]].append(str(body["name"]))

    context = []
    for number, definition in CAREER_HOUSE_FRAMEWORK["houses"].items():
        section = career_houses.get(str(number)) or career_houses.get(number) or profile.get(legacy_keys.get(number, "")) or {}
        ruler = section.get("ruler") if isinstance(section, dict) else None
        sign = section.get("sign") if isinstance(section, dict) else None
        house_record = house_records.get(number) or {}
        cusp_longitude = house_record.get("cusp_lon")
        try:
            cusp_longitude = float(cusp_longitude) if cusp_longitude is not None else None
            if cusp_longitude is not None and not isfinite(cusp_longitude):
                cusp_longitude = None
        except (TypeError, ValueError, OverflowError):
            cusp_longitude = None
        available = bool(profile.get("house_data_available") and (sign or ruler))
        if not available:
            sign, ruler = None, None
        references = []
        if available:
            references.append(f"house:{number}")
        if available and cusp_longitude is not None:
            references.append(f"house:{number}:cusp:{cusp_longitude:.4f}")
        if ruler and ruler.get("name"):
            references.append(f"ruler:{number}")
        references.extend(f"planet:{_name(name)}" for name in occupants_by_house[number])
        context.append({
            "house": number,
            "priority": definition["priority"],
            "career_significance": definition["career_significance"],
            "available": available,
            "sign": sign,
            "cusp_longitude": cusp_longitude if available else None,
            "cusp_degree_in_sign": round(cusp_longitude % 30.0, 4) if available and cusp_longitude is not None else None,
            "ruler": ruler,
            "occupants": occupants_by_house[number],
            "calculation_references": references,
        })
    return context


def _longitude(body: Dict[str, Any]) -> Optional[float]:
    if body.get("calculation_status") == "unavailable":
        return None
    for key in ("lon", "longitude"):
        try:
            value = float(body.get(key))
        except (TypeError, ValueError, OverflowError):
            continue
        if isfinite(value):
            return value % 360.0
    return None


def _body_sign_index(body: Dict[str, Any]) -> Optional[int]:
    longitude = _longitude(body)
    if longitude is not None:
        return int(longitude // 30.0) % 12
    sign = str(body.get("sign") or "")
    return SIGN_NAMES.index(sign) if sign in SIGN_NAMES else None


def _angular_separation(first: float, second: float) -> float:
    return abs((first - second + 180.0) % 360.0 - 180.0)


def _nakshatra_context(longitude: Optional[float], system: str) -> Optional[Dict[str, Any]]:
    if system != "vedic" or longitude is None:
        return None
    details = nakshatra_from_lon_sidereal(longitude)
    name = details.get("name")
    try:
        nakshatra_index = NAKSHATRAS.index(name)
    except ValueError:
        return None
    return {
        "name": name,
        "pada": details.get("pada"),
        "ruler": DASHA_ORDER[nakshatra_index % len(DASHA_ORDER)],
        "calculation_reference": f"nakshatra:{longitude:.4f}",
        "method": "Existing sidereal 27-Nakshatra calculation; pada is one of four equal subdivisions.",
    }


_VEDIC_CLASSICAL_PLANETS = {"sun", "moon", "mars", "mercury", "jupiter", "venus", "saturn"}
_VEDIC_EXALTATION = {
    "sun": ("Aries", 10.0), "moon": ("Taurus", 3.0),
    "mars": ("Capricorn", 28.0), "mercury": ("Virgo", 15.0),
    "jupiter": ("Cancer", 5.0), "venus": ("Pisces", 27.0),
    "saturn": ("Libra", 20.0),
}
_VEDIC_MOOLATRIKONA = {
    "sun": ("Leo", 0.0, 20.0), "moon": ("Taurus", 3.0, 30.0),
    "mars": ("Aries", 0.0, 12.0), "mercury": ("Virgo", 15.0, 20.0),
    "jupiter": ("Sagittarius", 0.0, 10.0), "venus": ("Libra", 0.0, 15.0),
    "saturn": ("Aquarius", 0.0, 20.0),
}


def _vedic_natural_relationship(source_planet: str, target_planet: str) -> str:
    """Return BPHS chapter 3 natural friendship based on Moolatrikona lords."""
    source_key, target_key = _name(source_planet), _name(target_planet)
    if source_key not in _VEDIC_CLASSICAL_PLANETS or target_key not in _VEDIC_CLASSICAL_PLANETS:
        return "not_configured_for_nodes_or_nonclassical_planets"
    if source_key == target_key:
        return "same_planet"
    moola = _VEDIC_MOOLATRIKONA[source_key][0]
    moola_index = SIGN_NAMES.index(moola)
    friendly_house_signs = {(moola_index + offset) % 12 for offset in (1, 3, 4, 7, 8, 11)}
    enemy_house_signs = set(range(12)) - friendly_house_signs - {moola_index}
    target_signs = {
        SIGN_NAMES.index(sign)
        for sign, ruler in RULERS.items()
        if _name(ruler) == target_key
    }
    exaltation_sign = _VEDIC_EXALTATION[source_key][0]
    exaltation_lord = _name(RULERS[exaltation_sign])
    is_friend = bool(target_signs & friendly_house_signs) or target_key == exaltation_lord
    is_enemy = bool(target_signs & enemy_house_signs)
    if is_friend and is_enemy:
        return "neutral"
    if is_friend:
        return "friend"
    if is_enemy:
        return "enemy"
    return "neutral"


def _vedic_planetary_relationship(
    source_planet: str,
    target_planet: str,
    source_sign: Optional[int],
    target_sign: Optional[int],
) -> Dict[str, Any]:
    natural = _vedic_natural_relationship(source_planet, target_planet)
    if natural.startswith("not_configured"):
        return {"status": "not_configured", "natural": natural, "temporary": natural, "compound": natural}
    if natural == "same_planet":
        return {"status": "calculated", "natural": natural, "temporary": "not_applicable", "compound": natural}
    if source_sign is None or target_sign is None:
        return {"status": "unavailable", "natural": natural, "temporary": "unavailable", "compound": "unavailable"}
    relative_house = (target_sign - source_sign) % 12 + 1
    temporary = "friend" if relative_house in {2, 3, 4, 10, 11, 12} else "enemy"
    compound = {
        ("friend", "friend"): "great_friend",
        ("friend", "enemy"): "neutral",
        ("enemy", "friend"): "neutral",
        ("enemy", "enemy"): "great_enemy",
        ("neutral", "friend"): "friend",
        ("neutral", "enemy"): "enemy",
    }.get((natural, temporary), "neutral")
    return {
        "status": "calculated_context_only",
        "natural": natural,
        "temporary": temporary,
        "compound": compound,
        "relative_sign_count": relative_house,
        "source_reference_ids": ["bphs_planetary_sign_conditions_ch3"],
        "used_for_alignment_score": False,
    }


def _vedic_sign_condition(
    planet_name: str,
    position: Dict[str, Any],
    dispositor_name: Optional[str] = None,
    dispositor_position: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Calculate selected classical sign dignities without implying total strength."""
    planet_key = _name(planet_name)
    longitude = _longitude(position)
    if planet_key not in _VEDIC_CLASSICAL_PLANETS:
        return {
            "status": "not_configured",
            "reason": "This Jyotisha sign-condition table is configured for the seven classical planets only.",
        }
    if longitude is None:
        return {"status": "unavailable", "reason": "The calculated sidereal longitude required for this sign-condition check is missing."}
    sign_index = _body_sign_index(position)
    if sign_index is None:
        return {"status": "unavailable", "reason": "A calculated sidereal sign is unavailable."}
    sign = SIGN_NAMES[sign_index]
    degree = longitude % 30.0
    exaltation_sign, deep_exaltation_degree = _VEDIC_EXALTATION[planet_key]
    debilitation_sign = SIGN_NAMES[(SIGN_NAMES.index(exaltation_sign) + 6) % 12]
    moola_sign, moola_start, moola_end = _VEDIC_MOOLATRIKONA[planet_key]
    own_signs = [candidate for candidate, ruler in RULERS.items() if _name(ruler) == planet_key]
    if dispositor_name:
        relation = _vedic_planetary_relationship(
            planet_name, dispositor_name, sign_index,
            _body_sign_index(dispositor_position) if dispositor_position else None,
        )
    else:
        relation = {"status": "not_available", "compound": "not_available"}
    if sign == moola_sign and moola_start <= degree < moola_end:
        sign_status = "moolatrikona"
    elif sign == exaltation_sign:
        sign_status = "exaltation_sign"
    elif sign in own_signs:
        sign_status = "own_sign"
    elif sign == debilitation_sign:
        sign_status = "debilitation_sign"
    elif dispositor_name:
        sign_status = f"{relation.get('compound')}_sign"
    else:
        sign_status = "unavailable"
    return {
        "status": "calculated_context_only",
        "tradition": "Jyotisha sidereal; BPHS chapter 3 sign-condition convention",
        "sign": sign,
        "degree_within_sign": round(degree, 4),
        "sign_status": sign_status,
        "exaltation_sign": exaltation_sign,
        "deep_exaltation_degree": deep_exaltation_degree,
        "distance_from_deep_exaltation_degrees": round(abs(degree - deep_exaltation_degree), 4) if sign == exaltation_sign else None,
        "debilitation_sign": debilitation_sign,
        "moolatrikona_range_degrees": {
            "sign": moola_sign,
            "start_inclusive": moola_start,
            "end_exclusive": moola_end,
        },
        "own_signs": own_signs,
        "relationship_to_sign_dispositor": relation,
        "calculation_reference": f"vedic_sign_condition:{planet_key}:{sign}:{degree:.4f}",
        "source_reference_ids": ["bphs_planetary_sign_conditions_ch3"],
        "used_for_alignment_score": False,
        "limitation": "Sign dignity and friendship are context, not Shadbala, functional beneficence, or a career verdict.",
    }


DIVISIONAL_CAREER_RULES: Dict[str, Any] = {
    "version": "jyotisha-career-varga-rules-1.0.0",
    "tradition": "Jyotisha sidereal",
    "rules": [
        {
            "id": "varga.d9.d1_tenth_lord_condition",
            "title": "Condition of the D1 10th-house ruler in D9",
            "chart": "D9 Navamsa",
            "criteria": "Report configured dignity of the calculated D1 10th-house ruler in D9; exaltation, own sign or Moolatrikona is supportive context, debilitation is a possible tension, and other states are descriptive context.",
            "source_reference_ids": ["bphs_shodashavarga_ch6", "bphs_planetary_sign_conditions_ch3", "library_method"],
        },
        {
            "id": "varga.d10.tenth_lord_kendra_trikona",
            "title": "D10 10th-house ruler in a kendra or trikona",
            "chart": "D10 Dashamsa",
            "criteria": "A calculated D10 10th-house ruler in houses 1, 4, 5, 7, 9 or 10 is recorded as a career-axis connection; other placements remain descriptive and are not treated as failure.",
            "source_reference_ids": ["bphs_shodashavarga_ch6", "library_method"],
        },
        {
            "id": "varga.d10.d1_tenth_lord_kendra_trikona",
            "title": "D1 10th-house ruler in a D10 kendra or trikona",
            "chart": "D10 Dashamsa",
            "criteria": "A calculated D1 10th-house ruler in D10 houses 1, 4, 5, 7, 9 or 10 is recorded as a cross-chart career-axis connection.",
            "source_reference_ids": ["bphs_shodashavarga_ch6", "library_method"],
        },
        {
            "id": "varga.d10.ascendant_lord_in_tenth",
            "title": "D10 Ascendant ruler in the D10 10th house",
            "chart": "D10 Dashamsa",
            "criteria": "A calculated D10 Ascendant ruler in the D10 10th house is recorded as a link between the divisional chart's identity and career houses.",
            "source_reference_ids": ["bphs_shodashavarga_ch6", "library_method"],
        },
    ],
    "scoring_policy": "These cross-chart factors are reported separately and do not alter profession-specific or achievement-specific alignment categories.",
}


def _divisional_career_context(profile: Dict[str, Any], system: str) -> Dict[str, Any]:
    """Build traceable D9/D10 career context without changing archetype scores."""
    if system != "vedic":
        return {
            "status": "not_applicable",
            "rule_version": DIVISIONAL_CAREER_RULES["version"],
            "reason": "Jyotisha divisional charts are not applied to Western tropical charts.",
            "factors": [],
        }
    divisional = profile.get("divisional_charts") or {}
    if divisional.get("status") != "calculated":
        return {
            "status": "unavailable",
            "rule_version": DIVISIONAL_CAREER_RULES["version"],
            "reason": "Calculated D1/D9/D10 data is unavailable.",
            "factors": [],
        }

    chart_map = divisional.get("charts") or {}
    d9 = chart_map.get("d9") or {}
    d10 = chart_map.get("d10") or {}
    factors: List[Dict[str, Any]] = []
    d1_tenth_lord_name = str(divisional.get("d1_tenth_lord") or "")
    d1_tenth_lord_key = _name(d1_tenth_lord_name)
    d9_positions = {
        _name(item.get("name")): item
        for item in d9.get("placements") or [] if isinstance(item, dict) and item.get("name")
    }
    d10_positions = {
        _name(item.get("name")): item
        for item in d10.get("placements") or [] if isinstance(item, dict) and item.get("name")
    }
    dignity_status = None
    if d1_tenth_lord_key and d1_tenth_lord_key in d9_positions:
        varga_position = d9_positions[d1_tenth_lord_key]
        dignity_position = {
            "lon": varga_position.get("varga_longitude"),
            "sign": varga_position.get("sign"),
        }
        d9_dispositor_name = RULERS.get(str(varga_position.get("sign") or ""))
        d9_dispositor = d9_positions.get(_name(d9_dispositor_name)) if d9_dispositor_name else None
        d9_dispositor_position = {
            "lon": d9_dispositor.get("varga_longitude"),
            "sign": d9_dispositor.get("sign"),
        } if d9_dispositor else None
        dignity = _vedic_sign_condition(
            d1_tenth_lord_name,
            dignity_position,
            d9_dispositor_name,
            d9_dispositor_position,
        )
        dignity_status = dignity.get("sign_status")
        boundary_sensitive = bool(varga_position.get("near_division_boundary"))
        if boundary_sensitive:
            group = "context"
            explanation = (
                f"The calculated D9 placement of the D1 10th-house ruler {d1_tenth_lord_name} is close to a Navamsa division boundary. "
                "A small change in the source longitude can place it in the neighboring D9 sign, so this is shown as uncertain context rather than support or tension."
            )
        elif dignity_status in {"exaltation_sign", "own_sign", "moolatrikona"}:
            group = "support"
            condition_text = {
                "own_sign": f"is in {varga_position.get('sign')}, its own sign",
                "exaltation_sign": f"is exalted in {varga_position.get('sign')}",
                "moolatrikona": f"is in {varga_position.get('sign')}, its Moolatrikona sign",
            }[dignity_status]
            explanation = (
                f"In D9, {d1_tenth_lord_name} {condition_text}. "
                f"As the D1 10th-house ruler, this is a traditionally favorable condition. "
                "This is supplementary context; it does not establish a profession match, measure ability, or predict an outcome."
            )
        elif dignity_status == "debilitation_sign":
            group = "tension"
            explanation = (
                f"In D9, {d1_tenth_lord_name} is in its debilitation sign, {varga_position.get('sign')}. "
                f"As the D1 10th-house ruler, {d1_tenth_lord_name} has a traditional qualifying condition to weigh with the rest of the chart. "
                "It is a qualification to consider, not a negative career prediction or a profession verdict."
            )
        else:
            group = "context"
            explanation = (
                f"In D9, {d1_tenth_lord_name} is in {varga_position.get('sign')} ({str(dignity_status or 'condition unavailable').replace('_', ' ')}). "
                f"{d1_tenth_lord_name} is the D1 10th-house ruler. The selected dignity convention does not classify this as a strong or debilitated sign condition, "
                "so it remains descriptive context and does not establish a profession match."
            )
        factors.append({
            "rule_id": "varga.d9.d1_tenth_lord_condition",
            "title": "D1 10th-house ruler in D9",
            "chart": "D9 Navamsa",
            "group": group if dignity_status else "unavailable",
            "status": "unavailable" if not dignity_status else "division_boundary_sensitive" if boundary_sensitive else "calculated_context",
            "planet": d1_tenth_lord_name,
            "sign_condition": dignity_status,
            "division_boundary_sensitive": boundary_sensitive,
            "interpretation": explanation if dignity_status else str(dignity.get("reason") or "The D9 sign condition could not be calculated."),
            "evidence": [{
                "id": f"divisional:D9:planet:{d1_tenth_lord_key}",
                "label": f"D1 10th-house ruler {d1_tenth_lord_name}; D9 placement in {varga_position.get('sign')} ({str(dignity_status or 'condition unavailable').replace('_', ' ')})" + ("; near division boundary" if boundary_sensitive else ""),
                "calculation_reference": varga_position.get("calculation_reference"),
            }],
            "used_for_alignment_score": False,
            "reference_ids": next(rule["source_reference_ids"] for rule in DIVISIONAL_CAREER_RULES["rules"] if rule["id"] == "varga.d9.d1_tenth_lord_condition"),
        })
    else:
        factors.append({
            "rule_id": "varga.d9.d1_tenth_lord_condition",
            "title": "D1 10th-house ruler in D9",
            "chart": "D9 Navamsa",
            "group": "unavailable",
            "status": "unavailable",
            "interpretation": "This D9 condition cannot be assessed because the D1 10th-house ruler or its calculated D9 placement is unavailable.",
            "evidence": [],
            "used_for_alignment_score": False,
            "reference_ids": ["bphs_shodashavarga_ch6", "library_method"],
        })

    d10_house_status = str(d10.get("house_data_status") or "unavailable")
    d10_houses_available = bool(d10.get("houses")) and d10_house_status in {
        "stable_within_supplied_uncertainty", "point_calculated_time_precision_unspecified", "calculated"
    }
    d10_tenth_lord = d10.get("tenth_lord") or {}
    d10_tenth_lord_name = str(d10_tenth_lord.get("name") or "")
    d10_tenth_lord_house = _house_number(d10_tenth_lord.get("house"))
    d10_kendra_trikona = {1, 4, 5, 7, 9, 10}
    if d10_houses_available:
        in_kendra_trikona = d10_tenth_lord_house in d10_kendra_trikona
        boundary_sensitive = bool(d10_tenth_lord.get("near_division_boundary"))
        factors.append({
            "rule_id": "varga.d10.tenth_lord_kendra_trikona",
            "title": "D10 10th-house ruler placement",
            "chart": "D10 Dashamsa",
            "group": "support" if in_kendra_trikona and not boundary_sensitive else "context",
            "status": "division_boundary_sensitive" if boundary_sensitive else "matched" if in_kendra_trikona else "descriptive_context",
            "planet": d10_tenth_lord_name,
            "house": d10_tenth_lord_house,
            "interpretation": (
                f"The D10 10th-house ruler {d10_tenth_lord_name} is near a D10 division boundary, so its calculated house may change with a small longitude difference. "
                "Treat this placement as uncertain context, not a clear match."
                if boundary_sensitive else
                f"The D10 10th-house ruler {d10_tenth_lord_name} is in house {d10_tenth_lord_house}, a kendra/trikona house in this method. "
                "This connects the divisional chart's career ruler with a major chart house; it does not promise a particular result."
                if in_kendra_trikona else
                f"The D10 10th-house ruler {d10_tenth_lord_name} is in house {d10_tenth_lord_house}. "
                "This placement is recorded as context; it is not treated as a career obstacle or failure."
            ),
            "division_boundary_sensitive": boundary_sensitive,
            "evidence": [{
                "id": f"divisional:D10:planet:{_name(d10_tenth_lord_name)}",
                "label": f"D10 10th-house ruler {d10_tenth_lord_name} in house {d10_tenth_lord_house}" + ("; near division boundary" if boundary_sensitive else ""),
                "calculation_reference": d10_tenth_lord.get("calculation_reference"),
            }],
            "used_for_alignment_score": False,
            "reference_ids": next(rule["source_reference_ids"] for rule in DIVISIONAL_CAREER_RULES["rules"] if rule["id"] == "varga.d10.tenth_lord_kendra_trikona"),
        } if d10_tenth_lord_name and d10_tenth_lord_house is not None else {
            "rule_id": "varga.d10.tenth_lord_kendra_trikona",
            "title": "D10 10th-house ruler placement", "chart": "D10 Dashamsa",
            "group": "unavailable", "status": "unavailable", "evidence": [],
            "interpretation": "The D10 10th-house ruler or its house placement is unavailable.",
            "used_for_alignment_score": False,
            "reference_ids": ["bphs_shodashavarga_ch6", "library_method"],
        })

        d1_tenth_in_d10 = d10_positions.get(d1_tenth_lord_key)
        d1_tenth_d10_house = _house_number(d1_tenth_in_d10.get("house")) if d1_tenth_in_d10 else None
        if isinstance(d1_tenth_d10_house, int):
            connected = d1_tenth_d10_house in d10_kendra_trikona
            boundary_sensitive = bool(d1_tenth_in_d10.get("near_division_boundary"))
            factors.append({
                "rule_id": "varga.d10.d1_tenth_lord_kendra_trikona",
                "title": "D1 career ruler placed in D10",
                "chart": "D10 Dashamsa",
                "group": "support" if connected and not boundary_sensitive else "context",
                "status": "division_boundary_sensitive" if boundary_sensitive else "matched" if connected else "descriptive_context",
                "planet": d1_tenth_lord_name,
                "house": d1_tenth_d10_house,
                "interpretation": (
                    f"The D1 10th-house ruler {d1_tenth_lord_name} is near a D10 division boundary, so its calculated house may change with a small longitude difference. "
                    "Treat this placement as uncertain context, not a clear match."
                    if boundary_sensitive else
                    f"The D1 10th-house ruler {d1_tenth_lord_name} falls in D10 house {d1_tenth_d10_house}, a kendra/trikona house in this method. "
                    "This is a cross-chart career connection, not a promise of advancement."
                    if connected else
                    f"The D1 10th-house ruler {d1_tenth_lord_name} falls in D10 house {d1_tenth_d10_house}; this is descriptive context, not a negative verdict."
                ),
                "division_boundary_sensitive": boundary_sensitive,
                "evidence": [{
                    "id": f"divisional:D10:planet:{d1_tenth_lord_key}",
                    "label": f"D1 10th-house ruler {d1_tenth_lord_name} in D10 house {d1_tenth_d10_house}" + ("; near division boundary" if boundary_sensitive else ""),
                    "calculation_reference": d1_tenth_in_d10.get("calculation_reference"),
                }],
                "used_for_alignment_score": False,
                "reference_ids": next(rule["source_reference_ids"] for rule in DIVISIONAL_CAREER_RULES["rules"] if rule["id"] == "varga.d10.d1_tenth_lord_kendra_trikona"),
            })

        ascendant_sign = (d10.get("ascendant") or {}).get("sign")
        ascendant_lord = RULERS.get(str(ascendant_sign or ""))
        ascendant_lord_position = d10_positions.get(_name(ascendant_lord)) if ascendant_lord else None
        ascendant_lord_house = _house_number(ascendant_lord_position.get("house")) if ascendant_lord_position else None
        if ascendant_lord and isinstance(ascendant_lord_house, int):
            connected = ascendant_lord_house == 10
            boundary_sensitive = bool(ascendant_lord_position.get("near_division_boundary"))
            factors.append({
                "rule_id": "varga.d10.ascendant_lord_in_tenth",
                "title": "D10 Ascendant ruler and career house",
                "chart": "D10 Dashamsa",
                "group": "support" if connected and not boundary_sensitive else "context",
                "status": "division_boundary_sensitive" if boundary_sensitive else "matched" if connected else "descriptive_context",
                "planet": ascendant_lord,
                "house": ascendant_lord_house,
                "interpretation": (
                    f"The D10 Ascendant ruler {ascendant_lord} is near a D10 division boundary, so its calculated house may change with a small longitude difference. "
                    "Treat this placement as uncertain context, not a clear match."
                    if boundary_sensitive else
                    f"The D10 Ascendant ruler {ascendant_lord} is in the D10 10th house, linking the chart's identity and career houses in this traditional reading. "
                    "It is a symbolic connection, not an outcome prediction."
                    if connected else
                    f"The D10 Ascendant ruler {ascendant_lord} is in house {ascendant_lord_house}. "
                    "This is descriptive context and is not treated as a career obstacle."
                ),
                "division_boundary_sensitive": boundary_sensitive,
                "evidence": [{
                    "id": f"divisional:D10:planet:{_name(ascendant_lord)}",
                    "label": f"D10 Ascendant ruler {ascendant_lord} in house {ascendant_lord_house}" + ("; near division boundary" if boundary_sensitive else ""),
                    "calculation_reference": ascendant_lord_position.get("calculation_reference"),
                }],
                "used_for_alignment_score": False,
                "reference_ids": next(rule["source_reference_ids"] for rule in DIVISIONAL_CAREER_RULES["rules"] if rule["id"] == "varga.d10.ascendant_lord_in_tenth"),
            })
    else:
        factors.append({
            "rule_id": "varga.d10.career_axis",
            "title": "D10 Ascendant and career houses",
            "chart": "D10 Dashamsa",
            "group": "unavailable",
            "status": "unavailable",
            "interpretation": (
                "D10 Ascendant-based houses are not interpreted because birth-time data is missing, sensitive, or unavailable."
            ),
            "evidence": [],
            "used_for_alignment_score": False,
            "reference_ids": ["bphs_shodashavarga_ch6", "library_method"],
        })

    supportive_count = sum(item.get("group") == "support" for item in factors)
    tension_count = sum(item.get("group") == "tension" for item in factors)
    return {
        "status": "calculated_context_only",
        "rule_version": DIVISIONAL_CAREER_RULES["version"],
        "chart_calculation_version": divisional.get("method_version"),
        "factors": factors,
        "supportive_factor_count": supportive_count,
        "tension_factor_count": tension_count,
        "d9_d1_tenth_lord_condition": dignity_status,
        "d10_house_data_status": d10_house_status,
        "used_for_profession_alignment_score": False,
        "used_for_achievement_alignment_score": False,
        "scoring_policy": DIVISIONAL_CAREER_RULES["scoring_policy"],
        "interpretation_limits": [
            "D9/D10 career factors are a cross-check on the D1 career foundation; they are not a profession-specific test.",
            "D9/D10 context does not independently determine profession or achievement alignment categories.",
            "Planetary dignity, house placement, and D10 links are symbolic and do not establish ability or future success.",
        ],
        "calculation_references": list(dict.fromkeys(
            evidence.get("id")
            for item in factors for evidence in item.get("evidence") or []
            if isinstance(evidence, dict) and evidence.get("id")
        )),
        "source_reference_ids": list(dict.fromkeys(
            source for item in factors for source in item.get("reference_ids") or []
        )),
    }


def _vedic_graha_drishti(
    planet_name: str,
    planet_position: Dict[str, Any],
    bodies: Dict[str, Dict[str, Any]],
    method_planets: Dict[str, Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Return sign-counted Parashari graha aspects, separately from Western aspects."""
    # Selected BPHS ch.26 convention: all grahas use the general fractional
    # sign-aspect scheme; only Mars, Jupiter and Saturn have special aspects.
    if _name(planet_name) not in {"sun", "moon", "mars", "mercury", "jupiter", "venus", "saturn", "truenode", "ketu"}:
        return []
    source_sign = _body_sign_index(planet_position)
    if source_sign is None:
        return []

    source_key = _name(planet_name)
    labels_by_key = {_name(name): name for name in method_planets}
    fractional_aspects = {3: 0.25, 4: 0.75, 5: 0.50, 7: 1.0, 8: 0.75, 9: 0.50, 10: 0.25}
    special_full_aspects = {
        "mars": {4, 8},
        "jupiter": {5, 9},
        "saturn": {3, 10},
    }
    result = []
    for target_key, target_position in bodies.items():
        if target_key == source_key or target_key not in labels_by_key or target_key not in {
            "sun", "moon", "mars", "mercury", "jupiter", "venus", "saturn", "truenode", "ketu",
        }:
            continue
        target_sign = _body_sign_index(target_position)
        if target_sign is None:
            continue
        relative_sign_count = (target_sign - source_sign) % 12 + 1
        strength = fractional_aspects.get(relative_sign_count, 0.0)
        if relative_sign_count in special_full_aspects.get(source_key, set()):
            strength = 1.0
        if strength <= 0:
            continue
        result.append({
            "type": "parashari_graha_drishti",
            "planet": labels_by_key[target_key],
            "target_sign": SIGN_NAMES[target_sign],
            "relative_sign_count": relative_sign_count,
            "strength_fraction": strength,
            "strength_label": {
                0.25: "quarter", 0.5: "half", 0.75: "three_quarters", 1.0: "full",
            }[strength],
            "calculation_reference": f"drishti:{source_key}:{target_key}:{relative_sign_count}:{strength:.2f}",
            "source_reference_ids": ["bphs_graha_drishti_ch26"],
            "limitation": "Sign-counted Drishti only; exact degree-sensitive Drishti Bala is not calculated.",
        })
    return result


def _vedic_graha_drishti_to_houses(
    planet_name: str,
    planet_position: Dict[str, Any],
    career_houses: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """Return sign-counted Parashari aspects to the calculated house signs."""
    source_key = _name(planet_name)
    if source_key not in {"sun", "moon", "mars", "mercury", "jupiter", "venus", "saturn", "truenode", "ketu"}:
        return []
    source_sign = _body_sign_index(planet_position)
    if source_sign is None:
        return []

    fractional_aspects = {3: 0.25, 4: 0.75, 5: 0.50, 7: 1.0, 8: 0.75, 9: 0.50, 10: 0.25}
    special_full_aspects = {
        "mars": {4, 8},
        "jupiter": {5, 9},
        "saturn": {3, 10},
    }
    results = []
    for raw_house, section in career_houses.items():
        if not isinstance(section, dict):
            continue
        try:
            house_number = int(raw_house)
        except (TypeError, ValueError):
            continue
        target_sign = section.get("sign")
        try:
            target_sign_index = SIGN_NAMES.index(str(target_sign))
        except ValueError:
            continue
        relative_sign_count = (target_sign_index - source_sign) % 12 + 1
        strength = fractional_aspects.get(relative_sign_count, 0.0)
        if relative_sign_count in special_full_aspects.get(source_key, set()):
            strength = 1.0
        if strength <= 0:
            continue
        results.append({
            "type": "parashari_graha_drishti_to_house_sign",
            "house": house_number,
            "target_sign": target_sign,
            "relative_sign_count": relative_sign_count,
            "strength_fraction": strength,
            "strength_label": {
                0.25: "quarter", 0.5: "half", 0.75: "three_quarters", 1.0: "full",
            }[strength],
            "calculation_reference": f"drishti:{source_key}:house:{house_number}:{relative_sign_count}:{strength:.2f}",
            "source_reference_ids": ["bphs_graha_drishti_ch26"],
            "limitation": "Sign-counted Drishti to the calculated sign of this house; no degree-sensitive Drishti Bala. Context only, not included in the alignment score.",
        })
    return results


def _advanced_assessment_status(system: str, *, available: bool = True) -> Dict[str, Any]:
    """Explicitly describe techniques that this career matcher does not score."""
    jyotisha_keys = (
        "combustion", "shadbala", "planetary_war", "avasthas", "ashtakavarga",
        "functional_beneficence", "functional_lordship", "nakshatra_pada",
        "graha_drishti", "degree_sensitive_drishti_bala", "vedic_sign_condition",
    )
    if system != "vedic":
        return {
            key: {"status": "not_applicable", "reason": "This Jyotisha-only calculation is not applied to the selected Western chart."}
            for key in jyotisha_keys
        }
    if not available:
        return {
            key: {"status": "unavailable", "reason": "Required calculated Jyotisha chart data is unavailable."}
            for key in jyotisha_keys
        }
    return {
        "combustion": {"status": "calculated_context_only", "method": "Configured planet- and motion-sensitive thresholds; not a career score."},
        "shadbala": {"status": "partial_components_calculated", "reason": "Some components are available, but no complete Shadbala total is calculated."},
        "planetary_war": {"status": "contact_calculation_configured", "reason": "Close-longitude contacts are recorded; winner assessment is unavailable without full planetary strength."},
        "avasthas": {"status": "partial_calculated", "reason": "Baladi and Jagradadi are calculated; other Avastha systems remain unavailable."},
        "ashtakavarga": {"status": "calculated_context_only", "reason": "Unreduced Bhinna/Sarva tables; totals are validated against configured references."},
        "functional_beneficence": {"status": "not_assessed", "reason": "House ownership is grouped separately; a complete school-specific beneficence judgment is not configured."},
        "functional_lordship": {"status": "calculated_context_only"},
        "nakshatra_pada": {"status": "calculated_context_only"},
        "graha_drishti": {
            "status": "calculated_context_only",
            "method": "Sign-counted Parashari fractional aspects; Mars, Jupiter and Saturn receive their additional special aspects. Rahu/Ketu use the configured general series without special aspects.",
            "used_for_alignment_score": False,
        },
        "degree_sensitive_drishti_bala": {"status": "not_calculated", "reason": "Exact degree-sensitive BPHS Drishti Bala is not implemented."},
        "vedic_sign_condition": {
            "status": "calculated_context_only",
            "method": "Seven classical planets only; node sign dispositors are context and no intrinsic node dignity is assigned.",
            "used_for_alignment_score": False,
        },
    }


def _career_planet_context(
    profile: Dict[str, Any], chart: Dict[str, Any], aspects: Sequence[Dict[str, Any]],
    system: str, interpretive_tradition: str,
) -> List[Dict[str, Any]]:
    """Describe calculated planets through the selected method's career reference."""
    if system == "vedic":
        method_key = "jyotisha_sidereal_traditional"
    elif system == "western" and interpretive_tradition == "modern":
        method_key = "western_tropical_modern"
    elif system == "western":
        method_key = "western_tropical_traditional"
    else:
        return []

    method = CAREER_PLANET_FRAMEWORK["traditions"][method_key]
    bodies, _, rulers = _chart_facts(profile, chart)
    sun_position = bodies.get("sun")
    house_data = bool(profile.get("house_data_available"))
    career_houses = (profile.get("career_houses") or {}) if house_data else {}
    house_priority = {"critical": 3, "high": 2, "supporting": 1}
    career_related_planets = {
        _name(ruler.get("name"))
        for ruler in rulers.values()
        if ruler.get("name")
    }
    for body in chart.get("bodies") or []:
        if not isinstance(body, dict) or not body.get("name"):
            continue
        house_number = body.get("house")
        house_info = CAREER_HOUSE_FRAMEWORK["houses"].get(house_number) if isinstance(house_number, int) else None
        if house_info and house_priority[house_info["priority"]] >= house_priority["supporting"]:
            career_related_planets.add(_name(body["name"]))

    result = []
    for planet_name, definition in method["planets"].items():
        planet_key = _name(planet_name)
        placement = bodies.get(planet_key)
        if not placement:
            result.append({
                "planet": planet_name,
                "traditional_name": definition.get("traditional_name"),
                "traditional_significations": list(definition.get("themes") or []),
                "illustrative_work_contexts": list(definition.get("illustrative_work_contexts") or []),
                "career_relevant_houses": list(definition.get("career_houses") or []),
                "position_status": "not_available_in_calculated_chart",
                "calculated_position": None,
                "house_rulerships": [],
                "connections": [],
                "strength_assessment": {"status": "unavailable", "method": method["strength_method"]},
                "dignity_assessment": {"status": "unavailable", "method": method["strength_method"]},
                "advanced_assessments": _advanced_assessment_status(system, available=False),
                "functional_beneficence": {"status": "not_assessed"},
                "dispositor_condition": {"status": "unavailable"},
                "solar_proximity": {"status": "unavailable"},
                "career_relevance_status": "unavailable",
                "calculation_references": [],
                "signature_rule_links": [],
                "source_reference_ids": list(method.get("source_reference_ids") or ["library_method"]),
            })
            continue

        actual_name = str(placement.get("name") or planet_name)
        actual_sign = placement.get("sign")
        actual_house = placement.get("house") if house_data else None
        actual_longitude = _longitude(placement)
        if not actual_sign and actual_longitude is not None:
            actual_sign = SIGN_NAMES[int(actual_longitude // 30.0) % 12]
        try:
            speed_longitude = float(placement.get("speed_lon", placement.get("speed_longitude", placement.get("speed"))))
            if not isfinite(speed_longitude):
                speed_longitude = None
        except (TypeError, ValueError):
            speed_longitude = None
        nakshatra = _nakshatra_context(actual_longitude, system)
        governed_houses = []
        for number in range(1, 13):
            section = career_houses.get(str(number)) or career_houses.get(number) or {}
            ruler = section.get("ruler") if isinstance(section, dict) else None
            if ruler and _name(ruler.get("name")) == planet_key:
                governed_houses.append({
                    "house": number,
                    "priority": CAREER_HOUSE_FRAMEWORK["houses"][number]["priority"],
                    "career_significance": CAREER_HOUSE_FRAMEWORK["houses"][number]["career_significance"],
                })

        dispositor_name = RULERS.get(str(actual_sign)) if actual_sign else None
        dispositor_position = bodies.get(_name(dispositor_name)) if dispositor_name else None
        dispositor_longitude = _longitude(dispositor_position) if dispositor_position else None
        dispositor_sign = dispositor_position.get("sign") if dispositor_position else None
        dispositor_house = (
            dispositor_position.get("house")
            if house_data and dispositor_position else None
        )
        if dispositor_position:
            if not dispositor_sign and dispositor_longitude is not None:
                dispositor_sign = SIGN_NAMES[int(dispositor_longitude // 30.0) % 12]
            if system == "vedic":
                second_dispositor_name = RULERS.get(str(dispositor_sign)) if dispositor_sign else None
                second_dispositor_position = bodies.get(_name(second_dispositor_name)) if second_dispositor_name else None
                dispositor_dignity = _vedic_sign_condition(
                    dispositor_name, dispositor_position,
                    second_dispositor_name, second_dispositor_position,
                )
            elif system == "western" and dispositor_sign and dispositor_name in {
                "Sun", "Moon", "Mercury", "Venus", "Mars", "Jupiter", "Saturn",
            }:
                dispositor_dignity = {
                    "status": "sign_dignity_only",
                    "value": dignity_for(dispositor_name, str(dispositor_sign)),
                    "used_for_alignment_score": False,
                }
            else:
                dispositor_dignity = {
                    "status": "not_calculated",
                    "reason": "No dignity or complete strength score is enabled for the selected tradition.",
                }
            dispositor_condition = {
                "status": "calculated",
                "planet": dispositor_name,
                "sign": dispositor_sign,
                "house": dispositor_house,
                "longitude": dispositor_longitude,
                "retrograde": dispositor_position.get("retro"),
                "speed_longitude_degrees_per_day": dispositor_position.get(
                    "speed_lon", dispositor_position.get("speed_longitude", dispositor_position.get("speed"))
                ),
                "dignity_assessment": dispositor_dignity,
                "calculation_reference": f"planet:{_name(dispositor_name)}",
            }
        else:
            dispositor_condition = {
                "status": "not_available_in_calculated_chart",
                "planet": dispositor_name,
            }

        relevant_houses = set(definition.get("career_houses") or [])
        house_links = [
            {
                "type": "occupies_career_house",
                "house": actual_house,
                "career_significance": CAREER_HOUSE_FRAMEWORK["houses"].get(actual_house, {}).get("career_significance"),
                "calculation_reference": f"planet:{planet_key}",
            }
        ] if isinstance(actual_house, int) and actual_house in relevant_houses else []
        house_links.extend({
            "type": "rules_career_house",
            "house": item["house"],
            "priority": item["priority"],
            "career_significance": item["career_significance"],
            "calculation_reference": f"ruler:{item['house']}",
        } for item in governed_houses)

        connections = []
        if system == "vedic":
            labels_by_key = {_name(name): name for name in method["planets"]}
            for other_key, other in bodies.items():
                if other_key == planet_key or other_key not in labels_by_key:
                    continue
                other_house = other.get("house") if house_data else None
                if isinstance(actual_house, int) and other_house == actual_house:
                    connections.append({
                        "type": "same_house_co_location",
                        "planet": labels_by_key[other_key],
                        "house": actual_house,
                        "calculation_reference": f"planet:{other_key}",
                    })
                if _body_sign_index(placement) is not None and _body_sign_index(other) == _body_sign_index(placement):
                    other_longitude = _longitude(other)
                    separation = (
                        _angular_separation(actual_longitude, other_longitude)
                        if actual_longitude is not None and other_longitude is not None
                        else None
                    )
                    connections.append({
                        "type": "same_sign_conjunction",
                        "planet": labels_by_key[other_key],
                        "sign": actual_sign,
                        "separation_degrees": round(separation, 4) if separation is not None else None,
                        "calculation_reference": f"conjunction:{planet_key}:{other_key}:{separation:.4f}" if separation is not None else f"conjunction:{planet_key}:{other_key}:same-sign",
                    })
            connections.extend(_vedic_graha_drishti(planet_name, placement, bodies, method["planets"]))
            connections.extend(_vedic_graha_drishti_to_houses(planet_name, placement, career_houses))
        else:
            for aspect in aspects:
                if not isinstance(aspect, dict):
                    continue
                first_key, second_key = _name(aspect.get("p1")), _name(aspect.get("p2"))
                if planet_key not in {first_key, second_key}:
                    continue
                other_key = second_key if first_key == planet_key else first_key
                if other_key not in career_related_planets:
                    continue
                try:
                    orb = float(aspect.get("orb"))
                except (TypeError, ValueError):
                    continue
                if not isfinite(orb) or orb < 0 or not aspect.get("type"):
                    continue
                first_position, second_position = bodies.get(first_key), bodies.get(second_key)
                first_longitude = _longitude(first_position) if first_position else None
                second_longitude = _longitude(second_position) if second_position else None
                separation = (
                    _angular_separation(first_longitude, second_longitude)
                    if first_longitude is not None and second_longitude is not None
                    else None
                )
                connections.append({
                    "type": "calculated_major_aspect",
                    "planet": aspect.get("p2") if first_key == planet_key else aspect.get("p1"),
                    "aspect": str(aspect.get("type")),
                    "orb_degrees": orb,
                    "angular_separation_degrees": round(separation, 4) if separation is not None else None,
                    "calculation_reference": f"aspect:{first_key}:{second_key}:{aspect.get('type')}:{orb:.2f}",
                })
            connections.sort(key=lambda item: item.get("orb_degrees", 0.0))
        if system == "vedic":
            strength = {
                "status": "not_calculated",
                "method": method["strength_method"],
                "limitation": "No Jyotisha strength score is inferred from sign or house alone.",
            }
        elif planet_name in {"Sun", "Moon", "Mercury", "Venus", "Mars", "Jupiter", "Saturn"} and actual_sign:
            strength = {
                "status": "sign_dignity_only",
                "method": "Existing Western sign-dignity calculation; not a complete chart-strength judgment.",
                "value": dignity_for(planet_name, str(actual_sign)),
                "limitation": "This label does not independently establish career suitability and does not add a standalone alignment match.",
            }
        else:
            strength = {
                "status": "not_calculated",
                "method": method["strength_method"],
                "limitation": "No sign-dignity status is defined for this planet in the selected traditional method.",
            }

        sun_longitude = _longitude(sun_position) if sun_position else None
        if planet_key == "sun":
            solar_proximity = {"status": "not_applicable", "reason": "The Sun cannot be measured against itself."}
        elif actual_longitude is not None and sun_longitude is not None:
            solar_proximity = {
                "status": "distance_calculated",
                "separation_degrees": round(_angular_separation(actual_longitude, sun_longitude), 4),
                "combustion_status": "not_classified",
                "reason": "No planet-specific combustion thresholds are configured; proximity is not treated as a career obstacle.",
            }
        else:
            solar_proximity = {"status": "unavailable", "reason": "Planet or Sun longitude is unavailable."}

        dignity_assessment = (
            _vedic_sign_condition(planet_name, placement, dispositor_name, dispositor_position)
            if system == "vedic"
            else dict(strength)
        )
        advanced_assessments = _advanced_assessment_status(
            system, available=actual_longitude is not None
        )
        if planet_key == "sun":
            advanced_assessments["combustion"] = {
                "status": "not_applicable",
                "reason": "The Sun cannot be classified as combust relative to itself.",
            }

        exact_aspect_angles = {
            str(name).casefold(): angle for name, angle in MAJOR.items()
        }
        for connection in connections:
            if connection.get("type") == "calculated_major_aspect":
                connection["exact_aspect_angle_degrees"] = exact_aspect_angles.get(
                    str(connection.get("aspect") or "").casefold()
                )

        functional_role = {
            "status": "house_lordships_calculated_beneficence_not_assessed" if house_data else "house_lordships_unavailable",
            "houses_ruled": [item["house"] for item in governed_houses],
            "beneficence": "not_assessed",
            "reason": "Career relevance, house rulership and functional beneficence are separate judgments; no functional-beneficence rubric is enabled.",
        }

        refs = [f"planet:{planet_key}"]
        refs.extend(item["calculation_reference"] for item in house_links)
        refs.extend(item["calculation_reference"] for item in connections)
        if dispositor_condition.get("calculation_reference"):
            refs.append(dispositor_condition["calculation_reference"])
        if nakshatra and nakshatra.get("calculation_reference"):
            refs.append(nakshatra["calculation_reference"])
        if solar_proximity.get("status") == "distance_calculated":
            refs.append(f"solar_separation:{planet_key}:{solar_proximity['separation_degrees']:.4f}")
        relevance_available = house_data or bool(connections)
        relevance_status = (
            "linked_to_career_houses" if house_links
            else "connected_to_calculated_career_factor" if connections
            else "no_link_found_under_selected_house_rules" if house_data
            else "house_links_unavailable"
        )
        result.append({
            "planet": planet_name,
            "traditional_name": definition.get("traditional_name"),
            "traditional_significations": list(definition.get("themes") or []),
            "illustrative_work_contexts": list(definition.get("illustrative_work_contexts") or []),
            "career_relevant_houses": sorted(relevant_houses),
            "position_status": "calculated",
            "calculated_position": {
                "sign": actual_sign,
                "house": actual_house,
                "longitude": round(actual_longitude, 4) if actual_longitude is not None else None,
                "degree_within_sign": round(actual_longitude % 30.0, 4) if actual_longitude is not None else None,
                "longitude_precision_decimal_places": 4 if actual_longitude is not None else None,
                "retrograde": placement.get("retro"),
                "speed_longitude_degrees_per_day": speed_longitude,
                "nakshatra": nakshatra,
            },
            "position_source": placement.get("source_body"),
            "sign_dispositor": RULERS.get(str(actual_sign)) if actual_sign else None,
            "dispositor_condition": dispositor_condition,
            "house_rulerships": governed_houses,
            "functional_beneficence": functional_role,
            "house_links": house_links,
            "connections": connections,
            "strength_assessment": strength,
            "dignity_assessment": dignity_assessment,
            "solar_proximity": solar_proximity,
            "advanced_assessments": advanced_assessments,
            "career_relevance_status": relevance_status if relevance_available else "house_links_unavailable",
            "calculation_references": list(dict.fromkeys(refs)),
            "source_reference_ids": list(method.get("source_reference_ids") or ["library_method"]),
            "signature_rule_links": [],
        })
    return result


def _link_planet_context_to_assessments(
    planet_context: List[Dict[str, Any]],
    assessments: Sequence[Tuple[str, Dict[str, Any]]],
    profile: Dict[str, Any],
) -> None:
    """Attach selected-goal rule links to each planet without changing scores."""
    career_houses = profile.get("career_houses") or {}
    legacy_keys = {1: "first_house", 2: "second_house", 5: "fifth_house", 6: "sixth_house", 7: "seventh_house", 9: "ninth_house", 10: "tenth_house", 11: "eleventh_house", 12: "twelfth_house"}
    ruler_planet_by_house = {}
    for number in range(1, 13):
        section = career_houses.get(str(number)) or career_houses.get(number)
        if not isinstance(section, dict):
            section = profile.get(legacy_keys.get(number, "")) or {}
        ruler = section.get("ruler") if isinstance(section, dict) else None
        if ruler and ruler.get("name"):
            ruler_planet_by_house[number] = _name(ruler["name"])
    midheaven_ruler = profile.get("midheaven_ruler") or {}
    if midheaven_ruler.get("name"):
        ruler_planet_by_house["mc"] = _name(midheaven_ruler["name"])

    for planet in planet_context:
        planet_key = _name(planet.get("planet"))
        linked = []
        seen = set()
        for scope, assessment in assessments:
            for indicator in assessment.get("evaluated_indicators") or []:
                if indicator.get("status") == "not_applicable":
                    continue
                refs = [
                    str(item.get("id") or "")
                    for field in ("evidence", "observed_evidence")
                    for item in indicator.get(field) or []
                    if isinstance(item, dict)
                ]
                matched_keys = set()
                for reference in refs:
                    parts = reference.split(":")
                    if len(parts) >= 2 and parts[0] == "planet":
                        matched_keys.add(_name(parts[1]))
                    elif len(parts) >= 2 and parts[0] == "ruler" and (parts[1].isdigit() or parts[1] == "mc"):
                        ruler_key = int(parts[1]) if parts[1].isdigit() else "mc"
                        house_ruler = ruler_planet_by_house.get(ruler_key)
                        if house_ruler:
                            matched_keys.add(house_ruler)
                    elif len(parts) >= 4 and parts[0] == "aspect":
                        matched_keys.update({_name(parts[1]), _name(parts[2])})
                if planet_key not in matched_keys:
                    continue
                identity = (scope, assessment.get("archetype_id"), indicator.get("rule_id"))
                if identity in seen:
                    continue
                seen.add(identity)
                linked.append({
                    "scope": scope,
                    "archetype_id": assessment.get("archetype_id"),
                    "archetype_title": assessment.get("title"),
                    "rule_id": indicator.get("rule_id"),
                    "status": indicator.get("status"),
                    "polarity": indicator.get("polarity"),
                    "calculation_references": refs,
                })
        planet["signature_rule_links"] = linked


def _aspect_matches(aspects: Sequence[Dict[str, Any]], first: str, second: str, types: Optional[Sequence[str]], max_orb: float) -> Optional[Dict[str, Any]]:
    wanted = {_name(first), _name(second)}
    candidates = []
    for aspect in aspects:
        if not isinstance(aspect, dict) or {_name(aspect.get("p1")), _name(aspect.get("p2"))} != wanted:
            continue
        try:
            orb = float(aspect.get("orb"))
        except (TypeError, ValueError):
            continue
        if isfinite(orb) and orb >= 0 and orb <= max_orb and (not types or str(aspect.get("type") or "").casefold() in types):
            candidates.append((orb, aspect))
    return min(candidates, key=lambda pair: pair[0])[1] if candidates else None


def _evaluate_rule(
    rule: Dict[str, Any], profile: Dict[str, Any], chart: Dict[str, Any], aspects: Sequence[Dict[str, Any]],
    bodies: Dict[str, Dict[str, Any]], houses: Dict[int, Dict[str, Any]], rulers: Dict[str, Any],
    system: str, tradition_version: str,
) -> Dict[str, Any]:
    kind = rule["kind"]
    house_data = bool(profile.get("house_data_available"))
    evidence: List[Dict[str, str]] = []
    observed_evidence: List[Dict[str, str]] = []
    evaluation_note = ""
    applicable = True
    match_quality = "matched"
    if kind == "angle_available":
        angle = (chart.get("angles") or {}).get(rule["angle"])
        applicable = house_data and _longitude({"lon": angle}) is not None
        if applicable:
            evidence = [{"id": f"angle:{rule['angle']}", "label": f"Calculated {rule['angle'].upper()} angle"}]
    elif kind in {"ruler_available", "ruler_in_houses"}:
        house_num = str(rule.get("house") or rule.get("ruler_house"))
        if not house_data:
            applicable = False
            evaluation_note = "House-based ruler evidence is unavailable because birth-time-dependent houses were not calculated."
        else:
            ruler = rulers.get(house_num)
            applicable = bool(ruler and ruler.get("name") and (kind == "ruler_available" or isinstance(ruler.get("house"), int)))
            if applicable:
                ruler_house = ruler.get("house")
                observed_evidence = [{
                    "id": f"ruler:{house_num}",
                    "label": (
                        f"Calculated house {house_num} ruler: {ruler.get('name')} in "
                        f"{ruler.get('sign') or 'sign unavailable'}"
                        + (f" (house {ruler.get('house')})" if isinstance(ruler.get("house"), int) else "")
                    ),
                }]
                if kind == "ruler_available":
                    evidence = list(observed_evidence)
                elif isinstance(ruler_house, int) and ruler_house in rule["houses"]:
                    observed_evidence.append({"id": f"planet:{_name(ruler.get('name'))}", "label": f"{ruler.get('name')} occupies house {ruler_house}"})
                    evidence = list(observed_evidence)
                else:
                    match_quality = "non_prominent"
                    observed_evidence[0]["label"] += f"; signature emphasizes houses {', '.join(map(str, rule['houses']))}"
                    observed_evidence.append({"id": f"planet:{_name(ruler.get('name'))}", "label": f"{ruler.get('name')} occupies house {ruler_house}; signature emphasizes houses {', '.join(map(str, rule['houses']))}"})
            elif ruler and ruler.get("name"):
                evaluation_note = "The calculated house ruler is present, but its house placement is missing; this factor is not scored as absent."
                applicable = False
            else:
                evaluation_note = "The required house ruler was not available in the calculated chart data."
    elif kind == "house_lord_connection":
        house_numbers = [int(number) for number in rule.get("house_lord_houses") or rule.get("houses") or []]
        relevant_rulers = [rulers.get(str(number)) for number in house_numbers]
        complete = bool(house_numbers) and all(
            ruler and ruler.get("name") and isinstance(ruler.get("house"), int)
            for ruler in relevant_rulers
        )
        if not house_data:
            applicable = False
            evaluation_note = "House-lord links are unavailable because birth-time-dependent houses were not calculated."
        elif not complete:
            applicable = False
            evaluation_note = "One or more required house rulers or ruler placements are missing; this combination is not scored as absent."
        else:
            links = []
            seen_ruler_names = set()
            for source_house, ruler in zip(house_numbers, relevant_rulers):
                ruler_name = str(ruler.get("name"))
                ruler_name_key = _name(ruler_name)
                destination_house = ruler.get("house")
                if destination_house in house_numbers and destination_house != source_house:
                    link_key = (ruler_name_key, source_house, destination_house)
                    if link_key not in seen_ruler_names:
                        links.append((source_house, destination_house, ruler))
                        seen_ruler_names.add(link_key)

            observed_evidence = [
                {
                    "id": f"ruler:{number}",
                    "label": f"Calculated ruler of house {number}: {ruler.get('name')} in {ruler.get('sign') or 'sign unavailable'} (house {ruler.get('house')})",
                }
                for number, ruler in zip(house_numbers, relevant_rulers)
            ]
            linked_lords = {_name(ruler.get("name")) for _, _, ruler in links}
            minimum_linked_lords = max(1, int(rule.get("minimum_linked_lords", 1)))
            if len(linked_lords) >= minimum_linked_lords:
                match_quality = "matched"
                selected_links = links
            elif linked_lords:
                match_quality = "partial"
                selected_links = links
                evaluation_note = (
                    f"{len(linked_lords)} distinct house ruler(s) link this group; "
                    f"the selected rule looks for at least {minimum_linked_lords}."
                )
            else:
                match_quality = "non_prominent"
                selected_links = []
                evaluation_note = "No calculated house ruler occupies another house in this combination."

            evidence = []
            for source_house, destination_house, ruler in selected_links:
                ruler_name = str(ruler.get("name"))
                evidence.extend([
                    {
                        "id": f"ruler:{source_house}",
                        "label": f"Ruler of house {source_house} is {ruler_name}, placed in house {destination_house}",
                    },
                    {
                        "id": f"planet:{_name(ruler_name)}",
                        "label": f"Calculated {ruler_name} in house {destination_house} links houses {source_house} and {destination_house}",
                    },
                ])
    elif kind == "mc_ruler_in_houses":
        ruler = profile.get("midheaven_ruler") or {}
        applicable = bool(house_data and ruler.get("name") and isinstance(ruler.get("house"), int))
        if not house_data:
            evaluation_note = "Midheaven-ruler house evidence is unavailable because birth-time-dependent houses were not calculated."
        if applicable and ruler.get("house") in rule["houses"]:
            observed_evidence = [
                {"id": "angle:mc", "label": f"Midheaven in {profile.get('midheaven_sign')}"},
                {"id": "ruler:mc", "label": f"Midheaven ruler: {ruler.get('name')} in {ruler.get('sign')} (house {ruler.get('house')})"},
            ]
            evidence = list(observed_evidence)
        elif applicable:
            match_quality = "non_prominent"
            observed_evidence = [
                {"id": "angle:mc", "label": f"Calculated Midheaven in {profile.get('midheaven_sign') or 'sign unavailable'}"},
                {"id": "ruler:mc", "label": f"Midheaven ruler: {ruler.get('name')} in {ruler.get('sign')} (house {ruler.get('house')}); signature emphasizes houses {', '.join(map(str, rule['houses']))}"},
            ]
        elif house_data:
            evaluation_note = "The Midheaven ruler or its calculated placement was unavailable; this factor is not scored as absent."
    elif kind == "planet_in_houses":
        if not house_data:
            applicable = False
            evaluation_note = "Planet-in-house evidence is unavailable because birth-time-dependent houses were not calculated."
        else:
            requested = [bodies.get(_name(planet)) for planet in rule["planets"]]
            available = [body for body in requested if body]
            applicable = bool(available)
            with_house_data = [body for body in available if isinstance(body.get("house"), int)]
            if not with_house_data and available:
                applicable = False
                evaluation_note = "The relevant planet is calculated, but its house placement is missing; this factor is not scored as absent."
            matching = [body for body in with_house_data if body.get("house") in rule["houses"]]
            if matching:
                evidence = [
                    {
                        "id": f"planet:{_name(body.get('name'))}",
                        "label": (
                            f"{body.get('name')} in {body.get('sign') or 'sign unavailable'}, "
                            f"house {body.get('house')}"
                        ),
                    }
                    for body in matching
                ]
                observed_evidence = list(evidence)
            elif applicable:
                if len(with_house_data) != len(requested):
                    applicable = False
                    evaluation_note = "One or more candidate planets or house placements are missing; this factor cannot be ruled out."
                else:
                    match_quality = "non_prominent"
                observed_evidence = [
                    {
                        "id": f"planet:{_name(body.get('name'))}",
                        "label": (
                            f"{body.get('name')} in {body.get('sign') or 'sign unavailable'}, "
                            f"house {body.get('house')}; signature emphasizes houses "
                            f"{', '.join(map(str, rule['houses']))}"
                        ),
                    }
                    for body in with_house_data
                ]
    elif kind in {"hard_aspect_from", "aspect_pair", "aspect_to_ruler", "hard_aspect_to_ruler"}:
        if system == "vedic":
            applicable = False
            evaluation_note = "This method does not apply Western major-aspect rules to a Jyotisha chart."
        else:
            first = rule.get("source") or rule.get("p1")
            if kind in {"aspect_to_ruler", "hard_aspect_to_ruler"}:
                ruler_num = str(rule["ruler_house"])
                ruler = rulers.get(ruler_num) if house_data else None
                applicable = bool(ruler and ruler.get("name") and bodies.get(_name(first)) and bodies.get(_name(ruler.get("name"))))
                targets = [ruler.get("name")] if ruler else []
            else:
                targets = rule.get("targets") or [rule.get("p2")]
                applicable = bool(bodies.get(_name(first))) and any(bodies.get(_name(t)) for t in targets)
            if applicable:
                related_aspects = []
                for target in targets:
                    if not target:
                        continue
                    for aspect in aspects:
                        if not isinstance(aspect, dict) or {_name(aspect.get("p1")), _name(aspect.get("p2"))} != {_name(first), _name(target)}:
                            continue
                        try:
                            observed_orb = float(aspect.get("orb"))
                        except (TypeError, ValueError):
                            continue
                        if isfinite(observed_orb) and observed_orb >= 0:
                            related_aspects.append(aspect)
                related_aspects.sort(key=lambda item: float(item["orb"]))
                observed_evidence = [
                    {
                        "id": f"aspect:{_name(item.get('p1'))}:{_name(item.get('p2'))}:{item.get('type')}:{float(item.get('orb', 0)):.2f}",
                        "label": f"Calculated {item.get('p1')} {item.get('type')} {item.get('p2')}, orb {float(item.get('orb', 0)):.2f} degrees",
                    }
                    for item in related_aspects[:3]
                ]
                candidates = [
                    _aspect_matches(aspects, first, target, rule.get("aspects"), float(rule.get("max_orb", 6)))
                    for target in targets if target and bodies.get(_name(target))
                ]
                found = min((item for item in candidates if item), key=lambda item: float(item["orb"]), default=None)
                if found:
                    orb = float(found.get("orb", 0))
                    match_quality = "partial" if orb > 3 else "matched"
                    evidence = [{"id": f"aspect:{_name(found.get('p1'))}:{_name(found.get('p2'))}:{found.get('type')}:{orb:.2f}", "label": f"{found.get('p1')} {found.get('type')} {found.get('p2')}, orb {orb:.2f} degrees"}]
                    observed_evidence = list(evidence)
                else:
                    match_quality = "non_prominent"
                    if any(not bodies.get(_name(target)) for target in targets):
                        applicable = False
                    max_orb = float(rule.get("max_orb", 6))
                    allowed_types = ", ".join(rule.get("aspects") or ["any calculated major aspect"])
                    evaluation_note = f"No calculated {allowed_types} contact within the configured {max_orb:g}-degree orb rule was found for this factor."
                    # A negative aspect-rule result still needs auditable chart
                    # evidence. Cite the calculated positions used by the
                    # aspect search (and the ruler identity when applicable),
                    # rather than emitting an unsupported, fact-free claim.
                    for target in targets:
                        for body_name in (first, target):
                            body = bodies.get(_name(body_name)) if body_name else None
                            if not body:
                                continue
                            observed_evidence.append({
                                "id": f"planet:{_name(body.get('name'))}",
                                "label": (
                                    f"Calculated {body.get('name')} at "
                                    f"{body.get('sign') or 'sign unavailable'} "
                                    f"{body.get('lon', body.get('longitude', 'longitude unavailable'))} degrees"
                                ),
                            })
                        if kind in {"aspect_to_ruler", "hard_aspect_to_ruler"}:
                            ruler_num = str(rule["ruler_house"])
                            observed_evidence.append({
                                "id": f"ruler:{ruler_num}",
                                "label": f"Calculated ruler of house {ruler_num}: {target}",
                            })
            else:
                evaluation_note = "The required planet or house ruler is missing from calculated chart data; this aspect rule is not scored as absent."
    else:
        applicable = False
        evaluation_note = f"No evaluator is configured for rule kind {kind!r}; this rule was not assessed."
    if not applicable:
        match_quality = "not_applicable"
    rule_criteria = {
        key: value for key, value in rule.items()
        if key not in {"id", "title", "family", "weight", "priority", "house_reporting_priorities", "house_reporting_priority_rank", "rationale", "alternative_expression", "source_references", "polarity"}
    }
    source_reference_ids = list(rule.get("source_references") or ["library_method"])
    all_evidence = list(evidence) + list(observed_evidence)
    decision_conditions = []
    if match_quality in {"partial", "non_prominent", "not_applicable"} and evaluation_note:
        decision_conditions.append(evaluation_note)
    return {
        "rule_id": rule["id"], "title": rule["title"], "family": rule["family"],
        "polarity": rule.get("polarity", "support"), "weight": rule["weight"],
        "priority": rule.get("priority", "contextual"),
        "house_reporting_priorities": list(rule.get("house_reporting_priorities") or []),
        "house_reporting_priority_rank": rule.get("house_reporting_priority_rank", 0),
        "status": match_quality, "evidence": evidence, "observed_evidence": observed_evidence,
        "evaluation_note": evaluation_note, "traditional_rationale": rule["rationale"],
        "alternative_expression": rule.get("alternative_expression"),
        "reference_criteria": rule_criteria,
        "reference_ids": source_reference_ids,
        "tradition": tradition_version,
        **rule_execution_evidence(
            rule_id=rule["id"],
            status=match_quality,
            tradition=tradition_version,
            rule_version=MATCHER_VERSION,
            source_reference_ids=source_reference_ids,
            fact_ids=fact_ids_from_evidence(all_evidence),
            disqualifying_conditions=decision_conditions,
            enabled=match_quality != "not_applicable",
        ),
    }


def _assess(
    archetype_id: str, rules: Sequence[Dict[str, Any]], profile: Dict[str, Any], chart: Dict[str, Any],
    aspects: Sequence[Dict[str, Any]], system: str, tradition_version: str,
) -> Dict[str, Any]:
    bodies, houses, rulers = _chart_facts(profile, chart)
    evaluated = [_evaluate_rule(rule, profile, chart, aspects, bodies, houses, rulers, system, tradition_version) for rule in rules]
    # Western traditional sign dignity is a small modifier on already matched
    # supportive rules, never a standalone rule match. It is not used in the
    # Jyotisha matcher, whose dignity and strength conventions are separate.
    western_dignity_multipliers = {
        "exaltation": 1.10,
        "domicile": 1.10,
        "detriment": 0.90,
        "fall": 0.90,
        "neutral": 1.00,
    }


    if system == "western":
        ruler_by_house = {
            int(number): _name(ruler.get("name"))
            for number, ruler in rulers.items()
            if str(number).isdigit() and isinstance(ruler, dict) and ruler.get("name")
        }
        for indicator in evaluated:
            if indicator.get("polarity") != "support" or indicator.get("status") not in {"matched", "partial"}:
                continue
            linked_planets = set()
            for evidence in indicator.get("evidence") or []:
                reference = str(evidence.get("id") or "")
                parts = reference.split(":")
                if len(parts) >= 2 and parts[0] == "planet":
                    linked_planets.add(_name(parts[1]))
                elif len(parts) >= 2 and parts[0] == "ruler" and parts[1].isdigit():
                    linked = ruler_by_house.get(int(parts[1]))
                    if linked:
                        linked_planets.add(linked)
                elif len(parts) >= 4 and parts[0] == "aspect":
                    linked_planets.update({_name(parts[1]), _name(parts[2])})
            dignity_factors = []
            for planet_key in sorted(linked_planets):
                position = bodies.get(planet_key)
                sign = position.get("sign") if isinstance(position, dict) else None
                planet_name = next((name for name in ("Sun", "Moon", "Mercury", "Venus", "Mars", "Jupiter", "Saturn") if _name(name) == planet_key), None)
                if planet_name and sign:
                    condition = dignity_for(planet_name, str(sign))
                    multiplier = western_dignity_multipliers.get(condition)
                    if multiplier is not None:
                        dignity_factors.append({
                            "planet": planet_name,
                            "sign": sign,
                            "condition": condition,
                            "credit_multiplier": multiplier,
                            "calculation_reference": f"western_sign_dignity:{planet_key}:{condition}",
                        })
            if dignity_factors:
                average_multiplier = sum(item["credit_multiplier"] for item in dignity_factors) / len(dignity_factors)
                indicator["western_dignity_adjustment"] = {
                    "status": "applied_to_support_credit",
                    "linked_planets": dignity_factors,
                    "average_credit_multiplier": round(average_multiplier, 4),
                    "rubric_version": "western-sign-dignity-credit-1.0.0",
                    "used_for_alignment_score": True,
                    "limitation": "A modest product-level modifier to an existing supportive match; it is not a separate match or a measure of career success.",
                }
            else:
                indicator["western_dignity_adjustment"] = {
                    "status": "not_applied",
                    "reason": "No directly evidenced traditional planet with a configured sign dignity was linked to this supportive match.",
                    "rubric_version": "western-sign-dignity-credit-1.0.0",
                }
    applicable = [item for item in evaluated if item["status"] != "not_applicable"]
    support = [item for item in applicable if item["polarity"] == "support"]
    tensions = [item for item in applicable if item["polarity"] == "tension"]
    matched = [item for item in support if item["status"] == "matched"]
    partial = [item for item in support if item["status"] == "partial"]
    contrasting = [item for item in tensions if item["status"] in {"matched", "partial"}]
    non_prominent = [item for item in support if item["status"] == "non_prominent"]
    total_support = sum(item["weight"] for item in support)
    support_points = sum(
        item["weight"]
        * (1 if item["status"] == "matched" else .55 if item["status"] == "partial" else 0)
        * float((item.get("western_dignity_adjustment") or {}).get("average_credit_multiplier", 1.0))
        for item in support
    )
    tension_total = sum(item["weight"] for item in tensions)
    tension_points = sum(item["weight"] for item in contrasting)
    # A dignity bonus can increase partial-match credit, but a match ratio is
    # bounded at 1.0 and is never exposed as a probability of career success.
    support_ratio = min(1.0, support_points / total_support) if total_support else 0.0
    tension_ratio = tension_points / tension_total if tension_total else 0.0
    if not applicable or (
        not profile.get("house_data_available")
        and (len(applicable) < 2 or not matched and not partial)
    ):
        category = "insufficient_data"
    elif support_ratio >= .30 and tension_ratio >= .30 and abs(support_ratio - tension_ratio) <= .22:
        category = "mixed_indications"
    else:
        profession_specific_support = [
            item for item in support
            if item["status"] in {"matched", "partial"}
            and item.get("family") != "career_axis"
        ]
        distinct_support_calculations = set()
        for item in matched + partial:
            indicator_refs = [
                str(evidence.get("id"))
                for evidence in item.get("evidence") or []
                if evidence.get("id")
            ]
            planet_refs = [reference for reference in indicator_refs if reference.startswith("planet:")]
            distinct_support_calculations.update(planet_refs or [
                reference for reference in indicator_refs
                if reference.startswith(("angle:", "aspect:"))
            ])
        distinct_specific_rules = {item["rule_id"] for item in profession_specific_support}
        distinct_specific_families = {item["family"] for item in profession_specific_support}
        if (
            support_ratio >= .70
            and len(matched) >= 2
            and any(item["priority"] == "primary" for item in matched)
            and len(distinct_support_calculations) >= 2
            and len(distinct_specific_rules) >= 2
            and len(distinct_specific_families) >= 2
            and profession_specific_support
        ):
            category = "strong_symbolic_alignment"
        elif (
            support_ratio >= .38
            and len(distinct_specific_rules) >= 2
            and len(distinct_support_calculations) >= 2
        ):
            category = "moderate_symbolic_alignment"
        else:
            category = "limited_conventional_support"
    rationale = {
        "strong_symbolic_alignment": "Several traditional signs for this theme appear in the chart.",
        "moderate_symbolic_alignment": "Some traditional signs for this theme appear; other signs are less clear.",
        "mixed_indications": "The chart shows both supportive and challenging signs for this theme.",
        "limited_conventional_support": "Few traditional signs for this theme appear. This does not mean you cannot succeed.",
        "insufficient_data": "There is not enough reliable chart information to assess this theme using the selected method.",
    }[category]
    refs = list(dict.fromkeys(
        evidence["id"]
        for item in evaluated
        for evidence in (item.get("evidence") or []) + (item.get("observed_evidence") or [])
        if evidence.get("id")
    ))
    return {
        "archetype_id": archetype_id,
        "signature_version": SIGNATURE_VERSION,
        "matcher_version": MATCHER_VERSION,
        "tradition": tradition_version,
        "alignment_category": category,
        "alignment_rationale": rationale,
        "matched_indicators": matched,
        "partial_indicators": partial,
        "contrasting_indicators": contrasting,
        "non_prominent_indicators": non_prominent,
        "not_applicable_indicators": [item for item in evaluated if item["status"] == "not_applicable"],
        "evaluated_indicators": evaluated,
        "applicable_indicator_count": len(applicable),
        "matched_indicator_count": len(matched),
        "partial_indicator_count": len(partial),
        "contrasting_indicator_count": len(contrasting),
        "non_prominent_indicator_count": len(non_prominent),
        "evidence_count": len(refs),
        "calculation_references": refs,
        "internal_rubric": {
            "support_ratio": round(support_ratio, 3), "tension_ratio": round(tension_ratio, 3),
            "weights": "primary=3, secondary=2, contextual=1; exact indicators score 1, wider-orb indicators score 0.55; Western traditional sign dignity applies 1.10 for exaltation/domicile and 0.90 for detriment/fall to directly linked supportive-rule credit only",
            "western_dignity_rubric_version": "western-sign-dignity-credit-1.0.0" if system == "western" else None,
            "thresholds": "strong >=0.70 with at least two matches including a primary, two distinct planetary/chart calculations, two archetype-specific rules from distinct families; moderate >=0.38 with at least two archetype-specific matched/partial rules and two distinct planetary/chart calculations; mixed when support and tension >=0.30 and differ by <=0.22; otherwise limited",
        },
    }

def _chart_archetype_ranking(
    signature_map: Dict[str, Sequence[Dict[str, Any]]],
    profile: Dict[str, Any],
    chart: Dict[str, Any],
    aspects: Sequence[Dict[str, Any]],
    system: str,
    tradition_version: str,
) -> List[Dict[str, Any]]:
    """Rank broad symbolic archetypes from chart facts only, never user goals."""
    category_order = {
        "strong_symbolic_alignment": 0,
        "moderate_symbolic_alignment": 1,
        "mixed_indications": 2,
        "limited_conventional_support": 3,
        "insufficient_data": 4,
    }
    assessments = []
    for archetype_id, rules in sorted(signature_map.items()):
        if not rules:
            continue
        assessment = _assess(
            archetype_id, rules, profile, chart, aspects, system, tradition_version
        )
        evaluated = assessment.get("evaluated_indicators") or []
        assessments.append({
            "archetype_id": archetype_id,
            "title": CAREER_ARCHETYPES.get(archetype_id, {}).get("title", archetype_id),
            "alignment_category": assessment.get("alignment_category"),
            "evidence_strength": {
                "matched_rule_count": assessment.get("matched_indicator_count", 0),
                "partial_rule_count": assessment.get("partial_indicator_count", 0),
                "contrasting_rule_count": assessment.get("contrasting_indicator_count", 0),
                "non_prominent_rule_count": assessment.get("non_prominent_indicator_count", 0),
            },
            "matched_rule_ids": [item["rule_id"] for item in evaluated if item.get("status") == "matched" and item.get("polarity") == "support"],
            "partial_rule_ids": [item["rule_id"] for item in evaluated if item.get("status") == "partial" and item.get("polarity") == "support"],
            "contrasting_rule_ids": [item["rule_id"] for item in evaluated if item.get("status") in {"matched", "partial"} and item.get("polarity") == "tension"],
            "non_prominent_rule_ids": [item["rule_id"] for item in evaluated if item.get("status") == "non_prominent" and item.get("polarity") == "support"],
            "fact_ids": list(dict.fromkeys(
                fact_id for item in evaluated for fact_id in item.get("fact_ids_used") or []
            )),
        })
    assessments.sort(key=lambda item: (
        category_order.get(str(item.get("alignment_category")), 5),
        -int(item["evidence_strength"]["matched_rule_count"]),
        -int(item["evidence_strength"]["partial_rule_count"]),
        int(item["evidence_strength"]["contrasting_rule_count"]),
        -len(item["fact_ids"]),
        str(item["archetype_id"]),
    ))
    for position, item in enumerate(assessments, start=1):
        item["rank"] = position
    return assessments

def evaluate_career_signatures(
    normalized_context: Dict[str, Any], profile: Dict[str, Any], chart: Dict[str, Any],
    aspects: Sequence[Dict[str, Any]], system: str, interpretive_tradition: str = "traditional",
) -> Dict[str, Any]:
    """Compare the normalized user question with calculated chart evidence."""
    system = str(system or "").casefold()
    selected_tradition = str(interpretive_tradition or "traditional").casefold()
    if system == "vedic" and selected_tradition != "traditional":
        return {
            "status": "unsupported_interpretive_configuration",
            "signature_version": SIGNATURE_VERSION,
            "career_house_framework_version": CAREER_HOUSE_FRAMEWORK["version"],
            "career_planet_framework_version": CAREER_PLANET_FRAMEWORK["version"],
            "career_planet_condition_framework_version": PLANET_CONDITION_VERSION,
            "matcher_version": MATCHER_VERSION,
            "timing_method_id": None,
            "tradition": "Jyotisha / Vedic sidereal requested; incompatible modern Western method selected",
            "profession_archetype": normalized_context.get("target_career_archetypes") or [],
            "achievement_archetype": normalized_context.get("achievement_archetype") or [],
            "profession_assessments": [],
            "achievement_assessments": [],
            "profession_archetypes": normalized_context.get("target_career_archetypes") or [],
            "achievement_archetypes": normalized_context.get("achievement_archetype") or [],
            "chart_archetype_ranking": [],
            "chart_archetype_ranking_status": "unavailable_incompatible_interpretive_configuration",
            "chart_archetype_ranking_version": ARCHETYPE_RANKING_VERSION,
            "overall_profession_alignment": "insufficient_data",
            "alignment_category": "insufficient_data",
            "alignment_rationale": "The modern Western signature option cannot be applied to a Vedic chart. Select the Vedic tradition for a compatible reading.",
            "benchmark_comparison": {
                "status": "not_configured", "dataset_id": None, "dataset_version": None,
                "records_used": 0, "target_cohort": None, "comparison_cohort": None,
                "finding": None,
                "limitation": "No licensed, reliability-rated comparison dataset is configured.",
            },
            "interpretation_limits": ["A modern Western rule set was not mixed into this Vedic chart."],
        }
    if system == "vedic":
        signature_map, tradition = VEDIC_RULES, "Vedic sidereal astrology; planetary placements and house rulers"
        timing_method_id = "jyotisha_sidereal_traditional"
    elif system == "western":
        if selected_tradition == "modern":
            signature_map, tradition = WESTERN_MODERN_RULES, "Western tropical, modern symbolic layer explicitly selected"
            timing_method_id = "western_tropical_modern"
        else:
            signature_map, tradition = WESTERN_RULES, "Western tropical, traditional rulership"
            timing_method_id = "western_tropical_traditional"
    else:
        return {
            "status": "unsupported_chart_system",
            "profession_assessments": [],
            "achievement_assessments": [],
            "chart_archetype_ranking": [],
            "chart_archetype_ranking_status": "unavailable_unsupported_chart_system",
            "chart_archetype_ranking_version": ARCHETYPE_RANKING_VERSION,
            "signature_version": SIGNATURE_VERSION,
            "career_house_framework_version": CAREER_HOUSE_FRAMEWORK["version"],
            "career_planet_framework_version": CAREER_PLANET_FRAMEWORK["version"],
            "career_planet_condition_framework_version": PLANET_CONDITION_VERSION,
            "matcher_version": MATCHER_VERSION,
        }
    profession_ids = normalized_context.get("target_career_archetypes") or (
        (normalized_context.get("current_career_archetypes") or [])
        if not normalized_context.get("goal_supplied") else []
    )
    profession_assessments = []
    for archetype_id in profession_ids:
        rules = signature_map.get(archetype_id)
        if rules:
            assessment = _assess(archetype_id, rules, profile, chart, aspects, system, tradition)
            assessment["title"] = CAREER_ARCHETYPES.get(archetype_id, {}).get("title", archetype_id)
            profession_assessments.append(assessment)
    # Compare the stated current/target paths and any explicitly supplied
    # alternatives independently. This comparison is kept outside the primary
    # profession verdict so alternatives cannot change the user's goal result.
    comparison_assessments = []
    comparison_ids = normalized_context.get("comparison_career_archetypes") or []
    for archetype_id in comparison_ids:
        rules = signature_map.get(archetype_id)
        if not rules:
            continue
        assessment = _assess(archetype_id, rules, profile, chart, aspects, system, tradition)
        assessment["title"] = CAREER_ARCHETYPES.get(archetype_id, {}).get("title", archetype_id)
        comparison_assessments.append(assessment)
    achievement_assessments = []
    achievement_library = (
        VEDIC_ACHIEVEMENT_RULES if system == "vedic"
        else WESTERN_MODERN_ACHIEVEMENT_RULES if selected_tradition == "modern"
        else ACHIEVEMENT_RULES
    )
    for archetype_id in normalized_context.get("achievement_archetype") or []:
        config = achievement_library.get(archetype_id)
        if not config:
            continue
        achievement_rules = list(config["rules"])
        # Shared career-axis rules are resolved from this system's library so
        # that achievement scoring has the same tradition-specific evidence.
        common_ids = set(config.get("rule_ids") or [])
        if common_ids:
            for rules in signature_map.values():
                for rule in rules:
                    if rule["id"] in common_ids and all(existing["id"] != rule["id"] for existing in achievement_rules):
                        achievement_rules.insert(0, rule)
        assessment = _assess(archetype_id, achievement_rules, profile, chart, aspects, system, tradition)
        assessment["title"] = config["title"]
        achievement_assessments.append(assessment)
    # This chart-only comparison is deliberately independent of the supplied
    # profession, aspiration, history and horizon. Goal-specific assessments
    # remain separate below and are the only assessments used for the verdict.
    chart_archetype_ranking = _chart_archetype_ranking(
        signature_map, profile, chart, aspects, system, tradition
    )
    career_planet_context = _career_planet_context(
        profile, chart, aspects, system, selected_tradition
    )
    jyotisha_assessments = None
    if system == "vedic":
        # Reuse already-calculated placements, house angles, and sign-condition
        # records. No ephemeris or natal-chart calculation is repeated here.
        sign_conditions = {
            str(item.get("planet")): item.get("dignity_assessment") or {}
            for item in career_planet_context
            if isinstance(item, dict) and item.get("planet")
        }
        jyotisha_assessments = calculate_jyotisha_assessments(
            {**profile, "jyotisha_sign_conditions": sign_conditions}, chart
        )
        measures = jyotisha_assessments.get("planet_assessments") or {}
        for item in career_planet_context:
            if not isinstance(item, dict):
                continue
            diagnostic = measures.get(str(item.get("planet") or ""))
            if not isinstance(diagnostic, dict):
                continue
            advanced = item.setdefault("advanced_assessments", {})
            advanced["combustion"] = diagnostic.get("combustion") or advanced.get("combustion")
            advanced["shadbala"] = diagnostic.get("shadbala_components") or advanced.get("shadbala")
            advanced["planetary_war"] = diagnostic.get("graha_yuddha") or advanced.get("planetary_war")
            advanced["avasthas"] = diagnostic.get("avasthas") or advanced.get("avasthas")
            advanced["ashtakavarga"] = diagnostic.get("ashtakavarga") or advanced.get("ashtakavarga")
            item["functional_lordship"] = diagnostic.get("functional_lordship") or {}
            item["functional_beneficence"] = {
                "status": "not_assessed",
                "reason": "Calculated house ownership is available separately; a complete functional-beneficence judgment is not configured.",
            }
            if diagnostic.get("shadbala_components"):
                item["strength_assessment"] = diagnostic["shadbala_components"]
            combustion = diagnostic.get("combustion") or {}
            if combustion.get("status") == "calculated":
                item["solar_proximity"] = {
                    **(item.get("solar_proximity") or {}),
                    "combustion_status": combustion.get("classification"),
                    "combustion_threshold_degrees": combustion.get("threshold_degrees"),
                    "combustion_method_version": combustion.get("method_version"),
                    "calculation_reference": combustion.get("calculation_reference"),
                }
    _link_planet_context_to_assessments(
        career_planet_context,
        [
            *(("profession", item) for item in profession_assessments),
            *(("comparison", item) for item in comparison_assessments),
            *(("achievement", item) for item in achievement_assessments),
        ],
        profile,
    )
    chart_planet_facts = [
        {key: value for key, value in item.items() if key != "signature_rule_links"}
        for item in career_planet_context
    ]
    planet_method_key = (
        "jyotisha_sidereal_traditional" if system == "vedic"
        else "western_tropical_modern" if selected_tradition == "modern"
        else "western_tropical_traditional"
    )
    priority_indicators = []
    for scope, assessments in (("profession", profession_assessments), ("achievement", achievement_assessments)):
        for assessment in assessments:
            for status_key in ("matched_indicators", "partial_indicators", "contrasting_indicators", "non_prominent_indicators"):
                for indicator in assessment.get(status_key) or []:
                    tagged = dict(indicator)
                    tagged["assessment_scope"] = scope
                    tagged["archetype_id"] = assessment.get("archetype_id")
                    tagged["archetype_title"] = assessment.get("title")
                    priority_indicators.append(tagged)
    unique = {}
    for item in priority_indicators:
        current = unique.setdefault(item["rule_id"], dict(item, applies_to=[]))
        relation = {"scope": item["assessment_scope"], "archetype_id": item["archetype_id"], "title": item["archetype_title"]}
        if relation not in current["applies_to"]:
            current["applies_to"].append(relation)
        if item["polarity"] == "tension":
            current["status"] = item["status"]
    def indicator_order(item: Dict[str, Any]) -> Tuple[int, int, int, str]:
        status_rank = {
            "matched": 0 if item.get("polarity") == "support" else 2,
            "partial": 1 if item.get("polarity") == "support" else 3,
            "non_prominent": 4,
            "not_applicable": 5,
        }.get(item.get("status"), 6)
        return (
            status_rank,
            -int(item.get("house_reporting_priority_rank") or 0),
            -int(item.get("weight") or 0),
            str(item.get("title") or ""),
        )

    all_ranked = sorted(unique.values(), key=indicator_order)
    positive = [item for item in all_ranked if item.get("polarity") == "support" and item.get("status") in {"matched", "partial"}]
    contrasting_ranked = [item for item in all_ranked if item.get("polarity") == "tension" and item.get("status") in {"matched", "partial"}]
    less_prominent_ranked = [item for item in all_ranked if item.get("polarity") == "support" and item.get("status") == "non_prominent"]
    profession_positive = [item for item in positive if any(relation.get("scope") == "profession" for relation in item.get("applies_to") or [])]
    achievement_positive = [item for item in positive if any(relation.get("scope") == "achievement" for relation in item.get("applies_to") or [])]
    ranked = []
    for item in profession_positive[:2] + achievement_positive[:1] + contrasting_ranked[:1] + less_prominent_ranked[:1] + positive + all_ranked:
        if all(existing["rule_id"] != item["rule_id"] for existing in ranked):
            ranked.append(item)
        if len(ranked) == 5:
            break
    goal_available = bool(normalized_context.get("goal_supplied")) and bool(profession_ids or normalized_context.get("achievement_archetype"))
    if not goal_available:
        overall = "insufficient_data"
    elif profession_assessments:
        categories = [item["alignment_category"] for item in profession_assessments if item["alignment_category"] != "insufficient_data"]
        if not categories:
            overall = "insufficient_data"
        elif "mixed_indications" in categories or (
            any(value in categories for value in ("strong_symbolic_alignment", "moderate_symbolic_alignment"))
            and "limited_conventional_support" in categories
        ):
            overall = "mixed_indications"
        elif all(value == "strong_symbolic_alignment" for value in categories):
            overall = "strong_symbolic_alignment"
        elif any(value in categories for value in ("strong_symbolic_alignment", "moderate_symbolic_alignment")):
            overall = "moderate_symbolic_alignment"
        else:
            overall = "limited_conventional_support"
    else:
        overall = "insufficient_data"
    overall_rationale = {
        "strong_symbolic_alignment": "Several traditional signs for this career appear in the chart.",
        "moderate_symbolic_alignment": "Some traditional signs for this career appear; other signs are less clear.",
        "mixed_indications": "The chart shows both supportive and challenging signs for this career.",
        "limited_conventional_support": "Few traditional signs for this career appear. This does not mean you cannot succeed.",
        "insufficient_data": "There is not enough reliable chart information to assess this career using the selected method.",
    }[overall]
    if any(
        item.get("alignment_category") != "insufficient_data"
        for item in profession_assessments
    ):
        profession_assessment_status = "assessed"
    elif profession_assessments:
        profession_assessment_status = "insufficient_chart_data"
    elif not normalized_context.get("goal_supplied"):
        profession_assessment_status = "not_requested"
    elif achievement_assessments and not normalized_context.get("target_profession"):
        profession_assessment_status = "achievement_goal_only"
    else:
        # Keep rule coverage distinct from a weak or negative chart result.
        # An explicit occupation with no mapped profession assessment was not
        # evaluated by this rule set.
        profession_assessment_status = "not_assessed_rule_coverage"
    divisional_career_context = _divisional_career_context(profile, system)
    return {
        "status": "assessed" if goal_available else "insufficient_goal_context",
        "signature_version": SIGNATURE_VERSION,
        "career_house_framework_version": CAREER_HOUSE_FRAMEWORK["version"],
        "career_planet_framework_version": CAREER_PLANET_FRAMEWORK["version"],
        "career_planet_condition_framework_version": PLANET_CONDITION_VERSION,
        "career_planet_assessment_dimensions": CAREER_PLANET_FRAMEWORK["traditions"][planet_method_key]["assessment_dimensions"],
        "calculation_method": profile.get("calculation_method") or {},
        "matcher_version": MATCHER_VERSION,
        "timing_method_id": timing_method_id,
        "tradition": tradition,
        "career_house_context": _career_house_context(profile, chart),
        "career_planet_context": career_planet_context,
        "chart_planet_facts": chart_planet_facts,
        "jyotisha_assessments": jyotisha_assessments,
        "divisional_chart_framework": DIVISIONAL_CAREER_RULES,
        "divisional_career_context": divisional_career_context,
        "profession_archetype": profession_ids[0] if len(profession_ids) == 1 else list(profession_ids),
        "achievement_archetype": normalized_context.get("achievement_archetype") or [],
        "profession_archetypes": profession_ids,
        "achievement_archetypes": normalized_context.get("achievement_archetype") or [],
        "overall_profession_alignment": overall,
        "alignment_category": overall,
        "alignment_rationale": overall_rationale,
        "profession_assessments": profession_assessments,
        "profession_assessment_status": profession_assessment_status,
        "comparison_assessments": comparison_assessments,
        "achievement_assessments": achievement_assessments,
        "chart_archetype_ranking": chart_archetype_ranking,
        "chart_archetype_ranking_status": "calculated",
        "chart_archetype_ranking_version": ARCHETYPE_RANKING_VERSION,
        "matched_indicators": [item for assessment in profession_assessments for item in assessment["matched_indicators"]],
        "partial_indicators": [item for assessment in profession_assessments for item in assessment["partial_indicators"]],
        "contrasting_indicators": [item for assessment in profession_assessments for item in assessment["contrasting_indicators"]],
        "non_prominent_indicators": [item for assessment in profession_assessments for item in assessment["non_prominent_indicators"]],
        "ranked_key_indicators": ranked,
        "calculation_references": list(dict.fromkeys(
            reference for assessment in profession_assessments + achievement_assessments for reference in assessment.get("calculation_references") or []
        )),
        "benchmark_comparison": {
            "status": "not_configured", "dataset_id": None, "dataset_version": None,
            "records_used": 0, "target_cohort": None, "comparison_cohort": None,
            "astrological_system": system,
            "zodiac": "sidereal" if system == "vedic" else "tropical",
            "house_system": None, "compatibility_note": None, "finding": None,
            "limitation": "No licensed, reliability-rated comparison dataset is configured; no benchmark finding is available.",
        },
        "methodology_limit": "Symbolic correspondence within the named tradition only; not an estimate of ability, feasibility or real-world success.",
        "interpretation_limits": [
            "This assessment describes traditional symbolic correspondence; it is not a scientifically validated prediction.",
            "A limited or absent signature does not disqualify a person from a profession or achievement.",
            "No licensed, reliability-rated professional birth-chart comparison dataset is configured.",
        ],
    }


def evaluate_career_pathway_comparison(
    normalized_context: Dict[str, Any], profile: Dict[str, Any], chart: Dict[str, Any],
    aspects: Sequence[Dict[str, Any]], system: str, interpretive_tradition: str = "traditional",
) -> List[Dict[str, Any]]:
    """Compare chart evidence for organization-based work and independent business.

    This is a supplemental reading, separate from the user's selected career
    goal. It reuses the same calculated chart and the same deterministic
    signature matcher; it does not rank practical feasibility or success.
    """
    comparison = dict(normalized_context or {})
    comparison.update({
        "goal_supplied": True,
        "target_career_archetypes": [
            "organizational_employment",
            "business_entrepreneurship",
        ],
        "current_career_archetypes": [],
        "career_archetype": [
            "organizational_employment",
            "business_entrepreneurship",
        ],
        "achievement_archetype": [],
    })
    result = evaluate_career_signatures(
        comparison, profile, chart, aspects, system, interpretive_tradition
    )
    assessments_by_id = {
        str(item.get("archetype_id")): item
        for item in result.get("profession_assessments") or []
    }
    pathway_labels = {
        "organizational_employment": "Employment / organizational work",
        "business_entrepreneurship": "Entrepreneurship / independent business",
    }
    return [
        {
            **assessments_by_id.get(archetype_id, {
                "archetype_id": archetype_id,
                "title": CAREER_ARCHETYPES[archetype_id]["title"],
                "alignment_category": "insufficient_data",
                "alignment_rationale": "The selected chart system or required chart data is unavailable for this comparison.",
                "matched_indicators": [],
                "partial_indicators": [],
                "contrasting_indicators": [],
                "non_prominent_indicators": [],
                "calculation_references": [],
            }),
            "pathway_label": pathway_labels[archetype_id],
        }
        for archetype_id in ("organizational_employment", "business_entrepreneurship")
    ]

