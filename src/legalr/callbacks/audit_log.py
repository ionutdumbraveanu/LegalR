"""ADK callbacks: structured JSONL audit logging, grounding ledger, and token/cost tracking."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from google.adk.agents.callback_context import CallbackContext
from google.adk.models import LlmResponse
from google.adk.tools import ToolContext
from google.adk.tools.base_tool import BaseTool

from legalr.config import get_settings, resolve_repo_path
from legalr.tools.search import _append_grounded_source_entry, _update_verified_law_registry

_SEARCH_TOOLS = {"google_search", "GoogleSearchTool", "google_search_agent"}
_LEGAL_LOOKUP_TOOLS = {"lookup_current_law", "fetch_official_legal_source"}


@dataclass(frozen=True)
class ModelPricing:
    """Standard paid-tier Gemini API pricing in USD per 1M tokens."""

    input_per_1m: float
    output_per_1m: float
    cached_input_per_1m: float
    long_context_threshold: int | None = None
    long_context_input_per_1m: float | None = None
    long_context_output_per_1m: float | None = None
    long_context_cached_per_1m: float | None = None


# Reference standard paid-tier rates (USD per 1M tokens) for Google Gemini models.
# Longest prefix match is used so versioned IDs (e.g., gemini-2.5-flash-001) resolve cleanly.
MODEL_PRICING_USD_PER_1M: dict[str, ModelPricing] = {
    "gemini-2.5-flash-lite": ModelPricing(
        input_per_1m=0.10,
        output_per_1m=0.40,
        cached_input_per_1m=0.01,
    ),
    "gemini-2.5-flash": ModelPricing(
        input_per_1m=0.30,
        output_per_1m=2.50,
        cached_input_per_1m=0.03,
    ),
    "gemini-2.5-pro": ModelPricing(
        input_per_1m=1.25,
        output_per_1m=10.00,
        cached_input_per_1m=0.125,
        long_context_threshold=200_000,
        long_context_input_per_1m=2.50,
        long_context_output_per_1m=15.00,
        long_context_cached_per_1m=0.25,
    ),
    "gemini-3.1-flash-lite": ModelPricing(
        input_per_1m=0.25,
        output_per_1m=1.50,
        cached_input_per_1m=0.025,
    ),
    "gemini-3-flash": ModelPricing(
        input_per_1m=0.75,
        output_per_1m=3.75,
        cached_input_per_1m=0.075,
    ),
    "gemini-3.1-pro": ModelPricing(
        input_per_1m=2.00,
        output_per_1m=12.00,
        cached_input_per_1m=0.20,
        long_context_threshold=200_000,
        long_context_input_per_1m=4.00,
        long_context_output_per_1m=18.00,
        long_context_cached_per_1m=0.40,
    ),
}


def resolve_model_pricing(model_name: str | None) -> tuple[str, ModelPricing]:
    """Resolve a Gemini model name (including version suffixes) to its pricing entry."""
    raw = (model_name or "").strip().lower()
    if raw.startswith("models/"):
        raw = raw.removeprefix("models/")
    # Match longest prefix first so `gemini-2.5-flash-lite` beats `gemini-2.5-flash`.
    for key in sorted(MODEL_PRICING_USD_PER_1M, key=len, reverse=True):
        if raw == key or raw.startswith(f"{key}-") or raw.startswith(f"{key}:"):
            return key, MODEL_PRICING_USD_PER_1M[key]
    return "gemini-2.5-flash", MODEL_PRICING_USD_PER_1M["gemini-2.5-flash"]


def estimate_llm_cost_usd(
    model_name: str | None,
    *,
    prompt_tokens: int,
    output_tokens: int,
    cached_tokens: int = 0,
    thoughts_tokens: int = 0,
) -> float:
    """Estimate USD cost for a single Gemini LLM call."""
    _, pricing = resolve_model_pricing(model_name)
    is_long = (
        pricing.long_context_threshold is not None
        and prompt_tokens > pricing.long_context_threshold
    )
    in_rate = (
        pricing.long_context_input_per_1m
        if is_long and pricing.long_context_input_per_1m is not None
        else pricing.input_per_1m
    )
    out_rate = (
        pricing.long_context_output_per_1m
        if is_long and pricing.long_context_output_per_1m is not None
        else pricing.output_per_1m
    )
    cache_rate = (
        pricing.long_context_cached_per_1m
        if is_long and pricing.long_context_cached_per_1m is not None
        else pricing.cached_input_per_1m
    )

    billable_cached = max(0, min(cached_tokens, prompt_tokens))
    billable_uncached_in = max(0, prompt_tokens - billable_cached)
    billable_out = max(0, output_tokens) + max(0, thoughts_tokens)

    cost = (
        (billable_uncached_in / 1_000_000) * in_rate
        + (billable_cached / 1_000_000) * cache_rate
        + (billable_out / 1_000_000) * out_rate
    )
    return round(cost, 8)


def _usage_int(usage: Any, field: str) -> int:
    val = usage.get(field) if isinstance(usage, dict) else getattr(usage, field, None)
    return int(val) if isinstance(val, int | float) and val > 0 else 0


def _count_grounding_queries(grounding_metadata: Any) -> int:
    if grounding_metadata is None:
        return 0
    queries = (
        grounding_metadata.get("web_search_queries")
        if isinstance(grounding_metadata, dict)
        else getattr(grounding_metadata, "web_search_queries", None)
    )
    if queries:
        return len(queries)
    chunks = (
        grounding_metadata.get("grounding_chunks")
        if isinstance(grounding_metadata, dict)
        else getattr(grounding_metadata, "grounding_chunks", None)
    )
    return 1 if chunks else 0


def after_model_token_usage_log(
    callback_context: CallbackContext,
    llm_response: LlmResponse,
) -> LlmResponse | None:
    """Log per-call Gemini token usage & estimated USD cost to audit.jsonl and session state."""
    if getattr(llm_response, "partial", False):
        return None

    usage = getattr(llm_response, "usage_metadata", None)
    if usage is None:
        return None

    prompt_tokens = _usage_int(usage, "prompt_token_count")
    output_tokens = _usage_int(usage, "candidates_token_count")
    cached_tokens = _usage_int(usage, "cached_content_token_count")
    thoughts_tokens = _usage_int(usage, "thoughts_token_count")
    total_tokens = _usage_int(usage, "total_token_count") or (
        prompt_tokens + output_tokens + thoughts_tokens
    )
    if total_tokens == 0 and prompt_tokens == 0 and output_tokens == 0:
        return None

    settings = get_settings()
    raw_model = getattr(llm_response, "model_version", None) or settings.model.default
    resolved_model, _ = resolve_model_pricing(raw_model)
    grounding_queries = _count_grounding_queries(getattr(llm_response, "grounding_metadata", None))
    estimated_cost = estimate_llm_cost_usd(
        raw_model,
        prompt_tokens=prompt_tokens,
        output_tokens=output_tokens,
        cached_tokens=cached_tokens,
        thoughts_tokens=thoughts_tokens,
    )

    log_path = resolve_repo_path(settings.storage.audit_log_path)
    log_path.parent.mkdir(parents=True, exist_ok=True)

    agent_name = getattr(callback_context, "agent_name", "unknown")
    record = {
        "event_type": "llm_usage",
        "timestamp": datetime.now(UTC).isoformat(),
        "matter_id": callback_context.state.get("matter_id", "UNASSIGNED"),
        "agent_name": agent_name,
        "model": str(raw_model),
        "pricing_profile": resolved_model,
        "prompt_tokens": prompt_tokens,
        "cached_tokens": cached_tokens,
        "output_tokens": output_tokens,
        "thoughts_tokens": thoughts_tokens,
        "total_tokens": total_tokens,
        "grounding_search_queries": grounding_queries,
        "estimated_cost_usd": estimated_cost,
    }
    with log_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")

    summary = dict(callback_context.state.get("token_usage_summary") or {})
    summary["llm_calls"] = int(summary.get("llm_calls", 0)) + 1
    summary["prompt_tokens"] = int(summary.get("prompt_tokens", 0)) + prompt_tokens
    summary["cached_tokens"] = int(summary.get("cached_tokens", 0)) + cached_tokens
    summary["output_tokens"] = int(summary.get("output_tokens", 0)) + output_tokens
    summary["thoughts_tokens"] = int(summary.get("thoughts_tokens", 0)) + thoughts_tokens
    summary["total_tokens"] = int(summary.get("total_tokens", 0)) + total_tokens
    summary["grounding_search_queries"] = (
        int(summary.get("grounding_search_queries", 0)) + grounding_queries
    )
    summary["estimated_cost_usd"] = round(
        float(summary.get("estimated_cost_usd", 0.0)) + estimated_cost, 8
    )

    by_agent = dict(summary.get("by_agent") or {})
    agent_bucket = dict(by_agent.get(agent_name) or {})
    agent_bucket["llm_calls"] = int(agent_bucket.get("llm_calls", 0)) + 1
    agent_bucket["total_tokens"] = int(agent_bucket.get("total_tokens", 0)) + total_tokens
    agent_bucket["estimated_cost_usd"] = round(
        float(agent_bucket.get("estimated_cost_usd", 0.0)) + estimated_cost, 8
    )
    by_agent[agent_name] = agent_bucket
    summary["by_agent"] = by_agent

    callback_context.state["token_usage_summary"] = summary
    return None


def _hash_payload(payload: Any) -> str:
    serialized = json.dumps(payload, sort_keys=True, default=str, ensure_ascii=False)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()[:16]


def _extract_grounding_urls(grounding_metadata: Any) -> list[str]:
    """Extract grounding chunk URIs/titles from ADK grounding_metadata if present."""
    refs: list[str] = []
    chunks = getattr(grounding_metadata, "grounding_chunks", None)
    if chunks is None and isinstance(grounding_metadata, dict):
        chunks = grounding_metadata.get("grounding_chunks")
    for chunk in chunks or []:
        web = getattr(chunk, "web", None)
        if web is None and isinstance(chunk, dict):
            web = chunk.get("web")
        if web is None:
            continue
        uri = getattr(web, "uri", None) if not isinstance(web, dict) else web.get("uri")
        title = getattr(web, "title", None) if not isinstance(web, dict) else web.get("title")
        if uri or title:
            refs.append(f"{title or ''} ({uri or ''})".strip())
    return refs


def _sync_lookup_item(tool_context: ToolContext, item: dict[str, Any]) -> None:
    citation = str(item.get("citation", "")).strip()
    url = str(item.get("url", "")).strip()
    if not citation and not url:
        return

    mod_date = item.get("latest_modification_date")
    excerpt = str(item.get("excerpt", "")).strip()
    if item.get("status") == "ok" and excerpt:
        _append_grounded_source_entry(
            tool_context.state,
            f"{citation} ({url}) [Latest Modification Date: {mod_date or 'UNVERIFIED'}]: {excerpt[:600]}",
        )

    _update_verified_law_registry(
        tool_context.state,
        {
            "citation": citation or url,
            "statute_id": str(item.get("statute_id", "")),
            "url": url,
            "latest_modification_date": mod_date,
            "modification_date_status": str(item.get("modification_date_status", "UNVERIFIED")),
            "modification_date_reason": str(item.get("modification_date_reason", "")),
            "amending_act": str(item.get("amending_act", "")),
            "retrieved_at": str(item.get("retrieved_at") or datetime.now(UTC).isoformat()),
        },
    )


def after_tool_audit_log(
    tool: BaseTool,
    args: dict[str, Any],
    tool_context: ToolContext,
    tool_response: Any,
) -> dict[str, Any] | None:
    """Write a tamper-evident JSONL audit event and capture grounded tool outputs."""
    settings = get_settings()
    log_path = resolve_repo_path(settings.storage.audit_log_path)
    log_path.parent.mkdir(parents=True, exist_ok=True)

    tool_name = getattr(tool, "name", str(tool))
    status = tool_response.get("status", "ok") if isinstance(tool_response, dict) else "ok"

    record = {
        "event_type": "tool_call",
        "timestamp": datetime.now(UTC).isoformat(),
        "matter_id": tool_context.state.get("matter_id", "UNASSIGNED"),
        "agent_name": tool_context.agent_name,
        "tool_name": tool_name,
        "args_sha256": _hash_payload(args),
        "status": status,
    }
    with log_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")

    audit_refs = list(tool_context.state.get("audit_events", []))
    audit_refs.append({"tool": tool_name, "status": status, "ts": record["timestamp"]})
    tool_context.state["audit_events"] = audit_refs[-50:]

    if tool_name in _SEARCH_TOOLS and tool_response:
        payload_text = (
            tool_response
            if isinstance(tool_response, str)
            else json.dumps(tool_response, ensure_ascii=False)
        )
        grounding_meta = tool_context.state.get("temp:_adk_grounding_metadata")
        meta_refs = _extract_grounding_urls(grounding_meta) if grounding_meta else []
        if meta_refs:
            payload_text = f"{payload_text}\nSources: {'; '.join(meta_refs)}"
        _append_grounded_source_entry(tool_context.state, payload_text[:4000])
    elif tool_name in _LEGAL_LOOKUP_TOOLS and isinstance(tool_response, dict):
        if tool_name == "fetch_official_legal_source":
            _sync_lookup_item(tool_context, tool_response)
        elif tool_name == "lookup_current_law":
            for item in tool_response.get("matched_statutes", []):
                if isinstance(item, dict):
                    _sync_lookup_item(tool_context, item)

    return None


# Typical per-user-request workload profiles (input_tokens, output_tokens, share_of_mix, search_calls).
_WORKFLOW_TOKEN_PROFILES: dict[str, tuple[int, int, float, float]] = {
    "utility": (5_000, 800, 0.20, 0.0),
    "specialist": (22_000, 3_500, 0.35, 0.5),
    "legal_research": (48_000, 5_500, 0.25, 2.5),
    "contract_or_dd": (95_000, 9_500, 0.20, 1.5),
}


def simulate_google_suite_costs(
    request_counts: tuple[int, ...] = (100, 1_000, 10_000, 100_000),
    *,
    cache_hit_ratio: float = 0.0,
    judge_retry_multiplier: float = 1.0,
) -> dict[str, dict[str, Any]]:
    """Simulate blended LegalR LLM token costs across Google Gemini models and a hybrid tiered setup."""
    results: dict[str, dict[str, Any]] = {}

    def _blended_per_request(
        workflow_models: dict[str, str],
    ) -> tuple[float, dict[str, float]]:
        by_workflow: dict[str, float] = {}
        blended = 0.0
        for wf, (in_tok, out_tok, weight, _) in _WORKFLOW_TOKEN_PROFILES.items():
            eff_in = int(in_tok * judge_retry_multiplier)
            eff_out = int(out_tok * judge_retry_multiplier)
            cached = int(eff_in * max(0.0, min(cache_hit_ratio, 0.95)))
            cost = estimate_llm_cost_usd(
                workflow_models[wf],
                prompt_tokens=eff_in,
                output_tokens=eff_out,
                cached_tokens=cached,
            )
            by_workflow[wf] = round(cost, 5)
            blended += cost * weight
        return round(blended, 5), by_workflow

    for model_key in MODEL_PRICING_USD_PER_1M:
        uniform = {wf: model_key for wf in _WORKFLOW_TOKEN_PROFILES}
        blended, by_wf = _blended_per_request(uniform)
        results[model_key] = {
            "per_request_usd": blended,
            "by_workflow_usd": by_wf,
            "totals_by_volume_usd": {str(n): round(blended * n, 2) for n in request_counts},
        }

    # Hybrid tiered profile: Flash-Lite for utility, 2.5 Flash for specialist/research, 2.5 Pro for contract/DD
    hybrid_map = {
        "utility": "gemini-2.5-flash-lite",
        "specialist": "gemini-2.5-flash",
        "legal_research": "gemini-2.5-flash",
        "contract_or_dd": "gemini-2.5-pro",
    }
    hybrid_blended, hybrid_wf = _blended_per_request(hybrid_map)
    results["hybrid_tiered (2.5-lite/flash/pro)"] = {
        "per_request_usd": hybrid_blended,
        "by_workflow_usd": hybrid_wf,
        "totals_by_volume_usd": {str(n): round(hybrid_blended * n, 2) for n in request_counts},
    }
    return results
