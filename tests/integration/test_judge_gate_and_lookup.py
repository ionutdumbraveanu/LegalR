"""End-to-end ADK Runner integration tests for 3-iteration Judge Gate, live lookup, and HITL."""

from __future__ import annotations

import json
import os
from collections.abc import AsyncGenerator, Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
from google.adk.agents import LlmAgent
from google.adk.models import LlmRequest, LlmResponse
from google.adk.models.base_llm import BaseLlm
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.adk.tools.google_search_agent_tool import GoogleSearchAgentTool
from google.genai import types

import legalr.tools.search as search_mod
from legalr.agent import root_agent
from legalr.agents.compliance import compliance_agent
from legalr.agents.drafting import drafting_agent
from legalr.config import clear_settings_cache, get_settings
from legalr.workflows.contract_review import contract_review_pipeline
from legalr.workflows.legal_research import legal_research_pipeline


def _collect_agents(agent):
    yield agent
    for sub in getattr(agent, "sub_agents", []):
        yield from _collect_agents(sub)


class ScriptedLegalLlm(BaseLlm):
    """Deterministic scripted BaseLlm for testing ADK Runner loops, tool calls, and judge gates."""

    model: str = "gemini-2.5-flash"
    responder: Callable[[LlmRequest, list[LlmRequest]], LlmResponse]
    recorded_requests: list[LlmRequest] = []

    def model_post_init(self, __context: Any) -> None:
        self.recorded_requests = []

    async def generate_content_async(
        self,
        llm_request: LlmRequest,
        stream: bool = False,
    ) -> AsyncGenerator[LlmResponse, None]:
        del stream
        self.recorded_requests.append(llm_request)
        resp = self.responder(llm_request, self.recorded_requests)
        yield resp


def _patch_graph_models(monkeypatch: pytest.MonkeyPatch, target_agent: Any, fake_llm: BaseLlm) -> None:
    for agent in _collect_agents(target_agent):
        if isinstance(agent, LlmAgent):
            monkeypatch.setattr(agent, "model", fake_llm)
            for tool in getattr(agent, "tools", []) or []:
                if isinstance(tool, GoogleSearchAgentTool):
                    monkeypatch.setattr(tool.agent, "model", fake_llm)


def _sys_text(llm_request: LlmRequest) -> str:
    si = llm_request.config.system_instruction if llm_request.config else ""
    if isinstance(si, str):
        return si
    if isinstance(si, types.Content):
        return " ".join(p.text or "" for p in (si.parts or []))
    return str(si or "")


def _has_tool_response(llm_request: LlmRequest, tool_name: str) -> bool:
    for content in llm_request.contents or []:
        for part in content.parts or []:
            fr = getattr(part, "function_response", None)
            if fr is not None and fr.name == tool_name:
                return True
    return False


def _mock_legislatie_and_eurlex(monkeypatch: pytest.MonkeyPatch) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "legislatie.just.ro" in url:
            html = (
                "<html><body><h1>Legea nr. 287/2009 Codul Civil</h1>"
                "<div>Ultima modificare: 15.07.2024 | Modificat de Legea nr. 200/2024</div>"
                "<p>Art. 1355: Nu se poate exclude răspunderea pentru intenție sau culpă gravă.</p>"
                "</body></html>"
            )
            return httpx.Response(200, text=html)
        if "eur-lex.europa.eu" in url:
            html = (
                "<html><head><meta name='eli:version_date' content='2024-05-10'></head>"
                "<body><h1>Regulation (EU) 2016/679 (GDPR)</h1>"
                "<p>Art. 28 Processor obligations and Art. 33 72h notification.</p>"
                "</body></html>"
            )
            return httpx.Response(200, text=html)
        return httpx.Response(404, text="Not found")

    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(
        search_mod,
        "_HTTP_CLIENT_FACTORY",
        lambda timeout: httpx.Client(transport=transport, timeout=timeout, follow_redirects=False),
    )


async def _run_turn(
    runner: Runner,
    *,
    user_id: str,
    session_id: str,
    message: types.Content,
) -> list[Any]:
    events: list[Any] = []
    async for ev in runner.run_async(user_id=user_id, session_id=session_id, new_message=message):
        events.append(ev)
    return events


@pytest.mark.asyncio
async def test_valid_output_passes_judge_on_iteration_1(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings.storage, "audit_log_path", str(tmp_path / "audit.jsonl"))
    monkeypatch.setattr(settings.guardrails, "hitl_mode", "auto_approve_local")
    _mock_legislatie_and_eurlex(monkeypatch)

    judge_calls = 0

    def responder(req: LlmRequest, _history: list[LlmRequest]) -> LlmResponse:
        nonlocal judge_calls
        sys = _sys_text(req)
        if "Independent Legal Verification Judge" in sys:
            judge_calls += 1
            verdict = {
                "passed": True,
                "summary": "All citations grounded and latest modification dates verified.",
                "issues": [],
                "verified_citations": ["Art. 1355 Codul Civil"],
                "unverified_items": [],
            }
            return LlmResponse(
                content=types.Content(role="model", parts=[types.Part(text=json.dumps(verdict))])
            )

        if not _has_tool_response(req, "lookup_current_law"):
            return LlmResponse(
                content=types.Content(
                    role="model",
                    parts=[
                        types.Part(
                            function_call=types.FunctionCall(
                                id="fc-lookup-1",
                                name="lookup_current_law",
                                args={"statute_or_topic": "Codul Civil", "jurisdiction_id": "ro_eu"},
                            )
                        )
                    ],
                )
            )

        text = (
            "### Compliance Analysis\n"
            "According to Art. 1355 Codul Civil (Legea nr. 287/2009), "
            "source https://legislatie.just.ro/Public/DetaliiDocument/109884, "
            "Latest Modification Date: 2024-07-15, liability for willful misconduct or gross "
            "negligence cannot be excluded.\n\n"
            "[LAWYER SUPERVISION REQUIRED]"
        )
        return LlmResponse(content=types.Content(role="model", parts=[types.Part(text=text)]))

    fake_llm = ScriptedLegalLlm(responder=responder)
    _patch_graph_models(monkeypatch, compliance_agent, fake_llm)

    session_service = InMemorySessionService()
    await session_service.create_session(app_name="legalr_t", user_id="u1", session_id="s1")
    runner = Runner(app_name="legalr_t", agent=compliance_agent, session_service=session_service)

    events = await _run_turn(
        runner,
        user_id="u1",
        session_id="s1",
        message=types.Content(
            role="user", parts=[types.Part(text="Check Art. 1355 Codul Civil compliance.")]
        ),
    )

    text_events = [
        e for e in events if e.content and any(getattr(p, "text", None) for p in e.content.parts or [])
    ]
    assert len(text_events) == 1
    assert text_events[0].author == "compliance_agent"
    final_text = text_events[0].content.parts[0].text
    assert "[JUDGE VERIFICATION: PASSED (Iteration 1/3)]" in final_text
    assert "2024-07-15" in final_text
    assert judge_calls == 1

    session = await session_service.get_session(app_name="legalr_t", user_id="u1", session_id="s1")
    assert session is not None
    assert session.state["judge_passed"] is True
    assert session.state["judge_iteration"] == 1
    assert len(session.state["judge_history"]) == 1
    assert session.state["judge_remaining_findings"] == []
    assert session.state.get("_active_judge_gate") is None


@pytest.mark.asyncio
async def test_flawed_output_rejected_triggers_lookup_revision_and_passes_on_iter_2(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings.storage, "audit_log_path", str(tmp_path / "audit.jsonl"))
    monkeypatch.setattr(settings.guardrails, "hitl_mode", "auto_approve_local")
    _mock_legislatie_and_eurlex(monkeypatch)

    judge_calls = 0

    def responder(req: LlmRequest, _history: list[LlmRequest]) -> LlmResponse:
        nonlocal judge_calls
        sys = _sys_text(req)

        if "Step 1 of the Contract Review Pipeline" in sys:
            return LlmResponse(
                content=types.Content(
                    role="model",
                    parts=[types.Part(text="Clause 1: Limitation of liability excluding all damages.")],
                )
            )
        if "Step 2 of the Contract Review Pipeline" in sys:
            return LlmResponse(
                content=types.Content(
                    role="model",
                    parts=[types.Part(text="Clause 1 Risk: RED against Art. 1355 Codul Civil.")],
                )
            )
        if "Maker in the Contract Redline Refinement Loop" in sys:
            # Deliberately flawed draft: cites Art. 1355 Codul Civil with unbacked date & no lookup!
            bad_draft = (
                "### Contract Review\n"
                "Clause 1 violates Art. 1355 Codul Civil (Latest Modification Date: 2099-01-01).\n"
                "[LAWYER SUPERVISION REQUIRED]"
            )
            return LlmResponse(content=types.Content(role="model", parts=[types.Part(text=bad_draft)]))
        if "Checker in the Contract Redline Refinement Loop" in sys:
            if not _has_tool_response(req, "exit_loop"):
                return LlmResponse(
                    content=types.Content(
                        role="model",
                        parts=[types.Part(function_call=types.FunctionCall(id="fc-exit", name="exit_loop", args={}))],
                    )
                )
            return LlmResponse(
                content=types.Content(role="model", parts=[types.Part(text="Ready for judge.")])
            )
        if "Dedicated Contract Redline Reviser" in sys:
            if not _has_tool_response(req, "lookup_current_law"):
                return LlmResponse(
                    content=types.Content(
                        role="model",
                        parts=[
                            types.Part(
                                function_call=types.FunctionCall(
                                    id="fc-rev-lookup",
                                    name="lookup_current_law",
                                    args={"statute_or_topic": "Codul Civil", "jurisdiction_id": "ro_eu"},
                                )
                            )
                        ],
                    )
                )
            fixed = (
                "### Revised Contract Review\n"
                "Clause 1 violates Art. 1355 Codul Civil (Legea nr. 287/2009), "
                "https://legislatie.just.ro/Public/DetaliiDocument/109884, "
                "Latest Modification Date: 2024-07-15.\n\n"
                "[LAWYER SUPERVISION REQUIRED]"
            )
            return LlmResponse(content=types.Content(role="model", parts=[types.Part(text=fixed)]))

        if "Independent Legal Verification Judge" in sys:
            judge_calls += 1
            if judge_calls == 1:
                # Even if LLM judge mistakenly tried passed=True, deterministic override rejects 2099-01-01!
                verdict = {
                    "passed": True,
                    "summary": "Looks okay.",
                    "issues": [],
                    "verified_citations": [],
                    "unverified_items": [],
                }
            else:
                verdict = {
                    "passed": True,
                    "summary": "Revised report grounds Art. 1355 Codul Civil with confirmed date 2024-07-15.",
                    "issues": [],
                    "verified_citations": ["Art. 1355 Codul Civil"],
                    "unverified_items": [],
                }
            return LlmResponse(
                content=types.Content(role="model", parts=[types.Part(text=json.dumps(verdict))])
            )

        return LlmResponse(content=types.Content(role="model", parts=[types.Part(text="OK")]))

    fake_llm = ScriptedLegalLlm(responder=responder)
    _patch_graph_models(monkeypatch, contract_review_pipeline, fake_llm)

    session_service = InMemorySessionService()
    await session_service.create_session(app_name="legalr_cr", user_id="u1", session_id="s1")
    runner = Runner(
        app_name="legalr_cr",
        agent=contract_review_pipeline,
        session_service=session_service,
    )

    events = await _run_turn(
        runner,
        user_id="u1",
        session_id="s1",
        message=types.Content(
            role="user", parts=[types.Part(text="Review this liability exclusion clause.")]
        ),
    )

    final_texts = [
        e.content.parts[0].text
        for e in events
        if e.author == "contract_judge_gate"
        and e.content
        and e.content.parts
        and e.content.parts[0].text
    ]
    assert len(final_texts) == 1
    assert "[JUDGE VERIFICATION: PASSED (Iteration 2/3)]" in final_texts[0]
    assert "2024-07-15" in final_texts[0]
    assert judge_calls == 2

    session = await session_service.get_session(app_name="legalr_cr", user_id="u1", session_id="s1")
    assert session is not None
    assert session.state["judge_passed"] is True
    assert session.state["judge_iteration"] == 2
    assert len(session.state["judge_history"]) == 2
    assert session.state["judge_history"][0]["passed"] is False
    assert session.state["judge_history"][1]["passed"] is True
    assert "codul civil" in session.state["verified_law_registry"]


@pytest.mark.asyncio
async def test_persistent_flaw_stops_at_max_3_iterations_and_flags_handoff(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings.storage, "audit_log_path", str(tmp_path / "audit.jsonl"))

    judge_calls = 0

    def responder(req: LlmRequest, _history: list[LlmRequest]) -> LlmResponse:
        nonlocal judge_calls
        sys = _sys_text(req)
        if "Independent Legal Verification Judge" in sys:
            judge_calls += 1
            verdict = {
                "passed": False,
                "summary": f"Iteration {judge_calls}: OUG nr. 999/2026 is unverified.",
                "issues": [
                    {
                        "category": "unverified_citation",
                        "severity": "HIGH",
                        "description": "OUG nr. 999/2026 is not grounded in official portals.",
                        "fix_instruction": "Verify on legislatie.just.ro or remove.",
                    }
                ],
                "verified_citations": [],
                "unverified_items": ["OUG nr. 999/2026"],
            }
            return LlmResponse(
                content=types.Content(role="model", parts=[types.Part(text=json.dumps(verdict))])
            )

        bad = (
            "Draft relying on OUG nr. 999/2026 without verification.\n"
            "[LAWYER SUPERVISION REQUIRED]"
        )
        return LlmResponse(content=types.Content(role="model", parts=[types.Part(text=bad)]))

    fake_llm = ScriptedLegalLlm(responder=responder)
    _patch_graph_models(monkeypatch, compliance_agent, fake_llm)

    session_service = InMemorySessionService()
    await session_service.create_session(app_name="legalr_max3", user_id="u1", session_id="s1")
    runner = Runner(app_name="legalr_max3", agent=compliance_agent, session_service=session_service)

    events = await _run_turn(
        runner,
        user_id="u1",
        session_id="s1",
        message=types.Content(role="user", parts=[types.Part(text="Check OUG 999/2026.")]),
    )

    assert judge_calls == 3
    final_texts = [
        e.content.parts[0].text
        for e in events
        if e.author == "compliance_agent"
        and e.content
        and e.content.parts
        and e.content.parts[0].text
    ]
    assert len(final_texts) == 1
    out = final_texts[0]
    assert "**[JUDGE VERIFICATION: UNRESOLVED AFTER 3 ITERATIONS — HANDED OFF FOR LAWYER REVIEW]**" in out
    assert "Remaining Judge Findings" in out
    assert "Unverified Citations / Modification Dates" in out
    assert "OUG nr. 999/2026" in out
    assert "[LAWYER SUPERVISION REQUIRED]" in out

    session = await session_service.get_session(app_name="legalr_max3", user_id="u1", session_id="s1")
    assert session is not None
    assert session.state["judge_passed"] is False
    assert session.state["judge_iteration"] == 3
    assert len(session.state["judge_history"]) == 3
    assert len(session.state["judge_remaining_findings"]) >= 1
    assert "OUG nr. 999/2026" in session.state["judge_unverified_items"]


@pytest.mark.asyncio
async def test_coordinator_direct_reply_and_transfer_to_agent_passthrough(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings.storage, "audit_log_path", str(tmp_path / "audit.jsonl"))
    _mock_legislatie_and_eurlex(monkeypatch)

    # 1. Direct reply with persistent flaw -> after_model_coordinator_judge_gate runs max 3 iterations
    coord_judge_calls = 0

    def direct_fail_responder(req: LlmRequest, _history: list[LlmRequest]) -> LlmResponse:
        nonlocal coord_judge_calls
        sys = _sys_text(req)
        if "Independent Legal Verification Judge" in sys:
            coord_judge_calls += 1
            verdict = {
                "passed": False,
                "summary": "Unverified citation Legea nr. 777/2026.",
                "issues": [
                    {
                        "category": "missing_modification_date",
                        "severity": "HIGH",
                        "description": "Legea nr. 777/2026 lacks verified modification date.",
                        "fix_instruction": "Verify or mark UNVERIFIED.",
                    }
                ],
                "verified_citations": [],
                "unverified_items": ["Legea nr. 777/2026"],
            }
            return LlmResponse(
                content=types.Content(role="model", parts=[types.Part(text=json.dumps(verdict))])
            )
        return LlmResponse(
            content=types.Content(
                role="model",
                parts=[types.Part(text="Direct coordinator answer citing Legea nr. 777/2026.")],
            )
        )

    fake_llm_fail = ScriptedLegalLlm(responder=direct_fail_responder)
    _patch_graph_models(monkeypatch, root_agent, fake_llm_fail)

    session_service = InMemorySessionService()
    await session_service.create_session(app_name="legalr_coord", user_id="u1", session_id="s_fail")
    runner = Runner(app_name="legalr_coord", agent=root_agent, session_service=session_service)

    events = await _run_turn(
        runner,
        user_id="u1",
        session_id="s_fail",
        message=types.Content(role="user", parts=[types.Part(text="What does Legea 777/2026 say?")]),
    )
    assert coord_judge_calls == 3
    final_coord_text = [
        e.content.parts[0].text
        for e in events
        if e.author == "legal_coordinator" and e.content and e.content.parts and e.content.parts[0].text
    ][-1]
    assert "**[JUDGE VERIFICATION: UNRESOLVED AFTER 3 ITERATIONS — HANDED OFF FOR LAWYER REVIEW]**" in final_coord_text

    # 2. transfer_to_agent passes through coordinator untouched and runs sub-agent gate
    def transfer_responder(req: LlmRequest, _history: list[LlmRequest]) -> LlmResponse:
        sys = _sys_text(req)
        if "Independent Legal Verification Judge" in sys:
            return LlmResponse(
                content=types.Content(
                    role="model",
                    parts=[
                        types.Part(
                            text=json.dumps(
                                {
                                    "passed": True,
                                    "summary": "Intake brief verified.",
                                    "issues": [],
                                    "verified_citations": [],
                                    "unverified_items": [],
                                }
                            )
                        )
                    ],
                )
            )
        if "Intake & Triage Specialist" in sys:
            return LlmResponse(
                content=types.Content(
                    role="model",
                    parts=[types.Part(text="Intake Brief: No statutory citations needed. [LAWYER SUPERVISION REQUIRED]")],
                )
            )
        return LlmResponse(
            content=types.Content(
                role="model",
                parts=[
                    types.Part(
                        function_call=types.FunctionCall(
                            id="fc-xfer",
                            name="transfer_to_agent",
                            args={"agent_name": "intake_triage_agent"},
                        )
                    )
                ],
            )
        )

    fake_llm_xfer = ScriptedLegalLlm(responder=transfer_responder)
    _patch_graph_models(monkeypatch, root_agent, fake_llm_xfer)

    await session_service.create_session(app_name="legalr_coord", user_id="u1", session_id="s_xfer")
    xfer_events = await _run_turn(
        runner,
        user_id="u1",
        session_id="s_xfer",
        message=types.Content(role="user", parts=[types.Part(text="Start intake for Acme SRL.")]),
    )
    authors = [e.author for e in xfer_events]
    assert "intake_triage_agent" in authors
    final_xfer_text = [
        e.content.parts[0].text
        for e in xfer_events
        if e.author == "intake_triage_agent" and e.content and e.content.parts and e.content.parts[0].text
    ][-1]
    assert "[JUDGE VERIFICATION: PASSED (Iteration 1/3)]" in final_xfer_text


@pytest.mark.asyncio
async def test_hitl_pause_and_resume_judges_resumed_worker_reply(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings.storage, "audit_log_path", str(tmp_path / "audit.jsonl"))
    monkeypatch.setattr(settings.storage, "exports_dir", str(tmp_path / "exports"))
    monkeypatch.setattr(settings.guardrails, "hitl_mode", "interactive")
    _mock_legislatie_and_eurlex(monkeypatch)

    judge_calls = 0

    def responder(req: LlmRequest, _history: list[LlmRequest]) -> LlmResponse:
        nonlocal judge_calls
        sys = _sys_text(req)
        if "Independent Legal Verification Judge" in sys:
            judge_calls += 1
            return LlmResponse(
                content=types.Content(
                    role="model",
                    parts=[
                        types.Part(
                            text=json.dumps(
                                {
                                    "passed": True,
                                    "summary": "Resumed draft confirmation grounded and verified.",
                                    "issues": [],
                                    "verified_citations": ["Codul Civil"],
                                    "unverified_items": [],
                                }
                            )
                        )
                    ],
                )
            )

        if not _has_tool_response(req, "lookup_current_law"):
            return LlmResponse(
                content=types.Content(
                    role="model",
                    parts=[
                        types.Part(
                            function_call=types.FunctionCall(
                                id="fc-draft-lookup",
                                name="lookup_current_law",
                                args={"statute_or_topic": "Codul Civil", "jurisdiction_id": "ro_eu"},
                            )
                        )
                    ],
                )
            )

        if not _has_tool_response(req, "save_draft_document"):
            return LlmResponse(
                content=types.Content(
                    role="model",
                    parts=[
                        types.Part(
                            function_call=types.FunctionCall(
                                id="fc-save-draft",
                                name="save_draft_document",
                                args={
                                    "filename": "nda_draft.md",
                                    "content": "# NDA Draft\nGoverned by Codul Civil.\n",
                                },
                            )
                        )
                    ],
                )
            )

        return LlmResponse(
            content=types.Content(
                role="model",
                parts=[
                    types.Part(
                        text=(
                            "Draft `nda_draft.md` saved after lawyer confirmation. "
                            "Governed by Codul Civil (Legea nr. 287/2009), "
                            "https://legislatie.just.ro/Public/DetaliiDocument/109884, "
                            "Latest Modification Date: 2024-07-15.\n\n"
                            "[LAWYER SUPERVISION REQUIRED]"
                        )
                    )
                ],
            )
        )

    fake_llm = ScriptedLegalLlm(responder=responder)
    _patch_graph_models(monkeypatch, drafting_agent, fake_llm)

    session_service = InMemorySessionService()
    await session_service.create_session(app_name="legalr_hitl", user_id="u1", session_id="s_hitl")
    runner = Runner(app_name="legalr_hitl", agent=drafting_agent, session_service=session_service)

    # Turn 1: triggers HITL pause on save_draft_document
    turn1_events = await _run_turn(
        runner,
        user_id="u1",
        session_id="s_hitl",
        message=types.Content(role="user", parts=[types.Part(text="Draft and save NDA.")]),
    )
    confirm_fc_id = None
    for ev in turn1_events:
        for fc in ev.get_function_calls():
            if fc.name == "adk_request_confirmation":
                confirm_fc_id = fc.id
    assert confirm_fc_id is not None
    assert judge_calls == 0  # paused before judge ran

    sess_paused = await session_service.get_session(
        app_name="legalr_hitl", user_id="u1", session_id="s_hitl"
    )
    assert sess_paused is not None
    assert sess_paused.state.get("_active_judge_gate") is None

    # Turn 2: lawyer confirms -> ADK resumes drafting_worker -> after_model_worker_resume_judge_gate judges
    turn2_events = await _run_turn(
        runner,
        user_id="u1",
        session_id="s_hitl",
        message=types.Content(
            role="user",
            parts=[
                types.Part(
                    function_response=types.FunctionResponse(
                        id=confirm_fc_id,
                        name="adk_request_confirmation",
                        response={"confirmed": True},
                    )
                )
            ],
        ),
    )

    assert judge_calls == 1
    resumed_texts = [
        e.content.parts[0].text
        for e in turn2_events
        if e.content and e.content.parts and e.content.parts[0].text
    ]
    assert resumed_texts
    assert "[JUDGE VERIFICATION: PASSED (Iteration 1/3)]" in resumed_texts[-1]
    assert (tmp_path / "exports" / "nda_draft.md").exists()

    sess_done = await session_service.get_session(
        app_name="legalr_hitl", user_id="u1", session_id="s_hitl"
    )
    assert sess_done is not None
    assert sess_done.state["judge_passed"] is True
    assert sess_done.state["judge_iteration"] == 1


@pytest.mark.asyncio
async def test_hitl_resume_with_upstream_workflow_state_and_judge_revision_pass(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Regression: HITL resume on a workflow worker preserves upstream state keys across judge rejection & revision."""
    settings = get_settings()
    monkeypatch.setattr(settings.storage, "audit_log_path", str(tmp_path / "audit.jsonl"))
    monkeypatch.setattr(settings.storage, "exports_dir", str(tmp_path / "exports"))
    monkeypatch.setattr(settings.guardrails, "hitl_mode", "interactive")
    _mock_legislatie_and_eurlex(monkeypatch)

    judge_calls = 0
    reviser_tool_names: list[str] = []

    def responder(req: LlmRequest, _history: list[LlmRequest]) -> LlmResponse:
        nonlocal judge_calls
        sys = _sys_text(req)

        if "EU Law Researcher" in sys:
            return LlmResponse(
                content=types.Content(
                    role="model",
                    parts=[types.Part(text="EU Notes: GDPR Regulation (EU) 2016/679.")],
                )
            )
        if "Romanian Law Researcher" in sys:
            return LlmResponse(
                content=types.Content(
                    role="model",
                    parts=[types.Part(text="RO Notes: Codul Civil (Legea nr. 287/2009).")],
                )
            )
        if "Internal Precedent & Knowledge Researcher" in sys:
            return LlmResponse(
                content=types.Content(
                    role="model",
                    parts=[types.Part(text="Precedent Notes: Apply Art. 1355 Codul Civil.")],
                )
            )

        if "Independent Legal Verification Judge" in sys:
            judge_calls += 1
            if judge_calls == 1:
                verdict = {
                    "passed": False,
                    "summary": "Initial resumed memo lacks confirmed Codul Civil modification date.",
                    "issues": [
                        {
                            "category": "missing_modification_date",
                            "severity": "HIGH",
                            "description": "Codul Civil states unbacked date 2099-01-01.",
                            "fix_instruction": "Call lookup_current_law('Codul Civil') and cite confirmed date.",
                        }
                    ],
                    "verified_citations": [],
                    "unverified_items": ["Art. 1355 Codul Civil"],
                }
            else:
                verdict = {
                    "passed": True,
                    "summary": "Revised memo grounds Art. 1355 Codul Civil with 2024-07-15.",
                    "issues": [],
                    "verified_citations": ["Art. 1355 Codul Civil"],
                    "unverified_items": [],
                }
            return LlmResponse(
                content=types.Content(role="model", parts=[types.Part(text=json.dumps(verdict))])
            )

        if "Legal Memorandum Synthesizer" in sys:
            # Verify nested reviser received upstream research notes without KeyError and excluded export_report
            if "Judge Verification Rejected Draft" in sys:
                if req.tools_dict:
                    reviser_tool_names[:] = sorted(req.tools_dict.keys())
                if not _has_tool_response(req, "lookup_current_law"):
                    return LlmResponse(
                        content=types.Content(
                            role="model",
                            parts=[
                                types.Part(
                                    function_call=types.FunctionCall(
                                        id="fc-memo-rev-lookup",
                                        name="lookup_current_law",
                                        args={"statute_or_topic": "Codul Civil", "jurisdiction_id": "ro_eu"},
                                    )
                                )
                            ],
                        )
                    )
                assert "EU Notes: GDPR" in sys
                assert "RO Notes: Codul Civil" in sys
                assert "Precedent Notes: Apply Art. 1355" in sys
                return LlmResponse(
                    content=types.Content(
                        role="model",
                        parts=[
                            types.Part(
                                text=(
                                    "### Revised Legal Memo\n"
                                    "Exported `memo.md`. Under Art. 1355 Codul Civil (Legea nr. 287/2009), "
                                    "https://legislatie.just.ro/Public/DetaliiDocument/109884, "
                                    "Latest Modification Date: 2024-07-15.\n\n"
                                    "[LAWYER SUPERVISION REQUIRED]"
                                )
                            )
                        ],
                    )
                )

            if not _has_tool_response(req, "export_report"):
                return LlmResponse(
                    content=types.Content(
                        role="model",
                        parts=[
                            types.Part(
                                function_call=types.FunctionCall(
                                    id="fc-export-memo",
                                    name="export_report",
                                    args={
                                        "filename": "research_memo.md",
                                        "content": "# Research Memo\nDraft\n",
                                    },
                                )
                            )
                        ],
                    )
                )

            # Flawed first post-HITL response (unbacked modification date 2099-01-01)
            return LlmResponse(
                content=types.Content(
                    role="model",
                    parts=[
                        types.Part(
                            text=(
                                "### Legal Memo\n"
                                "Exported `research_memo.md`. Art. 1355 Codul Civil "
                                "(Latest Modification Date: 2099-01-01).\n\n"
                                "[LAWYER SUPERVISION REQUIRED]"
                            )
                        )
                    ],
                )
            )

        return LlmResponse(content=types.Content(role="model", parts=[types.Part(text="OK")]))

    fake_llm = ScriptedLegalLlm(responder=responder)
    _patch_graph_models(monkeypatch, legal_research_pipeline, fake_llm)

    session_service = InMemorySessionService()
    await session_service.create_session(app_name="legalr_lr_hitl", user_id="u1", session_id="s_lr")
    runner = Runner(
        app_name="legalr_lr_hitl",
        agent=legal_research_pipeline,
        session_service=session_service,
    )

    # Turn 1: fanout populates eu_research_notes, ro_research_notes, precedent_research_notes,
    # then memo_synthesizer pauses on export_report.
    turn1_events = await _run_turn(
        runner,
        user_id="u1",
        session_id="s_lr",
        message=types.Content(role="user", parts=[types.Part(text="Research Art. 1355 Codul Civil and export.")]),
    )
    confirm_fc_id = None
    for ev in turn1_events:
        for fc in ev.get_function_calls():
            if fc.name == "adk_request_confirmation":
                confirm_fc_id = fc.id
    assert confirm_fc_id is not None
    assert judge_calls == 0

    # Turn 2: lawyer approves export_report -> memo_synthesizer resumes -> emits flawed draft ->
    # after_model_worker_resume_judge_gate rejects on iter 1, revises with upstream state intact, passes on iter 2.
    turn2_events = await _run_turn(
        runner,
        user_id="u1",
        session_id="s_lr",
        message=types.Content(
            role="user",
            parts=[
                types.Part(
                    function_response=types.FunctionResponse(
                        id=confirm_fc_id,
                        name="adk_request_confirmation",
                        response={"confirmed": True},
                    )
                )
            ],
        ),
    )

    assert judge_calls == 2
    assert "export_report" not in reviser_tool_names
    assert "lookup_current_law" in reviser_tool_names
    resumed_texts = [
        e.content.parts[0].text
        for e in turn2_events
        if e.content and e.content.parts and e.content.parts[0].text
    ]
    assert resumed_texts
    assert "[JUDGE VERIFICATION: PASSED (Iteration 2/3)]" in resumed_texts[-1]
    assert "2024-07-15" in resumed_texts[-1]
    assert (tmp_path / "exports" / "research_memo.md").exists()

    sess_done = await session_service.get_session(
        app_name="legalr_lr_hitl", user_id="u1", session_id="s_lr"
    )
    assert sess_done is not None
    assert sess_done.state["judge_passed"] is True
    assert sess_done.state["judge_iteration"] == 2
    assert len(sess_done.state["judge_history"]) == 2
    assert "codul civil" in sess_done.state["verified_law_registry"]


@pytest.mark.asyncio
async def test_judge_disabled_mode_audits_without_looping(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clear_settings_cache()
    settings = get_settings()
    monkeypatch.setattr(settings.storage, "audit_log_path", str(tmp_path / "audit.jsonl"))
    monkeypatch.setattr(settings.judge, "enabled", False)

    judge_calls = 0

    def responder(req: LlmRequest, _history: list[LlmRequest]) -> LlmResponse:
        nonlocal judge_calls
        if "Independent Legal Verification Judge" in _sys_text(req):
            judge_calls += 1
        return LlmResponse(
            content=types.Content(
                role="model",
                parts=[types.Part(text="Output citing OUG 555/2026.")],
            )
        )

    fake_llm = ScriptedLegalLlm(responder=responder)
    _patch_graph_models(monkeypatch, compliance_agent, fake_llm)

    session_service = InMemorySessionService()
    await session_service.create_session(app_name="legalr_noloop", user_id="u1", session_id="s1")
    runner = Runner(app_name="legalr_noloop", agent=compliance_agent, session_service=session_service)

    events = await _run_turn(
        runner,
        user_id="u1",
        session_id="s1",
        message=types.Content(role="user", parts=[types.Part(text="Check OUG 555/2026.")]),
    )
    assert judge_calls == 0
    out = [
        e.content.parts[0].text
        for e in events
        if e.author == "compliance_agent" and e.content and e.content.parts and e.content.parts[0].text
    ][-1]
    assert "UNVERIFIED CITATIONS — REQUIRES LAWYER CHECK" in out
    assert "UNVERIFIED MODIFICATION DATES — REQUIRES LAWYER CHECK" in out
    assert "[LAWYER SUPERVISION REQUIRED]" in out


def _has_live_gemini_credentials() -> bool:
    if os.getenv("GOOGLE_API_KEY"):
        return True
    if os.getenv("GOOGLE_GENAI_USE_VERTEXAI", "").lower() in {"1", "true", "yes"}:
        return bool(os.getenv("GOOGLE_CLOUD_PROJECT"))
    return False


@pytest.mark.asyncio
async def test_live_gemini_and_official_portal_verification_optional() -> None:
    """Optional live endpoint check.

    Prerequisites when running live:
    - Set `GOOGLE_API_KEY` (or `GOOGLE_GENAI_USE_VERTEXAI=TRUE` + `GOOGLE_CLOUD_PROJECT` + ADC).
    - Ensure outbound HTTPS access to `generativelanguage.googleapis.com`, `legislatie.just.ro`,
      and `eur-lex.europa.eu`.
    """
    if not _has_live_gemini_credentials():
        pytest.skip(
            "Skipping live endpoint verification: set GOOGLE_API_KEY (or Vertex AI env + ADC) "
            "with outbound HTTPS access to official EU/RO legal portals."
        )

    session_service = InMemorySessionService()
    await session_service.create_session(app_name="legalr_live", user_id="u1", session_id="s_live")
    runner = Runner(app_name="legalr_live", agent=compliance_agent, session_service=session_service)
    events = await _run_turn(
        runner,
        user_id="u1",
        session_id="s_live",
        message=types.Content(
            role="user",
            parts=[
                types.Part(
                    text=(
                        "Verify GDPR Art. 33 72-hour breach notification requirement and include "
                        "official source URL and latest modification date."
                    )
                )
            ],
        ),
    )
    assert events
