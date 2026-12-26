"""Deterministic Python tools for LegalR agents."""

from legalr.tools.dates import (
    calculate_gdpr_72h_deadline,
    calculate_legal_deadline,
    calculate_renewal_notice_date,
    get_ro_holidays,
    is_ro_business_day,
)
from legalr.tools.documents import (
    export_report,
    generate_redline_diff,
    list_matter_documents,
    parse_document,
    save_draft_document,
    segment_clauses,
)
from legalr.tools.knowledge import (
    get_jurisdiction_profile,
    list_templates,
    load_compliance_checklist,
    load_template,
    query_knowledge_base,
    query_playbook,
    render_template,
)
from legalr.tools.registry import (
    check_conflicts,
    get_matter_summary,
    register_matter,
    set_matter_context,
)
from legalr.tools.search import (
    build_authoritative_search_query,
    fetch_official_legal_source,
    lookup_current_law,
    record_grounded_source,
)
from legalr.tools.validators import (
    extract_and_verify_citations,
    mask_pii,
    scan_pii,
    validate_cnp,
    validate_cui,
    validate_iban,
)

__all__ = [
    "build_authoritative_search_query",
    "calculate_gdpr_72h_deadline",
    "calculate_legal_deadline",
    "calculate_renewal_notice_date",
    "check_conflicts",
    "export_report",
    "extract_and_verify_citations",
    "fetch_official_legal_source",
    "generate_redline_diff",
    "get_jurisdiction_profile",
    "get_matter_summary",
    "get_ro_holidays",
    "is_ro_business_day",
    "list_matter_documents",
    "list_templates",
    "load_compliance_checklist",
    "load_template",
    "lookup_current_law",
    "mask_pii",
    "parse_document",
    "query_knowledge_base",
    "query_playbook",
    "record_grounded_source",
    "register_matter",
    "render_template",
    "save_draft_document",
    "scan_pii",
    "segment_clauses",
    "set_matter_context",
    "validate_cnp",
    "validate_cui",
    "validate_iban",
]
