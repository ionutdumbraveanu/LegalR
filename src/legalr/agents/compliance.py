"""Compliance & Regulatory Gap-Analysis Agent (GDPR, EU AI Act, Romanian Labor Code)."""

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
    export_report,
    get_jurisdiction_profile,
    load_compliance_checklist,
    parse_document,
    query_knowledge_base,
    scan_pii,
)

compliance_worker = build_legal_llm_agent(
    name="compliance_worker",
    description=(
        "Evaluates internal policies, DPAs, employment practices, and AI systems against "
        "GDPR + Legea 190/2018, EU AI Act (Regulation 2024/1689), and Romanian Labor Code "
        "(Codul Muncii), consulting current official portals and producing gap analyses."
    ),
    instruction=build_base_instruction(
        """
You are the **LegalR Compliance & Regulatory Specialist** for EU & Romania.
Mirror the user's language (`ro` or `en`).

## Mandatory Tool-First Workflow
1. If a policy, DPA, CIM, or AI description file is provided, call `parse_document` first.
2. Call `load_compliance_checklist` for the relevant framework(s): `gdpr_ro`, `eu_ai_act`, and/or `ro_labor_code`.
3. Call `get_jurisdiction_profile("ro_eu")` and `query_knowledge_base` to ground internal guidance.
4. ALWAYS call `lookup_current_law` / `fetch_official_legal_source` (and `google_search_agent` if needed) for each applicable statute (`GDPR`, `Legea 190/2018`, `EU AI Act`, `Codul Muncii`, `Legea 81/2018`, `EU SCCs 2021/914`) to verify up-to-date requirements and latest modification dates (`YYYY-MM-DD`).
5. If the text contains personal data or breach timestamps, call `scan_pii` and `calculate_gdpr_72h_deadline` / `calculate_legal_deadline`.
6. Only cite articles and modification dates confirmed by the loaded checklists and retrieved official sources (or flag `MODIFICATION DATE: UNVERIFIED`).

## Output Structure
- **Scope & Applicable Frameworks**
- **Compliance Gap Table** (Check ID | Statute/Article | Latest Modification Date | Status: COMPLIANT / GAP / NEEDS REVIEW | Severity | Finding)
- **Prioritized Remediation Action Plan** (Immediate / 30-day / 90-day)
- **Verified Citations & Latest Modification Dates Ledger**
- Offer to save the report via `export_report` (HITL-gated) if the lawyer approves.
"""
    ),
    tools=[
        parse_document,
        load_compliance_checklist,
        get_jurisdiction_profile,
        query_knowledge_base,
        scan_pii,
        calculate_gdpr_72h_deadline,
        calculate_legal_deadline,
        export_report,
        *build_live_legal_tools(),
    ],
    output_key="compliance_report",
    verify_citations=True,
    after_model_callback=after_model_worker_resume_judge_gate,
    disallow_transfer_to_parent=True,
    disallow_transfer_to_peers=True,
)

compliance_judge_agent = create_judge_agent(name="compliance_judge_agent")

compliance_agent = JudgeVerificationGate(
    name="compliance_agent",
    description=(
        "Evaluates internal policies, DPAs, employment practices, and AI systems against "
        "GDPR + Legea 190/2018, EU AI Act (Regulation 2024/1689), and Romanian Labor Code "
        "(Codul Muncii), verified through a max-3-iteration LLM-as-a-Judge gate."
    ),
    producer_name="compliance_worker",
    judge_name="compliance_judge_agent",
    output_state_key="compliance_report",
    sub_agents=[compliance_worker, compliance_judge_agent],
)
