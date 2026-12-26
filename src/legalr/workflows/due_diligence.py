"""Batch Document Review & Due Diligence Pipeline (Sequential + Parallel + Judge Gate)."""

from google.adk.agents import ParallelAgent, SequentialAgent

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
    calculate_legal_deadline,
    calculate_renewal_notice_date,
    export_report,
    get_jurisdiction_profile,
    list_matter_documents,
    parse_document,
    query_playbook,
)

doc_batch_loader = build_legal_llm_agent(
    name="doc_batch_loader",
    description="Discovers and parses all legal documents in a matter folder or file list.",
    instruction="""
You are Step 1 of the Due Diligence Pipeline (`doc_batch_loader`).

## Mandatory Tool-First Actions
1. If a directory path is provided, call `list_matter_documents` first.
2. Call `parse_document` on each relevant document (or the specified file paths) so the full text and clause breakdown are available deterministically.

Summarize the ingested document inventory (file name, format, clause count, parties, dates).
""",
    tools=[list_matter_documents, parse_document],
    output_key="dd_documents",
    disallow_transfer_to_parent=True,
    disallow_transfer_to_peers=True,
)

issue_spotter = build_legal_llm_agent(
    name="dd_issue_spotter",
    description="Identifies M&A / vendor due-diligence red flags across ingested documents against current law.",
    instruction=build_base_instruction(
        """
Analyze the ingested documents in `{dd_documents}` for legal red flags:
- Change-of-control termination or fee-acceleration triggers
- Uncapped or void liability exclusions (Art. 1355 Cod Civil)
- Broad IP/background IP assignment or invalid moral rights waivers (Legea 8/1996)
- Missing GDPR Art. 28 DPAs or unapproved non-EEA transfers
- Generic/ineffective *pact comisoriu* clauses (Art. 1553 Cod Civil)

Call `query_playbook` and `lookup_current_law` / `fetch_official_legal_source` (or `google_search_agent`) to ground issue severity, citations, and latest modification dates.
""",
        include_revision_block=False,
    ),
    tools=[query_playbook, *build_live_legal_tools()],
    output_key="dd_issues",
    disallow_transfer_to_parent=True,
    disallow_transfer_to_peers=True,
)

obligation_extractor = build_legal_llm_agent(
    name="dd_obligation_extractor",
    description="Extracts key dates, auto-renewal notice cutoffs, and recurring financial obligations.",
    instruction="""
From `{dd_documents}`, extract all key contractual dates, term lengths, auto-renewal windows, payment terms, and notice deadlines.
ALWAYS call `calculate_renewal_notice_date` or `calculate_legal_deadline` whenever notice cutoffs or deadlines can be computed from stated dates.
""",
    tools=[calculate_renewal_notice_date, calculate_legal_deadline],
    output_key="dd_obligations",
    disallow_transfer_to_parent=True,
    disallow_transfer_to_peers=True,
)

risk_classifier = build_legal_llm_agent(
    name="dd_risk_classifier",
    description="Scores each document by overall legal and regulatory risk under current EU/RO law.",
    instruction=build_base_instruction(
        """
Call `get_jurisdiction_profile("ro_eu")` and `lookup_current_law` / `fetch_official_legal_source` (or `google_search_agent`) for applicable statutes, and classify each document in `{dd_documents}` as `CRITICAL`, `HIGH`, `MEDIUM`, or `LOW` risk with concise rationale, citations, and latest modification dates.
""",
        include_revision_block=False,
    ),
    tools=[get_jurisdiction_profile, *build_live_legal_tools()],
    output_key="dd_risks",
    disallow_transfer_to_parent=True,
    disallow_transfer_to_peers=True,
)

dd_analysis_fanout = ParallelAgent(
    name="dd_analysis_fanout",
    description="Runs issue spotting, obligation/date extraction, and risk classification in parallel.",
    sub_agents=[issue_spotter, obligation_extractor, risk_classifier],
)

dd_matrix_compiler = build_legal_llm_agent(
    name="dd_matrix_compiler",
    description="Compiles consolidated Due Diligence Risk Matrix and Key-Dates Schedule with verified citations.",
    instruction=build_base_instruction(
        """
Compile a clean, lawyer-ready **Due Diligence Summary & Risk Matrix** from:
- Documents: `{dd_documents}`
- Red Flags: `{dd_issues}`
- Key Dates & Obligations: `{dd_obligations}`
- Risk Ratings: `{dd_risks}`

Ensure every statutory reference is verified via `lookup_current_law` / `fetch_official_legal_source` (or `google_search_agent`) with explicit citations, source URLs, and latest modification dates (`YYYY-MM-DD` or `[MODIFICATION DATE: UNVERIFIED — <reason>]`).

Format as:
1. **Executive Deal / Audit Summary**
2. **Due Diligence Matrix** (Markdown table: Document | Risk Tier | Key Red Flags | Governing Law & Citations | Recommended Condition Precedent / Remediation)
3. **Key Dates & Notice Calendar**
4. **Cited Laws & Latest Modification Dates Ledger**

Mirror the user's language (`ro` or `en`) and offer to export the matrix via `export_report` (HITL-gated).
"""
    ),
    tools=[export_report, *build_live_legal_tools()],
    output_key="dd_matrix",
    verify_citations=True,
    after_model_callback=after_model_worker_resume_judge_gate,
    disallow_transfer_to_parent=True,
    disallow_transfer_to_peers=True,
)

dd_judge_agent = create_judge_agent(name="dd_judge_agent")

dd_judge_gate = JudgeVerificationGate(
    name="dd_judge_gate",
    description="Verifies consolidated Due Diligence Matrices through up to 3 LLM-as-a-Judge iterations.",
    producer_name="dd_matrix_compiler",
    judge_name="dd_judge_agent",
    output_state_key="dd_matrix",
    sub_agents=[dd_matrix_compiler, dd_judge_agent],
)

due_diligence_pipeline = SequentialAgent(
    name="due_diligence_pipeline",
    description=(
        "Batch document review and due-diligence pipeline: loads folders of contracts/policies, "
        "runs parallel issue spotting, obligation/date extraction, and risk classification, and "
        "compiles a consolidated Due Diligence Matrix verified by a 3-iteration judge gate."
    ),
    sub_agents=[doc_batch_loader, dd_analysis_fanout, dd_judge_gate],
)
