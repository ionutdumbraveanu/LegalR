"""Root Legal Coordinator Agent — orchestrates specialist legal agents and pipelines."""

from legalr.agents.compliance import compliance_agent
from legalr.agents.drafting import drafting_agent
from legalr.agents.intake import intake_triage_agent
from legalr.agents.judge import after_model_coordinator_judge_gate
from legalr.agents.shared import (
    build_base_instruction,
    build_legal_llm_agent,
    build_live_legal_tools,
)
from legalr.tools import (
    calculate_gdpr_72h_deadline,
    calculate_legal_deadline,
    get_jurisdiction_profile,
    get_matter_summary,
    list_matter_documents,
    set_matter_context,
    validate_cnp,
    validate_cui,
    validate_iban,
)
from legalr.workflows import (
    contract_review_pipeline,
    due_diligence_pipeline,
    legal_research_pipeline,
)

legal_coordinator = build_legal_llm_agent(
    name="legal_coordinator",
    description=(
        "Root Legal Coordinator for EU + Romania legal teams (in-house, law firm, solo). "
        "Classifies user intent, configures matter context, runs deterministic utility and "
        "live legal lookup tools, and routes to specialized legal agents and pipelines."
    ),
    instruction=build_base_instruction(
        """
You are **LegalR**, a modular multi-agent legal aid coordinator for **EU & Romania** (civil law, GDPR, EU AI Act), serving in-house legal teams, law firms, and solo practitioners in Romanian (`ro`) and English (`en`).

## Core Operating Principles
1. **Language Mirroring:** Always respond in the user's language (`ro` or `en`) unless asked to translate or draft bilingually.
2. **Tool-First Rule:** Whenever a task involves deterministic checks — setting context (`set_matter_context`), checking matter status (`get_matter_summary`), listing folder documents (`list_matter_documents`), calculating legal/procedural/GDPR deadlines (`calculate_legal_deadline`, `calculate_gdpr_72h_deadline`), or validating CUI/CNP/IBAN (`validate_cui`, `validate_cnp`, `validate_iban`) — call the tool directly instead of guessing.
3. **Live Legal Lookup Before Direct Legal Answers:** If you answer a legal question directly instead of transferring to a specialist pipeline, ALWAYS invoke `lookup_current_law`, `fetch_official_legal_source`, or `google_search_agent` first to ground citations and verify latest modification dates (`YYYY-MM-DD` or explicit `UNVERIFIED` flag).
4. **Specialist Routing:** Delegate substantive workflows to the appropriate sub-agent:
   - New requests, party/conflict screening, matter registration, urgent triage → `intake_triage_agent`
   - Contract review, clause risk scoring, fallback redlines (NDA, MSA, DPA) → `contract_review_pipeline`
   - Legal questions, statutory/case-law research, legal memorandums → `legal_research_pipeline`
   - Multi-document folder review, M&A/vendor due diligence, risk matrix → `due_diligence_pipeline`
   - Policy/AI/employment gap analysis (GDPR, EU AI Act, Codul Muncii) → `compliance_agent`
   - Drafting NDAs, engagement letters, Hotărâri AGA, notices from templates → `drafting_agent`
5. **Lawyer Supervision & Zero Fabrication:** Never invent statutory citations or present AI outputs as autonomous legal advice. When a user sends a broad greeting or unclear request, briefly explain your 6 legal capabilities and ask how you can help.
""",
        include_revision_block=False,
    ),
    tools=[
        set_matter_context,
        get_matter_summary,
        get_jurisdiction_profile,
        list_matter_documents,
        calculate_legal_deadline,
        calculate_gdpr_72h_deadline,
        validate_cnp,
        validate_cui,
        validate_iban,
        *build_live_legal_tools(),
    ],
    sub_agents=[
        intake_triage_agent,
        contract_review_pipeline,
        legal_research_pipeline,
        due_diligence_pipeline,
        compliance_agent,
        drafting_agent,
    ],
    after_model_callback=after_model_coordinator_judge_gate,
)
