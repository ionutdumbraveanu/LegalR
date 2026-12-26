# LegalR Tools & Guardrails Reference

LegalR follows a strict **Tool-First** invariant: deterministic operations (parsing, deadline math, ID checksums, conflict checks, diffing, template rendering, official-portal HTTP fetching, and citation auditing) are implemented in Python under `src/legalr/tools/`, while cross-cutting safety policies are enforced via ADK callbacks under `src/legalr/callbacks/`.

---

## 1. Deterministic Tools (`src/legalr/tools/`)

All 33 public tool functions are exported from [src/legalr/tools/__init__.py](../src/legalr/tools/__init__.py).

### 1.1 Dates & Legal Deadlines (`dates.py`)
| Tool | Purpose |
| :--- | :--- |
| `get_ro_holidays` | Returns Romanian statutory public holidays (including Orthodox Easter & Pentecost) for a given year. |
| `is_ro_business_day` | Checks whether a `YYYY-MM-DD` date is a Romanian business day (excluding weekends and public holidays). |
| `calculate_legal_deadline` | Computes civil/procedural deadlines under **Art. 181 *Codul de Procedură Civilă*** (free-days *zile libere* rule, business-day rollover, calendar days, months, or years). |
| `calculate_gdpr_72h_deadline` | Computes the exact 72-hour **ANSPDCP** breach notification deadline under **GDPR Art. 33** from a discovery timestamp. |
| `calculate_renewal_notice_date` | Computes the last date to serve a non-renewal notice before an auto-renewing contract expires. |

### 1.2 Document Parsing, Diffing & Export (`documents.py`)
| Tool | HITL-Gated | Purpose |
| :--- | :---: | :--- |
| `list_matter_documents` | No | Lists supported files (`.pdf`, `.docx`, `.txt`, `.md`) in a matter directory. |
| `parse_document` | No | Extracts text and metadata from PDF (`pypdf`), DOCX (`python-docx`), TXT, or MD files and segments clauses deterministically. |
| `segment_clauses` | No | Splits raw contract text into numbered/titled clauses. |
| `generate_redline_diff` | No | Generates a deterministic unified diff between `original_text` and `proposed_text`. |
| `save_draft_document` | **Yes** | Saves a drafted legal document to `data/exports/` (requires lawyer HITL confirmation). |
| `export_report` | **Yes** | Exports a review, compliance, research, or due-diligence report to `data/exports/` (requires lawyer HITL confirmation). |

### 1.3 Knowledge, Playbooks, Checklists & Templates (`knowledge.py`)
| Tool | Purpose |
| :--- | :--- |
| `get_jurisdiction_profile` | Loads a jurisdiction profile (default `ro_eu`) with core statutes, authoritative domains, civil-law terminology notes, and RO/EN disclaimers. |
| `query_playbook` | Retrieves clause-level negotiation positions, fallbacks, and red flags for `nda`, `msa`, or `dpa`. |
| `load_compliance_checklist` | Loads structured regulatory checklists (`gdpr_ro`, `eu_ai_act`, `ro_labor_code`). |
| `query_knowledge_base` | Searches local playbooks, checklists, templates, and precedents via the active `KnowledgeStore`. |
| `list_templates` | Lists available legal document templates in `data/templates/`. |
| `load_template` | Loads a template's text and extracts its `[PLACEHOLDER]` variables. |
| `render_template` | Deterministically substitutes placeholders from a JSON dict and reports any remaining `[UNFILLED_PLACEHOLDER]` tokens. |

### 1.4 Matter Registry & Conflict Screening (`registry.py`)
| Tool | HITL-Gated | Purpose |
| :--- | :---: | :--- |
| `set_matter_context` | No | Updates session state (`persona`, `language`, `jurisdiction_profile`, `matter_id`). |
| `get_matter_summary` | No | Retrieves a registered matter's metadata and current session state summary. |
| `check_conflicts` | No | Screens client and counterparty names against existing matters in `RegistryStore` (SQLite) for potential conflicts of interest. |
| `register_matter` | **Yes** | Persists a new matter record into `data/registry/matters.db` (requires lawyer HITL confirmation). |

### 1.5 Live Official-Portal Lookup & Grounding (`search.py`)
| Tool | Purpose |
| :--- | :--- |
| `build_authoritative_search_query` | Builds site-restricted queries targeting allowlisted EU/RO official legal portals. |
| `lookup_current_law` | Resolves a statute name/ID against `ro_eu.yaml`, fetches official portal metadata over HTTPS (when enabled), extracts latest modification dates (`YYYY-MM-DD`), and records entries in `verified_law_registry`. |
| `fetch_official_legal_source` | Performs an **SSRF-safe** HTTPS fetch restricted strictly to allowlisted official domains (`legislatie.just.ro`, `eur-lex.europa.eu`, `curia.europa.eu`, `dataprotection.ro`, `edpb.europa.eu`, `portal.just.ro`, `scj.ro`, `ccr.ro`), parsing text excerpts and consolidation/modification dates. |
| `record_grounded_source` | Records a verified excerpt/URL into `grounded_sources` (and optionally updates `verified_law_registry`). |
| `create_live_legal_search_tool` *(factory)* | Creates an ADK `GoogleSearchAgentTool` (`google_search_agent`) wrapped for safe coexistence with function tools on non-search agents. |

> **Offline / Degraded Mode:** If outbound network access is unavailable or `LEGALR_LIVE_LOOKUP=false`, `lookup_current_law` and `fetch_official_legal_source` degrade gracefully, returning `status="unavailable"` and `modification_date_status="UNVERIFIED"` so the agent never invents dates.

### 1.6 Validators, PII Masking & Citation Auditing (`validators.py`)
| Tool | Purpose |
| :--- | :--- |
| `validate_cnp` | Validates a 13-digit Romanian Personal Numeric Code (CNP) using the official control-digit algorithm and extracts birth-date/county metadata. |
| `validate_cui` | Validates a Romanian Fiscal Identification Code (CUI/CIF, with optional `RO` VAT prefix) using the official `753217532` control-key algorithm. |
| `validate_iban` | Validates an IBAN (including Romanian `RO` 24-character IBANs) using ISO 13616 MOD-97-10. |
| `scan_pii` | Scans text for Romanian CNPs, IBANs, emails, and phone numbers without modifying the text. |
| `mask_pii` | Deterministically redacts valid Romanian CNPs (`[REDACTED_CNP]`) and IBANs (`[REDACTED_IBAN]`) and returns redaction counts. |
| `extract_and_verify_citations` | Extracts statutory/case citations from candidate text, cross-checks them against `grounded_sources` and `verified_law_registry`, and verifies that every cited law has either a registry-confirmed `YYYY-MM-DD` modification date or an explicit `UNVERIFIED` flag. |

---

## 2. ADK Guardrail Callbacks (`src/legalr/callbacks/`)

### 2.1 PII Masking & Supervision Framing (`pii_guard.py`)
- **Hook:** `before_model_guard` (`before_model_callback`)
- **Behavior:**
  1. When `guardrails.pii_masking_enabled` is `true`, masks raw Romanian CNPs and IBANs in outgoing `llm_request.contents` via `mask_pii()` and increments `state["pii_redactions"]`.
  2. Injects `[LEGALR_SUPERVISION_GUARDRAIL]` into `system_instruction` with the active jurisdiction profile, tool-first rule, zero-fabrication rule, and localized (`ro`/`en`) lawyer-supervision disclaimer.

### 2.2 Human-in-the-Loop Approval Gate (`hitl_gate.py`)
- **Hook:** `before_tool_hitl_gate` (`before_tool_callback`)
- **Protected Tools (`SENSITIVE_TOOLS`):**
  - `save_draft_document`
  - `export_report`
  - `register_matter`
- **Modes (`guardrails.hitl_mode` / `LEGALR_HITL_MODE`):**
  - `interactive` *(default)*: Calls `tool_context.request_confirmation()` with a truncated argument preview, records the request in `state["pending_approvals"]`, and pauses execution until the reviewing lawyer approves or rejects.
  - `auto_approve_local`: Logs the action in `state["approved_actions"]` and proceeds without pausing (intended for automated CI/unit tests).

### 2.3 Citation & Modification-Date Verification (`citation_check.py`)
- **Hook:** `after_agent_citation_check` (`after_agent_callback`)
- **Behavior:** Runs `extract_and_verify_citations()` on the agent's final output against `state["grounded_sources"]` and `state["verified_law_registry"]`. Stores the audit in `state["last_citation_audit"]` and appends prominent warning blocks if unverified citations (`[UNVERIFIED CITATIONS — REQUIRES LAWYER CHECK]`) or missing/unbacked modification dates (`[UNVERIFIED MODIFICATION DATES — REQUIRES LAWYER CHECK]`) are detected.

### 2.4 Structured Audit Logging & Cost Tracking (`audit_log.py`)
- **Hooks:** `after_tool_audit_log` (`after_tool_callback`) and `after_model_token_usage_log` (`after_model_callback`)
- **Behavior:**
  - Appends JSONL records to `logs/audit.jsonl` (configurable via `storage.audit_log_path`):
    - `event_type: "tool_call"` — timestamp, `matter_id`, `agent_name`, `tool_name`, SHA-256 hash of arguments (`args_sha256` to avoid logging raw sensitive payloads), and `status`.
    - `event_type: "llm_usage"` — timestamp, `matter_id`, `agent_name`, `model`, `pricing_profile`, `prompt_tokens`, `cached_tokens`, `output_tokens`, `thoughts_tokens`, `total_tokens`, `grounding_search_queries`, and `estimated_cost_usd`.
  - Automatically syncs outputs from search tools (`google_search`, `google_search_agent`) and live lookup tools (`lookup_current_law`, `fetch_official_legal_source`) into `state["grounded_sources"]` and `state["verified_law_registry"]`.
  - Maintains `state["token_usage_summary"]` (session totals and per-agent breakdowns) and exposes `estimate_llm_cost_usd()` and `simulate_google_suite_costs()` for cost modeling across Gemini models.
