"""ADK before_model callback: deterministic PII masking and lawyer-supervision framing."""

from __future__ import annotations

from google.adk.agents.callback_context import CallbackContext
from google.adk.models import LlmRequest, LlmResponse
from google.genai import types

from legalr.config import get_settings, load_jurisdiction_profile
from legalr.tools.validators import mask_pii

_GUARDRAIL_MARKER = "[LEGALR_SUPERVISION_GUARDRAIL]"


def _append_system_guardrail(llm_request: LlmRequest, instruction_addition: str) -> None:
    """Append supervision and jurisdiction framing to LlmRequest.config.system_instruction."""
    current = llm_request.config.system_instruction
    if current is None:
        llm_request.config.system_instruction = instruction_addition
        return
    if isinstance(current, str):
        if _GUARDRAIL_MARKER not in current:
            llm_request.config.system_instruction = f"{current}\n\n{instruction_addition}"
        return
    if isinstance(current, types.Content):
        existing_text = " ".join(p.text or "" for p in (current.parts or []))
        if _GUARDRAIL_MARKER not in existing_text:
            parts = list(current.parts or [])
            parts.append(types.Part(text=f"\n\n{instruction_addition}"))
            llm_request.config.system_instruction = types.Content(role=current.role, parts=parts)
        return
    if isinstance(current, list):
        joined = " ".join(str(x) for x in current)
        if _GUARDRAIL_MARKER not in joined:
            llm_request.config.system_instruction = [*current, instruction_addition]


def before_model_guard(
    callback_context: CallbackContext,
    llm_request: LlmRequest,
) -> LlmResponse | None:
    """Mask sensitive Romanian/EU PII (CNP, IBAN) and enforce legal-supervision framing."""
    settings = get_settings()

    if settings.guardrails.pii_masking_enabled and llm_request.contents:
        redaction_totals = {"cnp": 0, "iban": 0}
        for content in llm_request.contents:
            if not content.parts:
                continue
            for part in content.parts:
                if part.text:
                    masked_text, counts = mask_pii(part.text)
                    if counts["cnp"] or counts["iban"]:
                        part.text = masked_text
                        redaction_totals["cnp"] += counts["cnp"]
                        redaction_totals["iban"] += counts["iban"]
        if redaction_totals["cnp"] or redaction_totals["iban"]:
            prev = dict(callback_context.state.get("pii_redactions", {}))
            callback_context.state["pii_redactions"] = {
                "cnp": prev.get("cnp", 0) + redaction_totals["cnp"],
                "iban": prev.get("iban", 0) + redaction_totals["iban"],
            }

    jurisdiction_id = str(
        callback_context.state.get("jurisdiction_profile")
        or settings.jurisdiction.default_profile
    )
    language = str(callback_context.state.get("language") or "en").lower()
    profile = load_jurisdiction_profile(jurisdiction_id)
    disclaimer = profile.disclaimers.get(language) or profile.disclaimers.get("en", "")

    guardrail_block = (
        f"{_GUARDRAIL_MARKER}\n"
        f"Active Jurisdiction: {profile.name} ({profile.legal_tradition}).\n"
        "Tool-First Rule: Always invoke deterministic LegalR tools (document parsing, date/deadline math, "
        "CNP/CUI/IBAN validation, conflict screening, playbook/template lookup) before reasoning.\n"
        "Zero-Fabrication Rule: Cite only statutes, articles, and clauses verified via tool/search outputs.\n"
        f"Supervision Framing: {disclaimer.strip()}"
    )
    _append_system_guardrail(llm_request, guardrail_block)
    return None
