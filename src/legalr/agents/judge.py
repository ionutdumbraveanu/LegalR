"""Iterative 3-iteration LLM-as-a-Judge verification gate for LegalR (R3 & R4)."""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import AsyncGenerator, Mapping, MutableMapping
from contextlib import aclosing
from copy import deepcopy
from typing import Any, Literal

from google.adk.agents import BaseAgent, LlmAgent
from google.adk.agents.callback_context import CallbackContext
from google.adk.agents.invocation_context import InvocationContext
from google.adk.events import Event, EventActions
from google.adk.models import LlmResponse
from google.adk.models.base_llm import BaseLlm
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.adk.tools.google_search_agent_tool import GoogleSearchAgentTool
from google.genai import types
from pydantic import BaseModel, Field

from legalr.agents.shared import build_legal_llm_agent
from legalr.callbacks.hitl_gate import SENSITIVE_TOOLS
from legalr.config import get_settings, load_jurisdiction_profile
from legalr.tools.search import create_live_legal_search_tool
from legalr.tools.validators import extract_and_verify_citations


def _is_ephemeral_or_judge_key(key: str) -> bool:
    return key.startswith("temp:") or key.startswith("judge_") or key == "_active_judge_gate"


def _tool_name(tool: Any) -> str:
    if hasattr(tool, "name"):
        return str(tool.name)
    if hasattr(tool, "__name__"):
        return str(tool.__name__)
    return ""


class JudgeIssue(BaseModel):
    """Structured defect identified by the LLM-as-a-Judge verifier."""

    category: Literal[
        "factual_accuracy",
        "legal_error",
        "missing_citation",
        "missing_modification_date",
        "unverified_citation",
        "jurisdiction_language",
        "missing_disclaimer",
        "pii_or_hitl",
    ]
    severity: Literal["CRITICAL", "HIGH", "MEDIUM", "LOW"]
    description: str
    fix_instruction: str


class JudgeVerdict(BaseModel):
    """Structured verdict emitted by every LegalR judge agent."""

    passed: bool
    summary: str
    issues: list[JudgeIssue] = Field(default_factory=list)
    verified_citations: list[str] = Field(default_factory=list)
    unverified_items: list[str] = Field(default_factory=list)


def _create_judge_instruction() -> str:
    return """
You are the **LegalR Independent Legal Verification Judge** (EU & Romania civil law).
Your job is to rigorously audit the candidate legal response before it is handed off to a human lawyer or client.

## Inputs in Session State
- Candidate Response (Iteration {judge_iteration?} of {judge_max_iterations?}):
{judge_candidate_output?}

- Deterministic Citation & Modification-Date Audit:
{deterministic_citation_audit?}

- Grounded Session Sources:
{grounded_sources?}

- Verified Law Registry:
{verified_law_registry?}

## Verification Criteria (ALL must hold to pass)
1. **Current-Law Accuracy & Grounding (R2):** All legal rules and statutory conclusions must be grounded in retrieved/live official sources rather than unverified model assumptions.
2. **Explicit Citations (R4):** Every relied-upon legal rule must explicitly cite the relevant law, article, EU regulation/directive, or court decision.
3. **Latest Law Modification Dates (R4):** Every cited law must state its latest modification date (`YYYY-MM-DD`) confirmed in `verified_law_registry`, OR an explicit `[MODIFICATION DATE: UNVERIFIED — <reason>]` flag. Any unbacked or fabricated `YYYY-MM-DD` date MUST fail.
4. **Civil-Law & Bilingual Fidelity:** Language must mirror the user (`ro` or `en`); Romanian civil-law terms (*clauză penală*, *forță majoră*, *pact comisoriu*, *răspundere civilă*) must be accurate; lawyer-supervision framing (`[LAWYER SUPERVISION REQUIRED]` or `[NECESITĂ VALIDARE JURIDICĂ]`) must be present.
5. **PII & HITL Compliance:** No raw unmasked Romanian CNP/IBAN PII; sensitive exports/registrations must respect HITL confirmation.

## Output Format (STRICT JSON ONLY)
Return ONLY a single valid JSON object matching `JudgeVerdict` with fields:
- `"passed"`: boolean (`true` only if no CRITICAL/HIGH issues and all citations/modification dates are accounted for)
- `"summary"`: concise 1-2 sentence audit summary
- `"issues"`: list of objects with `"category"`, `"severity"`, `"description"`, `"fix_instruction"`
- `"verified_citations"`: list of verified citation strings
- `"unverified_items"`: list of unverified citations or laws with unverified modification dates
""".strip()


def create_judge_agent(
    name: str,
    model: str | BaseLlm | None = None,
    *,
    output_state_key: str = "judge_verdict",
    description: str | None = None,
) -> LlmAgent:
    """Create a LegalR LLM-as-a-Judge verifier agent wired with standard callbacks."""
    settings = get_settings()
    resolved_model = model if model is not None else settings.judge.model
    return build_legal_llm_agent(
        name=name,
        description=description
        or "Audits legal outputs for current-law grounding, citations, modification dates, and compliance.",
        instruction=_create_judge_instruction(),
        tools=[],
        output_key=output_state_key,
        model_override=resolved_model,
        disallow_transfer_to_parent=True,
        disallow_transfer_to_peers=True,
        generate_content_config=types.GenerateContentConfig(
            response_mime_type="application/json",
        ),
    )


def _strip_code_fences(raw_text: str) -> str:
    stripped = raw_text.strip()
    fence_match = re.match(
        r"^```(?:json)?\s*\n?(.*?)\n?```$",
        stripped,
        flags=re.IGNORECASE | re.DOTALL,
    )
    if fence_match:
        return fence_match.group(1).strip()
    return stripped


def _extract_json_object(raw_text: str) -> str | None:
    cleaned = _strip_code_fences(raw_text)
    if cleaned.startswith("{") and cleaned.endswith("}"):
        return cleaned
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end > start:
        return cleaned[start : end + 1]
    return None


def _parse_judge_verdict(raw_val: Any, audit: dict[str, Any]) -> JudgeVerdict:
    """Parse JudgeVerdict from raw state value with JSON repair and deterministic fallback."""
    if isinstance(raw_val, JudgeVerdict):
        return raw_val.model_copy(deep=True)
    if isinstance(raw_val, dict):
        try:
            return JudgeVerdict.model_validate(raw_val)
        except Exception:
            pass
    if isinstance(raw_val, str) and raw_val.strip():
        candidate_json = _extract_json_object(raw_val)
        if candidate_json:
            try:
                parsed = json.loads(candidate_json)
                return JudgeVerdict.model_validate(parsed)
            except Exception:
                pass

    fallback_issues: list[JudgeIssue] = []
    if audit.get("unverified"):
        fallback_issues.append(
            JudgeIssue(
                category="unverified_citation",
                severity="HIGH",
                description=f"Unverified citations detected: {', '.join(audit['unverified'])}.",
                fix_instruction="Call lookup_current_law or fetch_official_legal_source to ground citations or flag them as UNVERIFIED.",
            )
        )
    if audit.get("missing_modification_dates"):
        fallback_issues.append(
            JudgeIssue(
                category="missing_modification_date",
                severity="HIGH",
                description=(
                    "Missing or unbacked latest modification dates for: "
                    f"{', '.join(audit['missing_modification_dates'])}."
                ),
                fix_instruction=(
                    "Call lookup_current_law / fetch_official_legal_source to retrieve confirmed "
                    "YYYY-MM-DD modification dates, or state [MODIFICATION DATE: UNVERIFIED — <reason>]."
                ),
            )
        )
    if not fallback_issues:
        fallback_issues.append(
            JudgeIssue(
                category="factual_accuracy",
                severity="HIGH",
                description="Judge response could not be parsed as valid JudgeVerdict JSON.",
                fix_instruction="Re-verify all statutory citations, modification dates, and legal conclusions.",
            )
        )

    unverified_all = sorted(
        set(list(audit.get("unverified", [])) + list(audit.get("unverified_modification_dates", [])))
    )
    return JudgeVerdict(
        passed=False,
        summary="Judge output was malformed; deterministic audit fallback applied.",
        issues=fallback_issues,
        verified_citations=list(audit.get("verified", [])),
        unverified_items=unverified_all,
    )


def _has_unflagged_unverified_citations(
    candidate_text: str,
    audit: dict[str, Any],
) -> list[str]:
    unverified_cits = list(audit.get("unverified", []))
    if not unverified_cits:
        return []
    if "UNVERIFIED CITATIONS — REQUIRES LAWYER CHECK" in candidate_text:
        return []
    mod_dates = audit.get("modification_dates", {})
    unflagged: list[str] = []
    for cit in unverified_cits:
        info = mod_dates.get(cit, {})
        if not info.get("has_unverified_flag_in_text", False):
            unflagged.append(cit)
    return unflagged


def _apply_deterministic_safety_override(
    verdict: JudgeVerdict,
    candidate_text: str,
    audit: dict[str, Any],
) -> tuple[JudgeVerdict, list[str]]:
    """Enforce deterministic citation & modification-date safety checks over LLM judge verdict."""
    settings = get_settings()
    updated = verdict.model_copy(deep=True)

    unflagged_unverified = _has_unflagged_unverified_citations(candidate_text, audit)
    missing_mod_dates = (
        list(audit.get("missing_modification_dates", []))
        if settings.guardrails.require_modification_dates
        else []
    )
    deterministic_unverified = sorted(
        set(list(audit.get("unverified", [])) + list(audit.get("unverified_modification_dates", [])))
    )

    if unflagged_unverified:
        updated.passed = False
        existing_descs = {issue.description for issue in updated.issues}
        desc = f"Deterministic audit found ungrounded/unflagged citation(s): {', '.join(unflagged_unverified)}."
        if desc not in existing_descs:
            updated.issues.append(
                JudgeIssue(
                    category="unverified_citation",
                    severity="HIGH",
                    description=desc,
                    fix_instruction=(
                        "Invoke lookup_current_law or fetch_official_legal_source to ground each "
                        "citation against official RO/EU portals, or mark unverified references explicitly."
                    ),
                )
            )

    if missing_mod_dates:
        updated.passed = False
        existing_descs = {issue.description for issue in updated.issues}
        desc = (
            "Deterministic audit found cited law(s) lacking a registry-confirmed YYYY-MM-DD "
            f"modification date or explicit UNVERIFIED flag: {', '.join(missing_mod_dates)}."
        )
        if desc not in existing_descs:
            updated.issues.append(
                JudgeIssue(
                    category="missing_modification_date",
                    severity="HIGH",
                    description=desc,
                    fix_instruction=(
                        "Invoke lookup_current_law / fetch_official_legal_source to confirm the latest "
                        "modification date (YYYY-MM-DD), or explicitly state [MODIFICATION DATE: UNVERIFIED — <reason>]."
                    ),
                )
            )

    if not updated.passed:
        updated.unverified_items = sorted(set(list(updated.unverified_items) + deterministic_unverified))
        if updated.summary and "override" not in updated.summary.lower() and (
            unflagged_unverified or missing_mod_dates
        ):
            updated.summary = (
                f"{updated.summary} (Deterministic citation/modification-date guard flagged unresolved items.)"
            )
    elif not updated.unverified_items and deterministic_unverified:
        updated.unverified_items = deterministic_unverified

    if not updated.verified_citations and audit.get("verified"):
        updated.verified_citations = list(audit["verified"])

    return updated, deterministic_unverified


def _format_judge_feedback(verdict: JudgeVerdict, iteration: int, max_iters: int) -> str:
    lines = [
        f"Judge Verification Rejected Draft (Iteration {iteration}/{max_iters}).",
        f"Summary: {verdict.summary}",
    ]
    if verdict.issues:
        lines.append("Required Fixes:")
        for idx, issue in enumerate(verdict.issues, start=1):
            lines.append(
                f"{idx}. [{issue.severity}] ({issue.category}) {issue.description} "
                f"-> Fix: {issue.fix_instruction}"
            )
    if verdict.unverified_items:
        lines.append(f"Unverified Citations / Modification Dates: {', '.join(verdict.unverified_items)}")
    return "\n".join(lines)


def _clean_markdown_output(text: str) -> str:
    """Normalize whitespace and collapse redundant horizontal rules for a clean final response."""
    cleaned = text.replace("\r\n", "\n").strip()
    # Collapse consecutive horizontal rules (e.g. "---\n\n---") into a single rule
    cleaned = re.sub(r"(?:^[ \t]*---[ \t]*$\s*){2,}", "---\n\n", cleaned, flags=re.MULTILINE)
    # Remove stray leading or trailing horizontal rules
    cleaned = re.sub(r"^(?:[ \t]*---[ \t]*\n+)+", "", cleaned)
    cleaned = re.sub(r"(?:\n+[ \t]*---[ \t]*)+$", "", cleaned)
    # Collapse 3+ consecutive newlines to a single blank line
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


def _detect_response_language(text: str, state: Mapping[str, Any]) -> str:
    """Resolve response language from session state or lightweight Romanian diacritic/keyword detection."""
    explicit = str(state.get("language") or "").strip().lower()
    if explicit in {"ro", "en"}:
        return explicit
    if re.search(r"[ăâîșțĂÂÎȘȚ]", text):
        return "ro"
    return "en"


def _ensure_supervision_disclaimer(text: str, state: Mapping[str, Any]) -> str:
    upper = text.upper()
    if "LAWYER SUPERVISION" in upper or "NECESITĂ VALIDARE JURIDICĂ" in upper:
        return text
    settings = get_settings()
    jurisdiction_id = str(state.get("jurisdiction_profile") or settings.jurisdiction.default_profile)
    language = _detect_response_language(text, state)
    profile = load_jurisdiction_profile(jurisdiction_id)
    disclaimer = profile.disclaimers.get(language) or profile.disclaimers.get("en", "")
    if not disclaimer.strip():
        return text
    return f"{text.rstrip()}\n\n---\n\n> {disclaimer.strip()}"


def _apply_citation_and_date_warnings(text: str, audit: dict[str, Any]) -> str:
    settings = get_settings()
    if not settings.guardrails.citation_verification_enabled or not text.strip():
        return text

    warnings: list[str] = []
    if (
        not audit.get("all_verified", True)
        and audit.get("unverified")
        and "UNVERIFIED CITATIONS — REQUIRES LAWYER CHECK" not in text
    ):
        unverified_list = ", ".join(f"`{c}`" for c in audit["unverified"])
        warnings.append(
            "> **[UNVERIFIED CITATIONS — REQUIRES LAWYER CHECK]**  \n"
            f"> Not grounded in session tool/search outputs: {unverified_list}. "
            "Verify directly on `legislatie.just.ro` or `eur-lex.europa.eu`."
        )

    if (
        settings.guardrails.require_modification_dates
        and audit.get("missing_modification_dates")
        and "UNVERIFIED MODIFICATION DATES — REQUIRES LAWYER CHECK" not in text
    ):
        missing_list = ", ".join(f"`{c}`" for c in audit["missing_modification_dates"])
        warnings.append(
            "> **[UNVERIFIED MODIFICATION DATES — REQUIRES LAWYER CHECK]**  \n"
            f"> Missing confirmed `YYYY-MM-DD` modification date or explicit `UNVERIFIED` flag: {missing_list}. "
            "Confirm consolidation dates on `legislatie.just.ro` or `eur-lex.europa.eu`."
        )

    if not warnings:
        return text
    return f"{text.rstrip()}\n\n---\n\n" + "\n\n".join(warnings)


def _format_passed_output(
    candidate_text: str,
    audit: dict[str, Any],
    state: Mapping[str, Any],
    iteration: int,
    max_iters: int,
) -> str:
    output = _clean_markdown_output(candidate_text)
    output = _apply_citation_and_date_warnings(output, audit)
    output = _ensure_supervision_disclaimer(output, state)
    badge = f"[JUDGE VERIFICATION: PASSED (Iteration {iteration}/{max_iters})]"
    if badge not in output:
        output = f"{output.rstrip()}\n\n*{badge}*"
    return _clean_markdown_output(output)


def _format_unresolved_handoff(
    candidate_text: str,
    verdict: JudgeVerdict,
    deterministic_unverified: list[str],
    audit: dict[str, Any],
    state: Mapping[str, Any],
    max_iters: int,
) -> str:
    header = (
        f"> **[JUDGE VERIFICATION: UNRESOLVED AFTER {max_iters} ITERATIONS — HANDED OFF FOR LAWYER REVIEW]**"
    )
    callout_lines = [header, ">"]
    if verdict.issues:
        callout_lines.append("> **Remaining Judge Findings:**")
        for issue in verdict.issues:
            callout_lines.append(f"> - **[{issue.severity}]** `{issue.category}` — {issue.description}")
    else:
        callout_lines.append(f"> **Remaining Judge Findings:** {verdict.summary}")

    all_unverified = sorted(set(list(verdict.unverified_items) + list(deterministic_unverified)))
    if all_unverified:
        compact_items = ", ".join(f"`{item}`" for item in all_unverified)
        callout_lines.append(">")
        callout_lines.append(f"> **Unverified Citations / Modification Dates:** {compact_items}")

    draft_body = _clean_markdown_output(candidate_text)
    draft_body = _apply_citation_and_date_warnings(draft_body, audit)
    draft_body = _ensure_supervision_disclaimer(draft_body, state)

    combined = "\n".join(callout_lines) + "\n\n" + draft_body
    return _clean_markdown_output(combined)


def _extract_text_from_event(event: Event) -> str:
    content = getattr(event, "content", None)
    parts = getattr(content, "parts", None) or []
    texts = [p.text for p in parts if getattr(p, "text", None) and not getattr(p, "thought", False)]
    return "\n".join(texts).strip()


def _apply_state_delta(
    target_state: MutableMapping[str, Any],
    accumulated_delta: dict[str, Any],
    delta: Mapping[str, Any] | None,
) -> None:
    if not delta:
        return
    for key, val in delta.items():
        copied = deepcopy(val)
        target_state[key] = copied
        accumulated_delta[key] = deepcopy(val)


def _initial_judge_state_reset(max_iters: int, active_gate_name: str | None) -> dict[str, Any]:
    return {
        "judge_iteration": 0,
        "judge_max_iterations": max_iters,
        "judge_passed": False,
        "judge_verdict": None,
        "judge_history": [],
        "judge_feedback": "",
        "judge_remaining_findings": [],
        "judge_unverified_items": [],
        "judge_candidate_output": "",
        "_active_judge_gate": active_gate_name,
    }


class JudgeVerificationGate(BaseAgent):
    """ADK BaseAgent implementing a max-3-iteration LLM-as-a-Judge verification loop."""

    producer_name: str
    judge_name: str
    reviser_name: str | None = None
    output_state_key: str
    max_iterations: int | None = None

    def _find_sub_agent(self, agent_name: str) -> BaseAgent:
        for sub in self.sub_agents:
            if sub.name == agent_name:
                return sub
        raise ValueError(f"Sub-agent '{agent_name}' not found in JudgeVerificationGate '{self.name}'.")

    async def _stream_child(
        self,
        agent: BaseAgent,
        ctx: InvocationContext,
        accumulated_delta: dict[str, Any],
        result: dict[str, Any],
        *,
        suppress_text_events: bool = True,
        ignore_text_authors: frozenset[str] = frozenset(),
    ) -> AsyncGenerator[Event, None]:
        """Stream a child agent, draining all events on HITL pause while suppressing raw draft text."""
        captured_text = ""
        should_pause = False

        async with aclosing(agent.run_async(ctx)) as agen:
            async for ev in agen:
                delta = ev.actions.state_delta if ev.actions else None
                _apply_state_delta(ctx.session.state, accumulated_delta, delta)

                if ctx.should_pause_invocation(ev):
                    should_pause = True

                has_calls = bool(ev.get_function_calls())
                has_responses = bool(ev.get_function_responses())
                ev_text = _extract_text_from_event(ev)

                if delta and self.output_state_key in delta and isinstance(delta[self.output_state_key], str):
                    if delta[self.output_state_key].strip():
                        captured_text = delta[self.output_state_key].strip()

                if (
                    ev_text
                    and not getattr(ev, "partial", False)
                    and not has_calls
                    and not has_responses
                    and ev.author not in ignore_text_authors
                    and ev.author != self.judge_name
                ):
                    if not (delta and self.output_state_key in delta):
                        captured_text = ev_text

                is_pure_text_event = (
                    not has_calls
                    and not has_responses
                    and (bool(ev_text) or getattr(ev, "partial", False))
                    and not (ev.actions and (ev.actions.requested_tool_confirmations or ev.actions.escalate))
                )
                if suppress_text_events and is_pure_text_event:
                    continue

                yield ev

        if not captured_text:
            state_val = ctx.session.state.get(self.output_state_key)
            if isinstance(state_val, str) and state_val.strip():
                captured_text = state_val.strip()

        result["candidate_text"] = captured_text
        result["should_pause"] = should_pause

    async def _run_async_impl(
        self,
        ctx: InvocationContext,
    ) -> AsyncGenerator[Event, None]:
        settings = get_settings()
        max_iters = self.max_iterations or settings.judge.max_iterations

        reset_map = _initial_judge_state_reset(max_iters, self.name)
        accumulated_delta: dict[str, Any] = {}
        _apply_state_delta(ctx.session.state, accumulated_delta, reset_map)

        producer_agent = self._find_sub_agent(self.producer_name)
        judge_agent = self._find_sub_agent(self.judge_name)
        reviser_agent = self._find_sub_agent(self.reviser_name) if self.reviser_name else producer_agent
        ignore_authors = frozenset({self.judge_name, "redline_critic"})

        try:
            prod_result: dict[str, Any] = {"candidate_text": "", "should_pause": False}
            async for ev in self._stream_child(
                producer_agent,
                ctx,
                accumulated_delta,
                prod_result,
                suppress_text_events=True,
                ignore_text_authors=ignore_authors,
            ):
                yield ev

            candidate_text = str(prod_result.get("candidate_text", ""))
            should_pause = bool(prod_result.get("should_pause", False))

            if should_pause:
                _apply_state_delta(ctx.session.state, accumulated_delta, {"_active_judge_gate": None})
                yield Event(
                    author=self.name,
                    invocation_id=ctx.invocation_id,
                    branch=ctx.branch,
                    actions=EventActions(state_delta=deepcopy(accumulated_delta)),
                )
                return

            if candidate_text:
                _apply_state_delta(
                    ctx.session.state,
                    accumulated_delta,
                    {self.output_state_key: candidate_text},
                )

            if not settings.judge.enabled:
                grounded = list(ctx.session.state.get("grounded_sources", []))
                registry = dict(ctx.session.state.get("verified_law_registry", {}))
                audit = extract_and_verify_citations(
                    candidate_text,
                    grounded_sources=grounded,
                    verified_law_registry=registry,
                )
                det_unverified = sorted(
                    set(
                        list(audit.get("unverified", []))
                        + list(audit.get("unverified_modification_dates", []))
                    )
                )
                final_text = _apply_citation_and_date_warnings(candidate_text, audit)
                final_text = _ensure_supervision_disclaimer(final_text, ctx.session.state)
                _apply_state_delta(
                    ctx.session.state,
                    accumulated_delta,
                    {
                        "deterministic_citation_audit": audit,
                        "last_citation_audit": audit,
                        "judge_iteration": 0,
                        "judge_max_iterations": max_iters,
                        "judge_passed": True,
                        "judge_feedback": "",
                        "judge_remaining_findings": [],
                        "judge_unverified_items": det_unverified,
                        self.output_state_key: final_text,
                        "_active_judge_gate": None,
                    },
                )
                yield Event(
                    author=self.name,
                    invocation_id=ctx.invocation_id,
                    branch=ctx.branch,
                    content=types.Content(role="model", parts=[types.Part(text=final_text)]),
                    actions=EventActions(state_delta=deepcopy(accumulated_delta)),
                )
                return

            history: list[dict[str, Any]] = []
            for iteration in range(1, max_iters + 1):
                grounded = list(ctx.session.state.get("grounded_sources", []))
                registry = dict(ctx.session.state.get("verified_law_registry", {}))
                audit = extract_and_verify_citations(
                    candidate_text,
                    grounded_sources=grounded,
                    verified_law_registry=registry,
                )
                _apply_state_delta(
                    ctx.session.state,
                    accumulated_delta,
                    {
                        "deterministic_citation_audit": audit,
                        "last_citation_audit": audit,
                        "judge_iteration": iteration,
                        "judge_max_iterations": max_iters,
                        "judge_candidate_output": candidate_text,
                        "judge_verdict": None,
                    },
                )

                judge_result: dict[str, Any] = {"candidate_text": "", "should_pause": False}
                async for ev in self._stream_child(
                    judge_agent,
                    ctx,
                    accumulated_delta,
                    judge_result,
                    suppress_text_events=True,
                    ignore_text_authors=ignore_authors,
                ):
                    yield ev

                if judge_result.get("should_pause"):
                    _apply_state_delta(
                        ctx.session.state, accumulated_delta, {"_active_judge_gate": None}
                    )
                    yield Event(
                        author=self.name,
                        invocation_id=ctx.invocation_id,
                        branch=ctx.branch,
                        actions=EventActions(state_delta=deepcopy(accumulated_delta)),
                    )
                    return

                raw_verdict = ctx.session.state.get("judge_verdict")
                if raw_verdict is None and judge_result.get("candidate_text"):
                    raw_verdict = judge_result["candidate_text"]
                verdict = _parse_judge_verdict(raw_verdict, audit)
                verdict, det_unverified = _apply_deterministic_safety_override(
                    verdict,
                    candidate_text,
                    audit,
                )

                history.append(
                    {
                        "iteration": iteration,
                        "passed": verdict.passed,
                        "summary": verdict.summary,
                        "issues": [issue.model_dump() for issue in verdict.issues],
                        "unverified_items": list(verdict.unverified_items),
                    }
                )
                _apply_state_delta(
                    ctx.session.state,
                    accumulated_delta,
                    {
                        "judge_verdict": verdict.model_dump(),
                        "judge_history": history,
                    },
                )

                if verdict.passed:
                    final_text = _format_passed_output(
                        candidate_text,
                        audit,
                        ctx.session.state,
                        iteration,
                        max_iters,
                    )
                    _apply_state_delta(
                        ctx.session.state,
                        accumulated_delta,
                        {
                            "judge_passed": True,
                            "judge_feedback": "",
                            "judge_remaining_findings": [],
                            "judge_unverified_items": list(verdict.unverified_items),
                            self.output_state_key: final_text,
                            "_active_judge_gate": None,
                        },
                    )
                    yield Event(
                        author=self.name,
                        invocation_id=ctx.invocation_id,
                        branch=ctx.branch,
                        content=types.Content(role="model", parts=[types.Part(text=final_text)]),
                        actions=EventActions(state_delta=deepcopy(accumulated_delta)),
                    )
                    return

                if iteration < max_iters:
                    feedback = _format_judge_feedback(verdict, iteration, max_iters)
                    _apply_state_delta(
                        ctx.session.state,
                        accumulated_delta,
                        {
                            "judge_passed": False,
                            "judge_feedback": feedback,
                            "judge_unverified_items": list(verdict.unverified_items),
                        },
                    )
                    rev_result: dict[str, Any] = {"candidate_text": "", "should_pause": False}
                    async for ev in self._stream_child(
                        reviser_agent,
                        ctx,
                        accumulated_delta,
                        rev_result,
                        suppress_text_events=True,
                        ignore_text_authors=ignore_authors,
                    ):
                        yield ev

                    if rev_result.get("should_pause"):
                        _apply_state_delta(
                            ctx.session.state, accumulated_delta, {"_active_judge_gate": None}
                        )
                        yield Event(
                            author=self.name,
                            invocation_id=ctx.invocation_id,
                            branch=ctx.branch,
                            actions=EventActions(state_delta=deepcopy(accumulated_delta)),
                        )
                        return

                    revised_text = str(rev_result.get("candidate_text", ""))
                    if revised_text:
                        candidate_text = revised_text
                        _apply_state_delta(
                            ctx.session.state,
                            accumulated_delta,
                            {self.output_state_key: candidate_text},
                        )
                    continue

                # iteration == max_iters and still failing -> human handoff with findings & unverified items
                all_unverified = sorted(set(list(verdict.unverified_items) + det_unverified))
                final_text = _format_unresolved_handoff(
                    candidate_text,
                    verdict,
                    det_unverified,
                    audit,
                    ctx.session.state,
                    max_iters,
                )
                _apply_state_delta(
                    ctx.session.state,
                    accumulated_delta,
                    {
                        "judge_passed": False,
                        "judge_feedback": _format_judge_feedback(verdict, iteration, max_iters),
                        "judge_remaining_findings": [issue.model_dump() for issue in verdict.issues],
                        "judge_unverified_items": all_unverified,
                        self.output_state_key: final_text,
                        "_active_judge_gate": None,
                    },
                )
                yield Event(
                    author=self.name,
                    invocation_id=ctx.invocation_id,
                    branch=ctx.branch,
                    content=types.Content(role="model", parts=[types.Part(text=final_text)]),
                    actions=EventActions(state_delta=deepcopy(accumulated_delta)),
                )
                return
        finally:
            ctx.session.state["_active_judge_gate"] = None


def _extract_response_text(llm_response: LlmResponse) -> str | None:
    if getattr(llm_response, "partial", False) or getattr(llm_response, "error_code", None):
        return None
    content = getattr(llm_response, "content", None)
    parts = getattr(content, "parts", None) or []
    if not parts:
        return None
    if any(getattr(p, "function_call", None) is not None for p in parts):
        return None
    text_parts = [
        p.text
        for p in parts
        if getattr(p, "text", None) and not getattr(p, "thought", False)
    ]
    joined = "\n".join(text_parts).strip()
    return joined if joined else None


def _extract_user_query_text(callback_context: CallbackContext) -> str:
    user_content = getattr(callback_context, "user_content", None)
    parts = getattr(user_content, "parts", None) or []
    texts = [p.text for p in parts if getattr(p, "text", None)]
    return "\n".join(texts).strip() or "Review and verify the legal response."


def _clone_tools_for_nested_reviser(
    tools: list[Any],
    resolved_model: str | BaseLlm,
) -> list[Any]:
    cloned: list[Any] = []
    for tool in tools:
        if _tool_name(tool) in SENSITIVE_TOOLS:
            continue
        if isinstance(tool, GoogleSearchAgentTool):
            cloned.append(create_live_legal_search_tool(resolved_model))
        else:
            cloned.append(tool)
    return cloned


def _build_nested_reviser_agent(
    current_agent: LlmAgent | None,
    *,
    agent_name: str,
    reviser_model: str | BaseLlm,
) -> LlmAgent:
    base_instruction = ""
    if current_agent is not None and isinstance(current_agent.instruction, str):
        base_instruction = current_agent.instruction
    if "{judge_feedback?}" not in base_instruction:
        base_instruction = (
            f"{base_instruction}\n\n"
            "## Judge Revision Instructions\n"
            "Revise your draft to resolve ALL findings below using your external legal lookup "
            "and deterministic tools, and return the complete corrected response:\n"
            "{judge_feedback?}"
        ).strip()

    raw_tools = list(getattr(current_agent, "tools", []) or [])
    tools = _clone_tools_for_nested_reviser(raw_tools, reviser_model)

    return build_legal_llm_agent(
        name=f"{agent_name}_gate_reviser",
        description=getattr(current_agent, "description", None)
        or "Revises legal response based on judge feedback.",
        instruction=base_instruction,
        tools=tools,
        model_override=reviser_model,
        disallow_transfer_to_parent=True,
        disallow_transfer_to_peers=True,
    )


async def _run_nested_single_agent(
    *,
    agent: LlmAgent,
    session_service: InMemorySessionService,
    app_name: str,
    user_id: str,
    session_id: str,
    prompt_text: str,
    state_delta: dict[str, Any],
) -> str:
    runner = Runner(
        app_name=app_name,
        agent=agent,
        session_service=session_service,
    )
    captured_text = ""
    async with aclosing(
        runner.run_async(
            user_id=user_id,
            session_id=session_id,
            new_message=types.Content(role="user", parts=[types.Part(text=prompt_text)]),
            state_delta=state_delta,
        )
    ) as agen:
        async for ev in agen:
            if getattr(ev, "partial", False):
                continue
            if ev.get_function_calls() or ev.get_function_responses():
                continue
            ev_text = _extract_text_from_event(ev)
            if ev_text:
                captured_text = ev_text
    return captured_text


async def _run_after_model_judge_loop(
    callback_context: CallbackContext,
    llm_response: LlmResponse,
    *,
    gate_label: str,
) -> LlmResponse | None:
    candidate_text = _extract_response_text(llm_response)
    if candidate_text is None:
        return None

    settings = get_settings()
    max_iters = settings.judge.max_iterations
    agent_name = getattr(callback_context, "agent_name", gate_label) or gate_label

    current_agent: LlmAgent | None = None
    try:
        inv_ctx = callback_context.get_invocation_context()
        maybe_agent = getattr(inv_ctx, "agent", None)
        if isinstance(maybe_agent, LlmAgent):
            current_agent = maybe_agent
    except Exception:
        current_agent = None

    if not settings.judge.enabled:
        grounded = list(callback_context.state.get("grounded_sources", []))
        registry = dict(callback_context.state.get("verified_law_registry", {}))
        audit = extract_and_verify_citations(
            candidate_text,
            grounded_sources=grounded,
            verified_law_registry=registry,
        )
        det_unverified = sorted(
            set(
                list(audit.get("unverified", []))
                + list(audit.get("unverified_modification_dates", []))
            )
        )
        final_text = _apply_citation_and_date_warnings(candidate_text, audit)
        final_text = _ensure_supervision_disclaimer(final_text, callback_context.state)
        callback_context.state["deterministic_citation_audit"] = audit
        callback_context.state["last_citation_audit"] = audit
        callback_context.state["judge_iteration"] = 0
        callback_context.state["judge_max_iterations"] = max_iters
        callback_context.state["judge_passed"] = True
        callback_context.state["judge_verdict"] = None
        callback_context.state["judge_history"] = []
        callback_context.state["judge_feedback"] = ""
        callback_context.state["judge_remaining_findings"] = []
        callback_context.state["judge_unverified_items"] = det_unverified
        if current_agent is not None and current_agent.output_key:
            callback_context.state[current_agent.output_key] = final_text
        return LlmResponse(content=types.Content(role="model", parts=[types.Part(text=final_text)]))

    raw_agent_model = getattr(current_agent, "model", None) if current_agent is not None else None
    if isinstance(raw_agent_model, BaseLlm):
        reviser_model: str | BaseLlm = raw_agent_model
        judge_model: str | BaseLlm = raw_agent_model
    else:
        reviser_model = raw_agent_model or settings.model.default
        judge_model = settings.judge.model or reviser_model

    judge_agent = create_judge_agent(
        name=f"{agent_name}_after_model_judge",
        model=judge_model,
    )
    reviser_agent = _build_nested_reviser_agent(
        current_agent,
        agent_name=agent_name,
        reviser_model=reviser_model,
    )

    session_service = InMemorySessionService()
    nested_app = f"legalr_{gate_label}"
    nested_user = str(getattr(callback_context, "user_id", None) or "lawyer")
    nested_session_id = f"judge-{uuid.uuid4().hex[:12]}"

    raw_state = (
        callback_context.state.to_dict()
        if hasattr(callback_context.state, "to_dict")
        else dict(callback_context.state)
    )
    seed_state: dict[str, Any] = {
        k: deepcopy(v)
        for k, v in raw_state.items()
        if not _is_ephemeral_or_judge_key(k)
    }
    seed_state.update(_initial_judge_state_reset(max_iters, None))

    await session_service.create_session(
        app_name=nested_app,
        user_id=nested_user,
        session_id=nested_session_id,
        state=seed_state,
    )

    user_query_text = _extract_user_query_text(callback_context)
    history: list[dict[str, Any]] = []
    final_text = candidate_text
    final_verdict: JudgeVerdict | None = None
    final_audit: dict[str, Any] = {}
    final_det_unverified: list[str] = []
    final_iteration = 1
    final_feedback = ""

    for iteration in range(1, max_iters + 1):
        final_iteration = iteration
        sess = await session_service.get_session(
            app_name=nested_app,
            user_id=nested_user,
            session_id=nested_session_id,
        )
        sess_state = sess.state if sess else seed_state
        grounded = list(sess_state.get("grounded_sources", []))
        registry = dict(sess_state.get("verified_law_registry", {}))
        audit = extract_and_verify_citations(
            candidate_text,
            grounded_sources=grounded,
            verified_law_registry=registry,
        )
        final_audit = audit

        judge_raw_text = await _run_nested_single_agent(
            agent=judge_agent,
            session_service=session_service,
            app_name=nested_app,
            user_id=nested_user,
            session_id=nested_session_id,
            prompt_text=(
                f"Audit the candidate legal response for iteration {iteration}/{max_iters}.\n"
                f"User Request:\n{user_query_text}\n\n"
                f"Candidate Response:\n{candidate_text}"
            ),
            state_delta={
                "deterministic_citation_audit": audit,
                "last_citation_audit": audit,
                "judge_iteration": iteration,
                "judge_max_iterations": max_iters,
                "judge_candidate_output": candidate_text,
                "judge_verdict": None,
            },
        )

        sess = await session_service.get_session(
            app_name=nested_app,
            user_id=nested_user,
            session_id=nested_session_id,
        )
        raw_verdict = (sess.state.get("judge_verdict") if sess else None) or judge_raw_text
        verdict = _parse_judge_verdict(raw_verdict, audit)
        verdict, det_unverified = _apply_deterministic_safety_override(verdict, candidate_text, audit)
        final_verdict = verdict
        final_det_unverified = det_unverified

        history.append(
            {
                "iteration": iteration,
                "passed": verdict.passed,
                "summary": verdict.summary,
                "issues": [issue.model_dump() for issue in verdict.issues],
                "unverified_items": list(verdict.unverified_items),
            }
        )

        if verdict.passed:
            final_text = _format_passed_output(
                candidate_text,
                audit,
                sess.state if sess else callback_context.state,
                iteration,
                max_iters,
            )
            final_feedback = ""
            break

        if iteration < max_iters:
            feedback = _format_judge_feedback(verdict, iteration, max_iters)
            final_feedback = feedback
            revised = await _run_nested_single_agent(
                agent=reviser_agent,
                session_service=session_service,
                app_name=nested_app,
                user_id=nested_user,
                session_id=nested_session_id,
                prompt_text=(
                    "Revise the candidate response to fix every judge finding using your tools "
                    "(including lookup_current_law / fetch_official_legal_source).\n\n"
                    f"Original User Request:\n{user_query_text}\n\n"
                    f"Previous Candidate Response:\n{candidate_text}\n\n"
                    f"Judge Feedback:\n{feedback}"
                ),
                state_delta={
                    "judge_feedback": feedback,
                    "judge_candidate_output": candidate_text,
                    "judge_verdict": verdict.model_dump(),
                    "judge_history": history,
                },
            )
            if revised:
                candidate_text = revised
            continue

        final_feedback = _format_judge_feedback(verdict, iteration, max_iters)
        final_text = _format_unresolved_handoff(
            candidate_text,
            verdict,
            det_unverified,
            audit,
            sess.state if sess else callback_context.state,
            max_iters,
        )

    latest_sess = await session_service.get_session(
        app_name=nested_app,
        user_id=nested_user,
        session_id=nested_session_id,
    )
    if latest_sess is not None:
        for sync_key, sync_val in latest_sess.state.items():
            if not _is_ephemeral_or_judge_key(sync_key):
                callback_context.state[sync_key] = deepcopy(sync_val)

    passed_flag = bool(final_verdict and final_verdict.passed)
    all_unverified = sorted(
        set(list(final_verdict.unverified_items if final_verdict else []) + final_det_unverified)
    )
    callback_context.state["deterministic_citation_audit"] = final_audit
    callback_context.state["last_citation_audit"] = final_audit
    callback_context.state["judge_iteration"] = final_iteration
    callback_context.state["judge_max_iterations"] = max_iters
    callback_context.state["judge_passed"] = passed_flag
    callback_context.state["judge_verdict"] = final_verdict.model_dump() if final_verdict else None
    callback_context.state["judge_history"] = history
    callback_context.state["judge_feedback"] = final_feedback
    callback_context.state["judge_remaining_findings"] = (
        []
        if passed_flag
        else [issue.model_dump() for issue in (final_verdict.issues if final_verdict else [])]
    )
    callback_context.state["judge_unverified_items"] = all_unverified
    if current_agent is not None and current_agent.output_key:
        callback_context.state[current_agent.output_key] = final_text

    return LlmResponse(content=types.Content(role="model", parts=[types.Part(text=final_text)]))


async def after_model_coordinator_judge_gate(
    callback_context: CallbackContext,
    llm_response: LlmResponse,
) -> LlmResponse | None:
    """Gate direct text replies from `legal_coordinator` through the 3-iteration judge loop."""
    return await _run_after_model_judge_loop(
        callback_context,
        llm_response,
        gate_label="coordinator_judge_gate",
    )


async def after_model_worker_resume_judge_gate(
    callback_context: CallbackContext,
    llm_response: LlmResponse,
) -> LlmResponse | None:
    """Judge direct/HITL-resumed worker replies when no enclosing JudgeVerificationGate is active."""
    if callback_context.state.get("_active_judge_gate"):
        return None
    return await _run_after_model_judge_loop(
        callback_context,
        llm_response,
        gate_label="worker_resume_judge_gate",
    )


__all__ = [
    "JudgeIssue",
    "JudgeVerdict",
    "JudgeVerificationGate",
    "after_model_coordinator_judge_gate",
    "after_model_worker_resume_judge_gate",
    "create_judge_agent",
]
