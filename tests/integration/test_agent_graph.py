"""Integration tests verifying the full LegalR ADK multi-agent topology."""

from google.adk.agents import LlmAgent, LoopAgent, ParallelAgent, SequentialAgent
from google.adk.cli.utils.agent_loader import AgentLoader
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.adk.tools import FunctionTool
from google.adk.tools.google_search_agent_tool import GoogleSearchAgentTool

import legalr.tools as tools_mod
from legalr.agent import root_agent
from legalr.agents.judge import (
    JudgeVerificationGate,
    after_model_coordinator_judge_gate,
    after_model_worker_resume_judge_gate,
)
from legalr.callbacks.audit_log import after_model_token_usage_log
from legalr.config import get_settings


def _after_model_callbacks(agent: LlmAgent) -> list:
    cb = agent.after_model_callback
    if cb is None:
        return []
    return cb if isinstance(cb, list) else [cb]


def _collect_agents(agent):
    yield agent
    for sub in getattr(agent, "sub_agents", []):
        yield from _collect_agents(sub)


def _tool_names(agent: LlmAgent) -> set[str]:
    names: set[str] = set()
    for tool in getattr(agent, "tools", []) or []:
        if hasattr(tool, "name"):
            names.add(str(tool.name))
        elif hasattr(tool, "__name__"):
            names.add(str(tool.__name__))
        else:
            names.add(str(tool))
    return names


def test_root_agent_topology_and_unique_names() -> None:
    assert root_agent.name == "legal_coordinator"
    all_agents = list(_collect_agents(root_agent))
    names = [a.name for a in all_agents]

    assert len(names) == len(set(names)), f"Duplicate agent names found: {names}"
    assert set(names) >= {
        "legal_coordinator",
        "intake_triage_agent",
        "intake_triage_worker",
        "intake_judge_agent",
        "contract_review_pipeline",
        "contract_judge_gate",
        "redline_reviser",
        "contract_judge_agent",
        "legal_research_pipeline",
        "research_judge_gate",
        "research_judge_agent",
        "due_diligence_pipeline",
        "dd_judge_gate",
        "dd_judge_agent",
        "compliance_agent",
        "compliance_worker",
        "compliance_judge_agent",
        "drafting_agent",
        "drafting_worker",
        "drafting_judge_agent",
    }


def test_workflow_types_and_callbacks_wired() -> None:
    by_name = {a.name: a for a in _collect_agents(root_agent)}

    assert isinstance(by_name["contract_review_pipeline"], SequentialAgent)
    assert isinstance(by_name["redline_refinement_loop"], LoopAgent)
    assert isinstance(by_name["legal_research_pipeline"], SequentialAgent)
    assert isinstance(by_name["legal_research_fanout"], ParallelAgent)
    assert isinstance(by_name["due_diligence_pipeline"], SequentialAgent)
    assert isinstance(by_name["dd_analysis_fanout"], ParallelAgent)

    for gate_name in (
        "intake_triage_agent",
        "compliance_agent",
        "drafting_agent",
        "contract_judge_gate",
        "research_judge_gate",
        "dd_judge_gate",
    ):
        assert isinstance(by_name[gate_name], JudgeVerificationGate)

    for agent in by_name.values():
        if isinstance(agent, LlmAgent):
            assert agent.before_model_callback is not None, f"{agent.name} missing before_model"
            assert agent.before_tool_callback is not None, f"{agent.name} missing before_tool"
            assert agent.after_tool_callback is not None, f"{agent.name} missing after_tool"
            assert after_model_token_usage_log in _after_model_callbacks(agent), (
                f"{agent.name} missing token usage after_model callback"
            )


def test_judge_gates_and_live_lookup_capabilities_wired() -> None:
    settings = get_settings()
    assert settings.judge.max_iterations == 3

    by_name = {a.name: a for a in _collect_agents(root_agent)}

    assert after_model_coordinator_judge_gate in _after_model_callbacks(by_name["legal_coordinator"])

    for worker_name in (
        "intake_triage_worker",
        "compliance_worker",
        "drafting_worker",
        "redline_drafter",
        "redline_reviser",
        "memo_synthesizer",
        "dd_matrix_compiler",
    ):
        worker = by_name[worker_name]
        assert isinstance(worker, LlmAgent)
        assert after_model_worker_resume_judge_gate in _after_model_callbacks(worker)

    legal_answering_agents = (
        "legal_coordinator",
        "intake_triage_worker",
        "compliance_worker",
        "drafting_worker",
        "playbook_reviewer",
        "redline_drafter",
        "redline_reviser",
        "memo_synthesizer",
        "dd_issue_spotter",
        "dd_risk_classifier",
        "dd_matrix_compiler",
    )
    for agent_name in legal_answering_agents:
        agent = by_name[agent_name]
        assert isinstance(agent, LlmAgent)
        names = _tool_names(agent)
        assert {"lookup_current_law", "fetch_official_legal_source", "record_grounded_source"} <= names, (
            f"{agent_name} missing deterministic portal lookup tools: {names}"
        )
        assert any(isinstance(t, GoogleSearchAgentTool) for t in agent.tools), (
            f"{agent_name} missing GoogleSearchAgentTool"
        )
        instr = str(agent.instruction).lower()
        assert "lookup_current_law" in instr
        assert "modification date" in instr

    for search_agent_name in ("eu_law_researcher", "ro_law_researcher"):
        search_agent = by_name[search_agent_name]
        assert isinstance(search_agent, LlmAgent)
        names = _tool_names(search_agent)
        assert "google_search" in names
        instr = str(search_agent.instruction).lower()
        assert "google_search" in instr
        assert "modification" in instr


def test_adk_runner_instantiation() -> None:
    session_service = InMemorySessionService()
    runner = Runner(
        app_name="legalr_test",
        agent=root_agent,
        session_service=session_service,
    )
    assert runner.agent.name == "legal_coordinator"


def test_all_tool_schemas_and_adk_agent_loader() -> None:
    for name in tools_mod.__all__:
        fn = getattr(tools_mod, name)
        if callable(fn):
            decl = FunctionTool(fn)._get_declaration()
            assert decl is not None and decl.name == name

    loader = AgentLoader("src")
    assert "legalr" in loader.list_agents()
    loaded = loader.load_agent("legalr")
    assert loaded.name == "legal_coordinator"
