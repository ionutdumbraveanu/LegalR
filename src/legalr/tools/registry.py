"""Deterministic matter context, conflict-of-interest screening, and registry tools."""

from __future__ import annotations

import difflib
import re
from datetime import UTC, datetime
from typing import Any

from google.adk.tools import ToolContext

from legalr.storage.base import MatterRecord
from legalr.storage.local_store import SQLiteRegistryStore

_LEGAL_SUFFIX_RE = re.compile(
    r"\b(?:s\.?r\.?l\.?|s\.?a\.?|s\.?c\.?|inc\.?|llc|ltd\.?|gmbh|pfa)\b",
    re.IGNORECASE,
)


def _normalize_party_name(name: str) -> str:
    cleaned = _LEGAL_SUFFIX_RE.sub("", name.lower())
    cleaned = re.sub(r"[^a-zăâîșț0-9\s]", " ", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def set_matter_context(
    persona: str = "in_house",
    language: str = "ro",
    jurisdiction_profile: str = "ro_eu",
    matter_id: str = "",
    tool_context: ToolContext | None = None,
) -> dict[str, Any]:
    """Set active persona, language, jurisdiction profile, and matter_id in ADK session state.

    Args:
        persona: Target legal persona (`in_house`, `law_firm`, or `solo`).
        language: Response language (`ro` or `en`).
        jurisdiction_profile: Jurisdiction ID (default `ro_eu`).
        matter_id: Optional active matter ID.

    Returns:
        Confirmed active context dictionary.
    """
    valid_personas = {"in_house", "law_firm", "solo"}
    valid_langs = {"ro", "en"}
    norm_persona = persona.lower().strip()
    norm_lang = language.lower().strip()

    if norm_persona not in valid_personas:
        norm_persona = "in_house"
    if norm_lang not in valid_langs:
        norm_lang = "en"

    ctx = {
        "persona": norm_persona,
        "language": norm_lang,
        "jurisdiction_profile": jurisdiction_profile.strip() or "ro_eu",
        "matter_id": matter_id.strip() or f"MAT-{datetime.now(UTC):%Y%m%d-%H%M%S}",
    }
    if tool_context is not None:
        for key, value in ctx.items():
            tool_context.state[key] = value
    return {"status": "ok", **ctx}


def _get_registry_store() -> SQLiteRegistryStore:
    return SQLiteRegistryStore()


def check_conflicts(
    party_names: list[str],
    matter_title: str = "",
) -> dict[str, Any]:
    """Deterministically screen party names against existing matters for conflicts of interest.

    Args:
        party_names: List of client and counterparty names to check.
        matter_title: Optional prospective matter description.

    Returns:
        Dict with `has_potential_conflict` flag and matched historical matters.
    """
    registry = _get_registry_store()
    existing_matters = registry.list_matters()
    matches: list[dict[str, Any]] = []

    normalized_inputs = [(raw, _normalize_party_name(raw)) for raw in party_names if raw.strip()]

    for matter in existing_matters:
        existing_parties = [matter.client_name, *matter.counterparties]
        for raw_in, norm_in in normalized_inputs:
            if not norm_in:
                continue
            for existing in existing_parties:
                norm_ex = _normalize_party_name(existing)
                if not norm_ex:
                    continue
                ratio = difflib.SequenceMatcher(None, norm_in, norm_ex).ratio()
                if norm_in == norm_ex or norm_in in norm_ex or norm_ex in norm_in or ratio >= 0.82:
                    matches.append(
                        {
                            "input_party": raw_in,
                            "matched_party": existing,
                            "similarity": round(ratio, 3),
                            "matter_id": matter.matter_id,
                            "matter_title": matter.title,
                            "matter_status": matter.status,
                        }
                    )

    return {
        "status": "ok",
        "checked_parties": party_names,
        "prospective_title": matter_title,
        "total_existing_matters": len(existing_matters),
        "has_potential_conflict": len(matches) > 0,
        "matches": matches,
    }


def register_matter(
    title: str,
    client_name: str,
    counterparties: list[str],
    matter_type: str,
    risk_tier: str = "MEDIUM",
    persona: str = "in_house",
    language: str = "ro",
    notes: str = "",
    tool_context: ToolContext | None = None,
) -> dict[str, Any]:
    """Register a triaged legal matter into the local registry. HITL-gated.

    Args:
        title: Concise matter title.
        client_name: Primary client or internal business unit.
        counterparties: Other parties involved.
        matter_type: Category (e.g., `NDA`, `MSA`, `DPA`, `Compliance`, `Research`, `DueDiligence`).
        risk_tier: `LOW`, `MEDIUM`, `HIGH`, or `CRITICAL`.
        persona: `in_house`, `law_firm`, or `solo`.
        language: `ro` or `en`.
        notes: Optional triage summary.

    Returns:
        Dict with created `matter_id` and stored fields.
    """
    registry = _get_registry_store()
    now = datetime.now(UTC)
    matter_id = (
        str(tool_context.state.get("matter_id", "")).strip()
        if tool_context is not None
        else ""
    ) or f"MAT-{now:%Y%m%d-%H%M%S}"

    record = MatterRecord(
        matter_id=matter_id,
        title=title,
        client_name=client_name,
        counterparties=counterparties,
        matter_type=matter_type,
        persona=persona,
        language=language,
        jurisdiction="ro_eu",
        risk_tier=risk_tier.upper(),
        status="OPEN",
        created_at=now.isoformat(),
        notes=notes,
    )
    registry.register_matter(record)

    if tool_context is not None:
        tool_context.state["matter_id"] = matter_id
        tool_context.state["intake_brief"] = {
            "matter_id": matter_id,
            "title": title,
            "client_name": client_name,
            "counterparties": counterparties,
            "matter_type": matter_type,
            "risk_tier": risk_tier.upper(),
        }

    return {
        "status": "ok",
        "matter_id": matter_id,
        "title": title,
        "risk_tier": risk_tier.upper(),
    }


def get_matter_summary(
    matter_id: str = "",
    tool_context: ToolContext | None = None,
) -> dict[str, Any]:
    """Retrieve current session state and/or persisted matter registry details.

    Args:
        matter_id: Optional matter ID; falls back to active session `matter_id`.

    Returns:
        Dict summarizing active session artifacts and persisted matter record if found.
    """
    registry = _get_registry_store()
    target_id = matter_id.strip()
    state_snapshot: dict[str, Any] = {}

    if tool_context is not None:
        if not target_id:
            target_id = str(tool_context.state.get("matter_id", "")).strip()
        state_snapshot = {
            "matter_id": target_id,
            "persona": tool_context.state.get("persona"),
            "language": tool_context.state.get("language"),
            "jurisdiction_profile": tool_context.state.get("jurisdiction_profile"),
            "active_documents": tool_context.state.get("active_documents", []),
            "has_intake_brief": bool(tool_context.state.get("intake_brief")),
            "has_contract_review": bool(tool_context.state.get("contract_review")),
            "has_legal_memo": bool(tool_context.state.get("legal_memo")),
            "has_dd_matrix": bool(tool_context.state.get("dd_matrix")),
            "has_compliance_report": bool(tool_context.state.get("compliance_report")),
            "has_draft_output": bool(tool_context.state.get("draft_output")),
        }

    record = registry.get_matter(target_id) if target_id else None
    persisted = (
        {
            "matter_id": record.matter_id,
            "title": record.title,
            "client_name": record.client_name,
            "counterparties": record.counterparties,
            "matter_type": record.matter_type,
            "risk_tier": record.risk_tier,
            "status": record.status,
            "created_at": record.created_at,
        }
        if record
        else None
    )
    return {"status": "ok", "session": state_snapshot, "registry_record": persisted}
