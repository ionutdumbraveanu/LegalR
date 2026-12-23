"""Unit tests for SQLite matter registry, conflict checks, and ADK callbacks."""

import json
from pathlib import Path
from types import SimpleNamespace

from google.adk.models import LlmRequest, LlmResponse
from google.adk.tools.tool_confirmation import ToolConfirmation
from google.genai import types

from legalr.callbacks.audit_log import (
    after_model_token_usage_log,
    after_tool_audit_log,
    estimate_llm_cost_usd,
    resolve_model_pricing,
    simulate_google_suite_costs,
)
from legalr.callbacks.citation_check import after_agent_citation_check
from legalr.callbacks.hitl_gate import before_tool_hitl_gate
from legalr.callbacks.pii_guard import before_model_guard
from legalr.config import get_settings
from legalr.tools.registry import check_conflicts, register_matter
from legalr.tools.validators import _CNP_WEIGHTS


def _make_valid_cnp(prefix12: str = "190010140001") -> str:
    total = sum(int(d) * w for d, w in zip(prefix12, _CNP_WEIGHTS, strict=True))
    rem = total % 11
    check = 1 if rem == 10 else rem
    return f"{prefix12}{check}"


def test_registry_and_conflict_check(tmp_path: Path, monkeypatch) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings.storage, "registry_db_path", str(tmp_path / "matters.db"))
    reg = register_matter(
        title="Vendor NDA Review",
        client_name="AlphaTech Solutions S.R.L.",
        counterparties=["CloudVendor Inc."],
        matter_type="NDA",
        risk_tier="HIGH",
    )
    assert reg["status"] == "ok"

    # Should match ignoring corporate suffix S.R.L. / Inc.
    conflict = check_conflicts(["AlphaTech Solutions", "NewCo SRL"])
    assert conflict["has_potential_conflict"] is True
    assert conflict["matches"][0]["matched_party"] == "AlphaTech Solutions S.R.L."

    clear = check_conflicts(["Completely Unrelated S.A."])
    assert clear["has_potential_conflict"] is False


def test_before_model_guard_masks_pii_and_adds_framing() -> None:
    cnp = _make_valid_cnp()
    ctx = SimpleNamespace(state={"language": "ro", "jurisdiction_profile": "ro_eu"})
    req = LlmRequest(
        model="gemini-2.5-flash",
        contents=[types.Content(role="user", parts=[types.Part(text=f"Verifica CNP {cnp}")])],
    )
    res = before_model_guard(ctx, req)
    assert res is None
    assert cnp not in req.contents[0].parts[0].text
    assert "[CNP_REDACTED_1]" in req.contents[0].parts[0].text
    assert ctx.state["pii_redactions"]["cnp"] == 1
    assert "NECESITĂ VALIDARE JURIDICĂ" in str(req.config.system_instruction)


def test_hitl_gate_interactive_and_confirmation(monkeypatch) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings.guardrails, "hitl_mode", "interactive")

    confirmations = []

    class FakeCtx:
        def __init__(self, tool_confirmation=None):
            self.state = {}
            self.function_call_id = "fc-123"
            self.tool_confirmation = tool_confirmation

        def request_confirmation(self, *, hint=None, payload=None):
            confirmations.append((hint, payload))

    tool = SimpleNamespace(name="save_draft_document")

    # 1. First call without confirmation pauses and calls request_confirmation
    pending = before_tool_hitl_gate(tool, {"filename": "nda.md"}, FakeCtx())
    assert pending is not None
    assert pending["status"] == "pending_lawyer_approval"
    assert len(confirmations) == 1

    # 2. Rejected confirmation returns rejection dict
    rejected = before_tool_hitl_gate(
        tool, {"filename": "nda.md"}, FakeCtx(ToolConfirmation(confirmed=False))
    )
    assert rejected is not None
    assert rejected["status"] == "rejected_by_lawyer"

    # 3. Confirmed lets tool execute (returns None)
    allowed = before_tool_hitl_gate(
        tool, {"filename": "nda.md"}, FakeCtx(ToolConfirmation(confirmed=True))
    )
    assert allowed is None


def test_after_agent_citation_check_flags_unverified() -> None:
    ungrounded_event = SimpleNamespace(
        author="memo_synthesizer",
        content=types.Content(
            role="model",
            parts=[types.Part(text="Potrivit OUG 888/2099, obligația este nulă.")],
        ),
    )
    ctx = SimpleNamespace(
        agent_name="memo_synthesizer",
        state={"grounded_sources": ["Codul Civil Legea 287/2009"]},
        session=SimpleNamespace(events=[ungrounded_event]),
    )
    amended = after_agent_citation_check(ctx)
    assert amended is not None
    assert "UNVERIFIED CITATIONS" in amended.parts[0].text
    assert "OUG 888/2099" in amended.parts[0].text


def test_after_tool_audit_log_writes_jsonl(tmp_path: Path, monkeypatch) -> None:
    settings = get_settings()
    log_file = tmp_path / "audit.jsonl"
    monkeypatch.setattr(settings.storage, "audit_log_path", str(log_file))

    ctx = SimpleNamespace(agent_name="intake_triage_agent", state={"matter_id": "MAT-TEST"})
    tool = SimpleNamespace(name="validate_cui")
    res = after_tool_audit_log(tool, {"cui": "RO123"}, ctx, {"status": "ok"})
    assert res is None
    assert log_file.exists()
    content = log_file.read_text(encoding="utf-8")
    assert "MAT-TEST" in content
    assert "validate_cui" in content
    assert "RO123" not in content  # hashed rather than logged raw


def test_after_model_token_usage_log_and_cost_estimation(tmp_path: Path, monkeypatch) -> None:
    settings = get_settings()
    log_file = tmp_path / "audit.jsonl"
    monkeypatch.setattr(settings.storage, "audit_log_path", str(log_file))

    ctx = SimpleNamespace(agent_name="playbook_reviewer", state={"matter_id": "MAT-COST"})

    # Partial streaming chunks should be skipped to avoid double-counting.
    partial_resp = LlmResponse(
        model_version="gemini-2.5-flash-001",
        partial=True,
        usage_metadata=types.GenerateContentResponseUsageMetadata(
            prompt_token_count=1000,
            candidates_token_count=100,
            total_token_count=1100,
        ),
    )
    assert after_model_token_usage_log(ctx, partial_resp) is None
    assert not log_file.exists()

    # Final response should log token counts, grounding query count, and estimated USD cost.
    final_resp = LlmResponse(
        model_version="gemini-2.5-flash-001",
        usage_metadata=types.GenerateContentResponseUsageMetadata(
            prompt_token_count=10_000,
            cached_content_token_count=2_000,
            candidates_token_count=1_500,
            thoughts_token_count=500,
            total_token_count=12_000,
        ),
        grounding_metadata=types.GroundingMetadata(
            web_search_queries=["site:legislatie.just.ro codul civil art 1355"]
        ),
    )
    assert after_model_token_usage_log(ctx, final_resp) is None
    assert log_file.exists()

    lines = [json.loads(line) for line in log_file.read_text(encoding="utf-8").splitlines()]
    assert len(lines) == 1
    rec = lines[0]
    assert rec["event_type"] == "llm_usage"
    assert rec["matter_id"] == "MAT-COST"
    assert rec["pricing_profile"] == "gemini-2.5-flash"
    assert rec["prompt_tokens"] == 10_000
    assert rec["cached_tokens"] == 2_000
    assert rec["output_tokens"] == 1_500
    assert rec["thoughts_tokens"] == 500
    assert rec["grounding_search_queries"] == 1
    # Uncached input: 8k * 0.30/1M = 0.0024; cached: 2k * 0.03/1M = 0.00006; out+thoughts: 2k * 2.50/1M = 0.005
    assert rec["estimated_cost_usd"] == 0.00746

    summary = ctx.state["token_usage_summary"]
    assert summary["llm_calls"] == 1
    assert summary["total_tokens"] == 12_000
    assert summary["estimated_cost_usd"] == 0.00746
    assert summary["by_agent"]["playbook_reviewer"]["llm_calls"] == 1


def test_model_pricing_resolution_and_google_suite_simulation() -> None:
    assert resolve_model_pricing("models/gemini-2.5-flash-lite-001")[0] == "gemini-2.5-flash-lite"
    assert resolve_model_pricing("gemini-3.1-pro-preview")[0] == "gemini-3.1-pro"

    # Long-context (>200K) Pro pricing kicks in automatically
    short_pro = estimate_llm_cost_usd("gemini-2.5-pro", prompt_tokens=100_000, output_tokens=1_000)
    long_pro = estimate_llm_cost_usd("gemini-2.5-pro", prompt_tokens=250_000, output_tokens=1_000)
    assert long_pro > short_pro * 4

    sim = simulate_google_suite_costs(request_counts=(100, 1_000, 10_000))
    assert sim["gemini-2.5-flash-lite"]["per_request_usd"] < sim["gemini-2.5-flash"]["per_request_usd"]
    assert sim["gemini-2.5-flash"]["per_request_usd"] < sim["gemini-2.5-pro"]["per_request_usd"]
    assert sim["gemini-2.5-pro"]["per_request_usd"] < sim["gemini-3.1-pro"]["per_request_usd"]
    assert "hybrid_tiered (2.5-lite/flash/pro)" in sim
