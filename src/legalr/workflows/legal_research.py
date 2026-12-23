"""Legal Research & Memorandum Pipeline (ParallelAgent + Memo Synthesizer + Judge Gate)."""

from google.adk.agents import ParallelAgent, SequentialAgent
from google.adk.tools import google_search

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
from legalr.config import get_settings
from legalr.tools import (
    calculate_legal_deadline,
    export_report,
    get_jurisdiction_profile,
    query_knowledge_base,
)

_RESEARCH_MODEL = get_settings().model.research

# Note: google_search is isolated on dedicated search sub-agents for reliable cross-API compatibility.
eu_law_researcher = build_legal_llm_agent(
    name="eu_law_researcher",
    description="Searches official EU legal portals (EUR-Lex, CURIA, EDPB) for regulations, case law, and modification dates.",
    instruction="""
You are the **EU Law Researcher**.
Use `google_search` with site filters targeting official EU portals:
`site:eur-lex.europa.eu OR site:curia.europa.eu OR site:edpb.europa.eu`.

Extract exact Regulation/Directive numbers, article numbers, CJEU case numbers, official source URLs, and any consolidation / latest modification dates (`YYYY-MM-DD`).
Never rely solely on training memory or invent citations/URLs; if search returns no authoritative match or modification date, explicitly report what could not be verified.
""",
    tools=[google_search],
    output_key="eu_research_notes",
    model_override=_RESEARCH_MODEL,
    disallow_transfer_to_parent=True,
    disallow_transfer_to_peers=True,
)

ro_law_researcher = build_legal_llm_agent(
    name="ro_law_researcher",
    description="Searches official Romanian legal portals (legislatie.just.ro, dataprotection.ro, scj.ro) for statutes and latest amendments.",
    instruction="""
You are the **Romanian Law Researcher**.
Use `google_search` with site filters targeting official Romanian portals:
`site:legislatie.just.ro OR site:dataprotection.ro OR site:scj.ro OR site:ccr.ro OR site:portal.just.ro`.

Focus on current Romanian statutory sources (*Codul Civil*, *Codul Muncii*, *Codul de Procedură Civilă*, *Legea 31/1990*, *Legea 190/2018*, *Legea 8/1996*, *OUG 25/2019*).
Report exact article numbers, law numbers, official URLs, and latest consolidation/amendment dates (`YYYY-MM-DD`) when found; explicitly report if a modification date could not be verified. Never fabricate statutory provisions.
""",
    tools=[google_search],
    output_key="ro_research_notes",
    model_override=_RESEARCH_MODEL,
    disallow_transfer_to_parent=True,
    disallow_transfer_to_peers=True,
)

precedent_researcher = build_legal_llm_agent(
    name="precedent_researcher",
    description="Searches LegalR's local knowledge store (playbooks, checklists, precedents, jurisdiction profile).",
    instruction="""
You are the **Internal Precedent & Knowledge Researcher**.
ALWAYS call `query_knowledge_base` and `get_jurisdiction_profile("ro_eu")` to retrieve relevant internal guidance, terminology notes, playbooks, and checklists.
""",
    tools=[query_knowledge_base, get_jurisdiction_profile],
    output_key="precedent_research_notes",
    disallow_transfer_to_parent=True,
    disallow_transfer_to_peers=True,
)

research_fanout = ParallelAgent(
    name="legal_research_fanout",
    description="Runs EU law, Romanian law, and internal precedent research concurrently.",
    sub_agents=[eu_law_researcher, ro_law_researcher, precedent_researcher],
)

memo_synthesizer = build_legal_llm_agent(
    name="memo_synthesizer",
    description="Synthesizes parallel research into a grounded bilingual RO/EN legal memorandum with modification dates.",
    instruction=build_base_instruction(
        """
You are the **Legal Memorandum Synthesizer**.
Combine findings from:
- EU Law Research: `{eu_research_notes}`
- Romanian Law Research: `{ro_research_notes}`
- Internal Precedents & Playbooks: `{precedent_research_notes}`

## Mandatory Tool-First Actions
1. ALWAYS call `lookup_current_law` and `fetch_official_legal_source` (and `google_search_agent` for any gaps) for every relied-upon Romanian/EU statute or URL surfaced in `{eu_research_notes}` / `{ro_research_notes}` so official URLs and latest modification dates (`YYYY-MM-DD` or `UNVERIFIED`) are recorded in `verified_law_registry`.
2. Call `record_grounded_source` for any additional verified URL or case-law excerpt not already captured by `fetch_official_legal_source`.
3. If any procedural or statutory deadline calculation is required, call `calculate_legal_deadline` deterministically.
4. Mirror the user's language (`ro` or `en`).

## Memo Structure
1. **Question Presented / Problema Juridică**
2. **Executive Answer / Concluzie Preliminară**
3. **Applicable Legal Framework (EU & Romania)** — cite exact verified articles, official URLs, and latest modification dates (`YYYY-MM-DD`, or `[MODIFICATION DATE: UNVERIFIED — <reason>]`)
4. **Legal Analysis** — civil-law reasoning, preserving Romanian terms (*clauză penală*, *forță majoră*, *pact comisoriu*, etc.)
5. **Practical Risks & Recommended Next Steps**
6. **Verified Sources & Modification Dates Ledger**

Offer to save the memo via `export_report` (HITL-gated) if requested.
"""
    ),
    tools=[
        calculate_legal_deadline,
        export_report,
        *build_live_legal_tools(model=_RESEARCH_MODEL),
    ],
    output_key="legal_memo",
    verify_citations=True,
    model_override=_RESEARCH_MODEL,
    after_model_callback=after_model_worker_resume_judge_gate,
    disallow_transfer_to_parent=True,
    disallow_transfer_to_peers=True,
)

research_judge_agent = create_judge_agent(name="research_judge_agent")

research_judge_gate = JudgeVerificationGate(
    name="research_judge_gate",
    description="Verifies Legal Research Memorandums through up to 3 LLM-as-a-Judge iterations.",
    producer_name="memo_synthesizer",
    judge_name="research_judge_agent",
    output_state_key="legal_memo",
    sub_agents=[memo_synthesizer, research_judge_agent],
)

legal_research_pipeline = SequentialAgent(
    name="legal_research_pipeline",
    description=(
        "Parallel legal research and memo drafting pipeline covering EU law (EUR-Lex/CURIA), "
        "Romanian statutes (legislatie.just.ro), and internal precedents, with live portal "
        "verification and a 3-iteration LLM-as-a-Judge gate."
    ),
    sub_agents=[research_fanout, research_judge_gate],
)
