"""ADK after_agent callback: deterministic statutory citation and modification-date verification."""

from __future__ import annotations

from google.adk.agents.callback_context import CallbackContext
from google.genai import types

from legalr.config import get_settings
from legalr.tools.validators import extract_and_verify_citations


def _extract_last_agent_text(callback_context: CallbackContext) -> str:
    """Find the most recent text output authored by the current agent in session events."""
    session = getattr(callback_context, "session", None)
    events = getattr(session, "events", None) or []
    agent_name = callback_context.agent_name

    for event in reversed(events):
        if getattr(event, "author", None) != agent_name:
            continue
        content = getattr(event, "content", None)
        if content and getattr(content, "parts", None):
            texts = [p.text for p in content.parts if getattr(p, "text", None)]
            if texts:
                return "\n".join(texts)
    return ""


def after_agent_citation_check(
    callback_context: CallbackContext,
) -> types.Content | None:
    """Verify statutory/case citations and R4 modification dates against session state."""
    settings = get_settings()
    if not settings.guardrails.citation_verification_enabled:
        return None

    text = _extract_last_agent_text(callback_context)
    if not text.strip():
        return None

    grounded = list(callback_context.state.get("grounded_sources", []))
    registry = dict(callback_context.state.get("verified_law_registry", {}))
    report = extract_and_verify_citations(
        text,
        grounded_sources=grounded,
        verified_law_registry=registry,
    )
    callback_context.state["last_citation_audit"] = report

    warnings: list[str] = []

    if (
        not report["all_verified"]
        and report["unverified"]
        and "UNVERIFIED CITATIONS — REQUIRES LAWYER CHECK" not in text
    ):
        unverified_list = ", ".join(f"`{c}`" for c in report["unverified"])
        warnings.append(
            "> **[UNVERIFIED CITATIONS — REQUIRES LAWYER CHECK]**  \n"
            f"> Not grounded in session tool/search outputs: {unverified_list}. "
            "Verify directly on `legislatie.just.ro` or `eur-lex.europa.eu`."
        )

    if (
        settings.guardrails.require_modification_dates
        and report["missing_modification_dates"]
        and "UNVERIFIED MODIFICATION DATES — REQUIRES LAWYER CHECK" not in text
    ):
        missing_list = ", ".join(f"`{c}`" for c in report["missing_modification_dates"])
        warnings.append(
            "> **[UNVERIFIED MODIFICATION DATES — REQUIRES LAWYER CHECK]**  \n"
            f"> Missing confirmed `YYYY-MM-DD` modification date or explicit `UNVERIFIED` flag: {missing_list}. "
            "Confirm consolidation dates on `legislatie.just.ro` or `eur-lex.europa.eu`."
        )

    if not warnings:
        return None

    combined = f"{text.rstrip()}\n\n---\n\n" + "\n\n".join(warnings)
    return types.Content(role="model", parts=[types.Part(text=combined)])
