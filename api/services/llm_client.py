"""Async OpenAI client wrapper for generating narrative text."""

from __future__ import annotations

import importlib
import os
import ssl
from typing import Optional

_openai_spec = importlib.util.find_spec("openai")
if _openai_spec:  # pragma: no cover - optional dependency
    from openai import AsyncOpenAI, DefaultAsyncHttpxClient
else:  # pragma: no cover - optional dependency
    AsyncOpenAI = None  # type: ignore


class LLMUnavailableError(RuntimeError):
    """Raised when the OpenAI client cannot be initialized."""


DEFAULT_OPENAI_MODEL = (
    os.getenv("DEFAULT_OPENAI_MODEL", "gpt-6-luna").strip() or "gpt-6-luna"
)
_GPT6_LUNA_CHAT_MODEL = "gpt-6-luna"
_GPT6_LUNA_REASONING_EFFORTS = {"none", "low", "medium", "high", "xhigh", "max"}


def chat_completion_model_options(
    model_name: str,
    max_tokens: int | None = None,
    *,
    temperature: float = 0.7,
    reasoning_effort: Optional[str] = None,
) -> dict[str, object]:
    """Return Chat Completions options compatible with the selected model."""
    if model_name.strip().lower() == _GPT6_LUNA_CHAT_MODEL:
        # GPT-6 Luna supports Chat Completions with reasoning_effort="none".
        # extra_body keeps this usable with the OpenAI SDK version pinned in Docker.
        effort = (
            reasoning_effort
            if reasoning_effort is not None
            else os.getenv("OPENAI_REASONING_EFFORT", "none")
        ).strip().lower() or "none"
        if effort not in _GPT6_LUNA_REASONING_EFFORTS:
            allowed = ", ".join(sorted(_GPT6_LUNA_REASONING_EFFORTS))
            raise LLMUnavailableError(
                f"Invalid OPENAI_REASONING_EFFORT={effort!r}; expected one of: {allowed}"
            )
        extra_body: dict[str, object] = {"reasoning_effort": effort}
        if max_tokens is not None:
            # Newer reasoning models use max_completion_tokens. Forward the
            # caller's per-request limit; this wrapper does not impose a cap.
            extra_body["max_completion_tokens"] = max_tokens
        options: dict[str, object] = {"extra_body": extra_body}
        # Reasoning effort above "none" is incompatible with temperature.
        if effort == "none":
            options["temperature"] = temperature
        return options
    options = {"temperature": temperature}
    if max_tokens is not None:
        options["max_tokens"] = max_tokens
    return options


def _client() -> AsyncOpenAI:
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        raise LLMUnavailableError("OPENAI_API_KEY is not configured")
    if AsyncOpenAI is None:
        raise LLMUnavailableError("openai package is not installed")
    
    # Optional: Organization ID for team/organization accounts
    org_id = os.getenv("OPENAI_ORG_ID")
    
    # Set a longer timeout for complex requests (default is 600 seconds / 10 minutes)
    timeout = float(os.getenv("OPENAI_TIMEOUT", "600"))
    
    # Honour the OS certificate store (including managed Windows roots) while
    # keeping full TLS verification. Certifi alone can miss enterprise roots.
    http_client = DefaultAsyncHttpxClient(verify=ssl.create_default_context())
    return AsyncOpenAI(api_key=api_key, organization=org_id or None, timeout=timeout, http_client=http_client)


async def generate_section_text_with_metadata(
    system_prompt: str, user_prompt: str, max_tokens: int = 800, model: Optional[str] = None,
    *, response_format: Optional[dict] = None, reasoning_effort: Optional[str] = None,
) -> tuple[str, str]:
    """Generate text and return the model ID reported by the API."""

    client = _client()
    model_name = model or os.getenv("OPENAI_MODEL") or DEFAULT_OPENAI_MODEL
    try:
        result = await client.chat.completions.create(
            model=model_name,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            **({"response_format": response_format} if response_format else {}),
            **chat_completion_model_options(
                model_name,
                max_tokens=max_tokens,
                temperature=0.7,
                reasoning_effort=reasoning_effort,
            ),
        )
    except Exception as exc:  # pragma: no cover - network interaction
        # Provide more specific error messages
        error_msg = str(exc)
        error_type = type(exc).__name__
        
        if "rate_limit" in error_msg.lower():
            raise LLMUnavailableError(f"OpenAI rate limit exceeded: {error_msg}") from exc
        elif "invalid_api_key" in error_msg.lower() or "authentication" in error_msg.lower():
            raise LLMUnavailableError(f"Invalid OpenAI API key: {error_msg}") from exc
        elif "timeout" in error_msg.lower() or "timed out" in error_msg.lower() or error_type == "TimeoutError":
            timeout_val = os.getenv("OPENAI_TIMEOUT", "600")
            raise LLMUnavailableError(
                f"OpenAI API error: Request timed out. "
                f"Current timeout: {timeout_val}s. "
                f"Consider increasing OPENAI_TIMEOUT environment variable."
            ) from exc
        elif "insufficient_quota" in error_msg.lower():
            raise LLMUnavailableError(f"OpenAI quota exceeded: {error_msg}") from exc
        else:
            raise LLMUnavailableError(f"OpenAI API error: {error_msg}") from exc
    finally:
        await client.close()

    content = result.choices[0].message.content if result.choices else ""
    return (content or "").strip(), str(getattr(result, "model", model_name))


async def generate_section_text(
    system_prompt: str, user_prompt: str, max_tokens: int = 800, model: Optional[str] = None
) -> str:
    """Generate text for a report section using the OpenAI chat completions API."""
    text, _ = await generate_section_text_with_metadata(
        system_prompt=system_prompt,
        user_prompt=user_prompt,
        max_tokens=max_tokens,
        model=model,
    )
    return text
