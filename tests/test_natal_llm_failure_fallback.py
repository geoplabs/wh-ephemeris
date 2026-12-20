import asyncio
import json

import pytest

from api.jobs import render_report
from api.services import natal_report_llm
from api.services.llm_client import LLMUnavailableError


def _field() -> dict:
    return {
        "section": "05",
        "id": "summary",
        "label": "Summary",
        "kind": "summary",
        "draft": (
            "This natal summary brings several calculated placements together and explains how those verified factors "
            "may provide useful context for reflection, perspective, and thoughtful personal choices."
        ),
        "evidence": "This natal summary uses only calculated and verified chart factors.",
        "max_words": 20,
    }


def _response(text: str) -> str:
    return json.dumps({"items": [{"id": "05.summary", "text": text}]})


def test_natal_validation_retry_receives_range_and_latest_rejected_copy(monkeypatch):
    field = _field()
    candidates = [
        "Too short.",
        "This version has too many words because it keeps adding broad general context that is unnecessary for the "
        "reader and exceeds the requested maximum for this concise report summary by several words.",
        "Although the first edit was shortened, it still contains extra context about reflection, perspective, and "
        "personal choices that goes beyond the allowed report length.",
        "This summary connects the available chart themes and offers a grounded prompt for reflection and thoughtful personal consideration.",
    ]
    prompts: list[dict] = []

    async def fake_generate(**kwargs):
        payload = json.loads(kwargs["user_prompt"].split("\n\n", 1)[1])
        prompts.append(payload["items"][0])
        return _response(candidates[len(prompts) - 1]), "test-model"

    monkeypatch.setattr(natal_report_llm, "generate_section_text_with_metadata", fake_generate)
    result = asyncio.run(natal_report_llm.generate_natal_report_narratives([field]))

    assert result["05"]["summary"] == candidates[-1]
    assert prompts[0]["word_limit"] == {"minimum": 13, "maximum": 20}
    assert [item.get("previous_rejected_text") for item in prompts[1:]] == candidates[:3]
    assert all("between 13 and 20 words" in item["validation_note"] for item in prompts[1:])


def test_worker_falls_back_for_natal_narrative_validation_failure(monkeypatch):
    async def fail_validation(*_args, **_kwargs):
        raise natal_report_llm.NatalReportNarrativeValidationError("invalid output")

    monkeypatch.setattr(natal_report_llm, "generate_natal_report_narratives", fail_validation)

    narratives, used_fallback = render_report._natal_narratives_with_validation_fallback(
        [], {}, language="en", report_id="rpt_test"
    )

    assert narratives is None
    assert used_fallback is True


def test_worker_does_not_fallback_for_provider_failure(monkeypatch):
    async def fail_provider(*_args, **_kwargs):
        raise LLMUnavailableError("Provider unavailable")

    monkeypatch.setattr(natal_report_llm, "generate_natal_report_narratives", fail_provider)

    with pytest.raises(LLMUnavailableError, match="Provider unavailable"):
        render_report._natal_narratives_with_validation_fallback(
            [], {}, language="en", report_id="rpt_test"
        )
