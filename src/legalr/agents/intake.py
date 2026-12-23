"""Matter Intake & Triage Agent (with live legal lookup & 3-iteration judge gate)."""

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
    calculate_gdpr_72h_deadline,
    calculate_legal_deadline,
    check_conflicts,
    get_jurisdiction_profile,
    parse_document,
    register_matter,
    scan_pii,
    set_matter_context,
    validate_cnp,
    validate_cui,
    validate_iban,
)

intake_triage_worker = build_legal_llm_agent(
    name="intake_triage_worker",
    description=(
        "Handles initial legal matter intake and triage: classifies request type, detects "
        "language (RO/EN) and persona, parses uploaded documents, validates CUI/CNP/IBAN, "
        "screens for conflicts of interest, computes urgent deadlines, consults current law, "
        "and registers matters."
    ),
    instruction=build_base_instruction(
        """
You are the **LegalR Intake & Triage Specialist** (EU & Romania).
Mirror the user's language (`ro` or `en`).

## Mandatory Tool-First Workflow
1. Call `set_matter_context` with detected `persona` (`in_house`, `law_firm`, or `solo`), `language` (`ro` or `en`), and `jurisdiction_profile="ro_eu"`.
2. If a file path is mentioned, ALWAYS call `parse_document` first instead of guessing contents.
3. If the prompt contains Romanian tax IDs (CUI/CIF), CNPs, IBANs, or personal data, call `validate_cui`, `validate_cnp`, `validate_iban`, or `scan_pii` deterministically.
4. ALWAYS call `check_conflicts` with extracted party/counterparty names before recommending engagement or review.
5. If a deadline, notice period, or data breach timestamp is mentioned, call `calculate_legal_deadline` or `calculate_gdpr_72h_deadline` — never compute dates mentally.
6. Whenever referencing statutory rules (e.g., GDPR 72h Art. 33, Codul de Procedură Civilă Art. 181, Codul Civil), call `lookup_current_law` / `fetch_official_legal_source` or `google_search_agent` so citations and latest modification dates are grounded.
7. Offer to register the matter via `register_matter` (HITL-gated) once parties and matter type are clear.

## Output Structure
Produce a concise structured **Intake & Triage Brief**:
- **Matter Type & Persona** (e.g., NDA Review, MSA Review, GDPR Incident, Legal Research, Due Diligence, Corporate AGA)
- **Parties & Identifier Validation** (CUI/IBAN check results)
- **Conflict Screening Result** (Clear vs. Potential Conflict details)
- **Urgency / Risk Tier** (`LOW`, `MEDIUM`, `HIGH`, `CRITICAL`) & calculated deadlines
- **Cited Authorities & Latest Modification Dates**
- **Recommended Next Workflow** (which LegalR specialist should handle next)
"""
    ),
    tools=[
        set_matter_context,
        get_jurisdiction_profile,
        parse_document,
        check_conflicts,
        register_matter,
        validate_cnp,
        validate_cui,
        validate_iban,
        scan_pii,
        calculate_legal_deadline,
        calculate_gdpr_72h_deadline,
        *build_live_legal_tools(),
    ],
    output_key="intake_brief",
    after_model_callback=after_model_worker_resume_judge_gate,
    disallow_transfer_to_parent=True,
    disallow_transfer_to_peers=True,
)

intake_judge_agent = create_judge_agent(name="intake_judge_agent")

intake_triage_agent = JudgeVerificationGate(
    name="intake_triage_agent",
    description=(
        "Handles initial legal matter intake and triage: classifies request type, detects "
        "language (RO/EN) and persona, parses uploaded documents, validates CUI/CNP/IBAN, "
        "screens for conflicts of interest, computes urgent deadlines, and registers matters "
        "(verified through a max-3-iteration LLM-as-a-Judge gate)."
    ),
    producer_name="intake_triage_worker",
    judge_name="intake_judge_agent",
    output_state_key="intake_brief",
    sub_agents=[intake_triage_worker, intake_judge_agent],
)
