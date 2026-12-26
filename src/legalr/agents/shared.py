"""Shared factory helpers and instruction builders for LegalR ADK agents."""

from __future__ import annotations

from typing import Any

from google.adk.agents import LlmAgent
from google.adk.models.base_llm import BaseLlm

from legalr.callbacks import (
    after_agent_citation_check,
    after_model_token_usage_log,
    after_tool_audit_log,
    before_model_guard,
    before_tool_hitl_gate,
)
from legalr.config import get_settings
from legalr.tools.search import (
    create_live_legal_search_tool,
    fetch_official_legal_source,
    lookup_current_law,
    record_grounded_source,
)


def build_base_instruction(
    role_instruction: str,
    *,
    include_revision_block: bool = True,
) -> str:
    """Wrap role instructions with mandatory R2 live lookup, R4 citations/dates, and judge feedback handling."""
    blocks = [
        role_instruction.strip(),
        """
## Mandatory Current-Law Lookup, Citation & Presentation Standards (EU + Romania)
- **Live Legal Lookup (R2):** Never rely solely on model training memory for current law, statutory validity, amendments, or regulatory thresholds. Before stating any legal rule or statutory conclusion, consult external/official sources using `lookup_current_law`, `fetch_official_legal_source`, or `google_search_agent` (or `google_search` where configured) targeting `legislatie.just.ro`, `eur-lex.europa.eu`, `curia.europa.eu`, `dataprotection.ro`, `edpb.europa.eu`, `scj.ro`, `ccr.ro`, and `portal.just.ro`.
- **Clean Prose + Single Sources Ledger (R4):** Keep the body of your response concise, scannable, and free of repetitive inline URLs or repeated `[MODIFICATION DATE: ...]` tags. Cite statutes naturally in prose (e.g., `Art. 1355 Codul Civil`, `Art. 33 GDPR`), and place a single compact **Sources & Modification Dates** Markdown table at the end listing every cited article/law with:
  1. Exact citation as referenced in the text,
  2. Official Source URL (from retrieved tool/search output), and
  3. Latest Modification Date (`YYYY-MM-DD` confirmed by `fetch_official_legal_source` / `lookup_current_law`), OR `MODIFICATION DATE: UNVERIFIED — <brief reason>`. Never invent or guess a modification date.
- **Clean Layout & Language Fidelity:** Mirror the user's language (`ro` or `en`) across all headings and notes; preserve exact Romanian civil-law terminology (*clauză penală*, *forță majoră*, *pact comisoriu*, *răspundere civilă*). Do NOT repeat tool-execution meta-commentary or stack multiple horizontal rules (`---`). Place a single concise supervision note (`[LAWYER SUPERVISION REQUIRED]` for EN or `[NECESITĂ VALIDARE JURIDICĂ]` for RO) only once at the very end of the response.
""".strip(),
    ]
    if include_revision_block:
        blocks.append(
            """
## Judge Revision Handling
If `{judge_feedback?}` is present below, address every finding by invoking your live legal lookup and deterministic tools, fix all missing/unverified citations or modification dates, and return the complete corrected deliverable:
{judge_feedback?}
""".strip()
        )
    return "\n\n".join(blocks)


def build_live_legal_tools(model: str | BaseLlm | None = None) -> list[Any]:
    """Return LegalR's standard external/live legal lookup and search tools."""
    settings = get_settings()
    resolved_model = model or settings.model.default
    tools: list[Any] = [
        lookup_current_law,
        fetch_official_legal_source,
        record_grounded_source,
    ]
    if settings.legal_lookup.enabled and settings.legal_lookup.google_search_enabled:
        tools.append(create_live_legal_search_tool(resolved_model))
    return tools


def build_legal_llm_agent(
    *,
    name: str,
    description: str,
    instruction: str,
    tools: list[Any] | None = None,
    sub_agents: list[Any] | None = None,
    output_key: str | None = None,
    verify_citations: bool = False,
    model_override: str | BaseLlm | None = None,
    disallow_transfer_to_parent: bool = False,
    disallow_transfer_to_peers: bool = False,
    after_model_callback: Any = None,
    generate_content_config: Any = None,
) -> LlmAgent:
    """Create an LlmAgent wired with LegalR's standard PII, HITL, and audit callbacks."""
    settings = get_settings()
    kwargs: dict[str, Any] = {
        "name": name,
        "model": model_override or settings.model.default,
        "description": description,
        "instruction": instruction,
        "tools": tools or [],
        "before_model_callback": before_model_guard,
        "before_tool_callback": before_tool_hitl_gate,
        "after_tool_callback": after_tool_audit_log,
        "disallow_transfer_to_parent": disallow_transfer_to_parent,
        "disallow_transfer_to_peers": disallow_transfer_to_peers,
    }
    if sub_agents is not None:
        kwargs["sub_agents"] = sub_agents
    if output_key is not None:
        kwargs["output_key"] = output_key
    if verify_citations:
        kwargs["after_agent_callback"] = after_agent_citation_check
    if after_model_callback is None:
        kwargs["after_model_callback"] = after_model_token_usage_log
    elif isinstance(after_model_callback, list):
        kwargs["after_model_callback"] = [after_model_token_usage_log, *after_model_callback]
    else:
        kwargs["after_model_callback"] = [after_model_token_usage_log, after_model_callback]
    if generate_content_config is not None:
        kwargs["generate_content_config"] = generate_content_config
    return LlmAgent(**kwargs)
