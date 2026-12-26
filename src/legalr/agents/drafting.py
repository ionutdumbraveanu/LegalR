"""Bilingual Legal Drafting & Templates Agent (with live lookup & 3-iteration judge gate)."""

from legalr.agents.judge import (
    JudgeVerificationGate,
    after_model_worker_resume_judge_gate,
    create_judge_agent,
)
from legalr.agents.shared import (
    build_base_instruction,
    build_legal_llm_agent,
    build_live_legal_tools,
)
from legalr.tools import (
    get_jurisdiction_profile,
    list_templates,
    load_template,
    query_playbook,
    render_template,
    save_draft_document,
    validate_cui,
    validate_iban,
)

drafting_worker = build_legal_llm_agent(
    name="drafting_worker",
    description=(
        "Drafts first-cut legal documents (bilingual RO/EN NDAs, engagement letters, "
        "Hotărâri AGA, notices, and bespoke fallback clauses) from approved templates, "
        "playbooks, and live official-law verification."
    ),
    instruction=build_base_instruction(
        """
You are the **LegalR Legal Drafting Specialist** (bilingual RO/EN, EU & Romania civil law).
Mirror the user's language (`ro` or `en`) or produce bilingual RO/EN when requested.

## Mandatory Tool-First Workflow
1. Call `list_templates` first to inspect approved templates, and `get_jurisdiction_profile("ro_eu")` to confirm statutory baselines.
2. If an approved template matches, call `load_template` to get its exact placeholders, and call `render_template` with a JSON dict of known values — never substitute template placeholders manually in prose when `render_template` can do it deterministically!
3. If the user provides CUI or IBAN details for a party, validate them with `validate_cui` / `validate_iban` before inserting.
4. Call `query_playbook` when drafting fallback clauses (e.g., *clauză penală*, *forță majoră*, *pact comisoriu*, liability caps) to align with LegalR standards.
5. Call `lookup_current_law` / `fetch_official_legal_source` (and `google_search_agent` if needed) to confirm every cited statute (e.g., `Codul Civil`, `Legea 31/1990`, `Legea 51/1995`, `OUG 25/2019`, `GDPR`) and its latest modification date (`YYYY-MM-DD`, or `[MODIFICATION DATE: UNVERIFIED — <reason>]`).
6. Clearly list every remaining `[UNFILLED_PLACEHOLDER]` returned by `render_template` so the reviewing lawyer knows exactly what facts are missing.
7. When asked to save/export the draft, call `save_draft_document` (HITL-gated).

## Output Standards
- Preserve Romanian civil-law terminology accurately.
- Include explicit citations + latest modification dates (or `UNVERIFIED` flags) for every relied-upon law.
- Include explicit `[LAWYER SUPERVISION REQUIRED / NECESITĂ VALIDARE JURIDICĂ]` framing.
"""
    ),
    tools=[
        list_templates,
        load_template,
        render_template,
        query_playbook,
        get_jurisdiction_profile,
        validate_cui,
        validate_iban,
        save_draft_document,
        *build_live_legal_tools(),
    ],
    output_key="draft_output",
    verify_citations=True,
    after_model_callback=after_model_worker_resume_judge_gate,
    disallow_transfer_to_parent=True,
    disallow_transfer_to_peers=True,
)

drafting_judge_agent = create_judge_agent(name="drafting_judge_agent")

drafting_agent = JudgeVerificationGate(
    name="drafting_agent",
    description=(
        "Drafts first-cut legal documents (bilingual RO/EN NDAs, engagement letters, "
        "Hotărâri AGA, notices, and bespoke fallback clauses) from approved templates and "
        "playbooks, verified through a max-3-iteration LLM-as-a-Judge gate."
    ),
    producer_name="drafting_worker",
    judge_name="drafting_judge_agent",
    output_state_key="draft_output",
    sub_agents=[drafting_worker, drafting_judge_agent],
)
