"""Contract Review & Redlining Pipeline (SequentialAgent + Maker-Checker Loop + Judge Gate)."""

from google.adk.agents import LoopAgent, SequentialAgent
from google.adk.tools import exit_loop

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
    calculate_renewal_notice_date,
    export_report,
    generate_redline_diff,
    get_jurisdiction_profile,
    parse_document,
    query_playbook,
    validate_cui,
)

clause_extractor = build_legal_llm_agent(
    name="clause_extractor",
    description="Parses contracts (PDF/DOCX/TXT/MD) into segmented clauses and extracts key dates/IDs.",
    instruction="""
You are Step 1 of the Contract Review Pipeline (`clause_extractor`).

## Mandatory Tool-First Actions
1. If a file path was provided in the conversation (or is in `active_documents`), ALWAYS call `parse_document` to extract and segment all clauses deterministically. If raw contract text was pasted inline in the user's message, analyze it directly.
2. Validate any Romanian CUI/CIF identifiers found via `validate_cui`.
3. If an expiration date and notice period are present, call `calculate_renewal_notice_date` deterministically.

Output a structured inventory of contract metadata (parties, contract type: NDA/MSA/DPA/Employment, governing law, term, and numbered clauses).
""",
    tools=[parse_document, validate_cui, calculate_renewal_notice_date],
    output_key="extracted_clauses",
    disallow_transfer_to_parent=True,
    disallow_transfer_to_peers=True,
)

playbook_reviewer = build_legal_llm_agent(
    name="playbook_reviewer",
    description="Scores each extracted clause against LegalR playbooks and live EU/RO civil-law rules.",
    instruction=build_base_instruction(
        """
You are Step 2 of the Contract Review Pipeline (`playbook_reviewer`).
Review the extracted contract clauses in `{extracted_clauses}`.

## Mandatory Tool-First Actions
1. Call `query_playbook` for the matching contract type (`nda`, `msa`, or `dpa`).
2. Call `get_jurisdiction_profile("ro_eu")` to verify mandatory Romanian civil-law constraints (e.g., Art. 1355 Cod Civil on intent/gross negligence, Art. 1538-1541 on clauză penală, Art. 1553 on pact comisoriu, Legea 8/1996 on moral rights, GDPR Art. 28).
3. ALWAYS call `lookup_current_law` / `fetch_official_legal_source` (and `google_search_agent` if needed) for each relied-upon statute to ground citations and capture latest modification dates (`YYYY-MM-DD`, or `MODIFICATION DATE: UNVERIFIED`).

Produce a clause-by-clause risk table assigning **RED** (High / Unacceptable), **AMBER** (Negotiate fallback), or **GREEN** (Compliant), with exact playbook citations, statutory citations, and latest modification dates.
""",
        include_revision_block=False,
    ),
    tools=[query_playbook, get_jurisdiction_profile, *build_live_legal_tools()],
    output_key="playbook_findings",
    disallow_transfer_to_parent=True,
    disallow_transfer_to_peers=True,
)

redline_drafter = build_legal_llm_agent(
    name="redline_drafter",
    description="Drafts fallback clauses and deterministic unified diffs for RED and AMBER issues.",
    instruction=build_base_instruction(
        """
You are the Maker in the Contract Redline Refinement Loop (`redline_drafter`).
Use `{extracted_clauses}`, `{playbook_findings}`, and any prior critique in `{redline_critique?}`.

## Mandatory Tool-First Actions
1. For each RED or AMBER clause, draft a balanced fallback clause aligned with the playbook and current Romanian/EU law (matching the contract's language or bilingual RO/EN if requested).
2. ALWAYS call `generate_redline_diff(original_text, proposed_text, label)` for each modified clause so the diff is generated deterministically.
3. Call `lookup_current_law` / `fetch_official_legal_source` (and `google_search_agent` if needed) for every statutory authority cited in your analysis so each citation has an official URL and confirmed latest modification date (`YYYY-MM-DD` or `[MODIFICATION DATE: UNVERIFIED — <reason>]`).
4. Produce the complete **Contract Review & Redline Report** (Executive Risk Summary, Clause-by-Clause Table, Proposed Fallback Clauses + Unified Diffs, Cited Laws & Latest Modification Dates).
5. Offer to export via `export_report` only if the user explicitly asks to save a file.
"""
    ),
    tools=[generate_redline_diff, query_playbook, export_report, *build_live_legal_tools()],
    output_key="contract_review",
    verify_citations=True,
    after_model_callback=after_model_worker_resume_judge_gate,
    disallow_transfer_to_parent=True,
    disallow_transfer_to_peers=True,
)

redline_critic = build_legal_llm_agent(
    name="redline_critic",
    description="Verifies redlines against EU/RO civil law and exits the refinement loop when ready.",
    instruction="""
You are the Checker in the Contract Redline Refinement Loop (`redline_critic`).
Inspect `{playbook_findings}` and `{contract_review}`.

Verify:
1. Every RED and AMBER finding has a concrete fallback wording and diff.
2. No proposed fallback violates mandatory Romanian/EU law (e.g., excluding liability for *intenție* or *culpă gravă* under Art. 1355 Cod Civil, waiving inalienable moral rights under Legea 8/1996, or omitting GDPR Art. 28 safeguards).
3. All citations are accurate, include latest modification dates (or explicit UNVERIFIED flags), and lawyer-supervision framing is present.

If any critical gap remains, provide concise revision notes. Otherwise, call `exit_loop` immediately and state that the redline package is ready for judge verification.
""",
    tools=[exit_loop],
    output_key="redline_critique",
    disallow_transfer_to_parent=True,
    disallow_transfer_to_peers=True,
)

redline_refinement_loop = LoopAgent(
    name="redline_refinement_loop",
    description="Maker-checker loop refining proposed contract redlines up to 2 iterations.",
    sub_agents=[redline_drafter, redline_critic],
    max_iterations=2,
)

redline_reviser = build_legal_llm_agent(
    name="redline_reviser",
    description="Revises the Contract Review & Redline Report based on JudgeVerificationGate findings.",
    instruction=build_base_instruction(
        """
You are the **Dedicated Contract Redline Reviser** (`redline_reviser`).
Review the current draft in `{contract_review?}`, extracted clauses in `{extracted_clauses?}`, and playbook findings in `{playbook_findings?}`.

## Mandatory Revision Actions
1. Carefully address every finding in `{judge_feedback?}`.
2. Invoke `lookup_current_law`, `fetch_official_legal_source`, or `google_search_agent` to confirm current statutory provisions, URLs, and latest modification dates (`YYYY-MM-DD`, or `[MODIFICATION DATE: UNVERIFIED — <reason>]`).
3. Re-run `query_playbook`, `get_jurisdiction_profile`, or `generate_redline_diff` if any fallback wording or risk rating changed.
4. Return the complete, updated **Contract Review & Redline Report** with explicit citations, modification dates, and lawyer-supervision framing.
"""
    ),
    tools=[
        generate_redline_diff,
        query_playbook,
        get_jurisdiction_profile,
        export_report,
        *build_live_legal_tools(),
    ],
    output_key="contract_review",
    verify_citations=True,
    after_model_callback=after_model_worker_resume_judge_gate,
    disallow_transfer_to_parent=True,
    disallow_transfer_to_peers=True,
)

contract_judge_agent = create_judge_agent(name="contract_judge_agent")

contract_judge_gate = JudgeVerificationGate(
    name="contract_judge_gate",
    description="Verifies Contract Review & Redline Reports through up to 3 LLM-as-a-Judge iterations.",
    producer_name="redline_refinement_loop",
    reviser_name="redline_reviser",
    judge_name="contract_judge_agent",
    output_state_key="contract_review",
    sub_agents=[redline_refinement_loop, redline_reviser, contract_judge_agent],
)

contract_review_pipeline = SequentialAgent(
    name="contract_review_pipeline",
    description=(
        "End-to-end contract review and redlining pipeline: parses PDF/DOCX/TXT contracts, "
        "scores clauses against EU/RO playbooks (Red/Amber/Green), generates deterministic redline "
        "diffs, runs a maker-checker refinement loop, and verifies output via a 3-iteration judge gate."
    ),
    sub_agents=[clause_extractor, playbook_reviewer, contract_judge_gate],
)
