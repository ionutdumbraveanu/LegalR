# LegalR — Multi-Agent Legal Aid Platform (Google ADK Blueprint)

> **Status:** Phases 1–3 Core Implemented + Production Audit Hardening Complete (R1–R4)  
> **Target Stack:** Python `google-adk` (local-first via `adk web` / `adk run`, cloud-ready for Cloud Run & Vertex AI Agent Engine)  
> **Jurisdiction & Languages:** EU + Romania (Civil Law, GDPR, EU AI Act, NIS2, DORA; Bilingual Romanian & English)  
> **Target Personas:** Modular platform supporting **In-House Corporate Legal Teams**, **Law Firms / Outside Counsel**, and **Solo / Generalist Legal Practitioners**

---

## 1. Executive Summary & Design Decisions

**LegalR** is a modular cluster of specialized AI agents built on **Google Agent Development Kit (ADK)** designed to assist legal teams across their day-to-day workflows while enforcing strict legal safety, citation grounding, and **Human-in-the-Loop (HITL)** governance.

### Core Design Choices
| Dimension | Decision | Rationale |
| :--- | :--- | :--- |
| **Personas** | Multi-persona (In-House, Law Firm, Solo) | Shared core legal primitives (intake, contracts, research, due diligence, compliance, drafting) configured via persona profiles and playbooks. |
| **Workflow Scope** | All 6 core legal domains | Full-suite modular cluster where each domain is an independent specialist agent or workflow pipeline behind a Root Coordinator. |
| **Jurisdiction** | EU + Romania (extensible profile system) | Anchors prompts, playbooks, and search allowlists in Romanian civil law and EU regulations while supporting Romanian & English seamlessly. |
| **Runtime & SDK** | Python `google-adk` (local-first) | Fastest iteration via `adk web` / CLI and rich Python document tooling (`pypdf`, `python-docx`), cleanly promotable to Cloud Run or Vertex AI Agent Engine. |
| **Knowledge & Data** | Local PDF/DOCX/MD + Pluggable Store + Live Official-Portal Lookup & Grounded Search | Zero-friction local development with a `KnowledgeStore` abstraction (local SQLite/YAML/JSON now, swappable to Vertex AI RAG Engine / GCS) paired with SSRF-safe live official-portal lookup and `GoogleSearchAgentTool` grounding so agents never rely solely on model memory. |
| **Safety & Governance** | ADK Callbacks + 3-Iteration LLM-as-a-Judge Gate + HITL + Audit Trail | Legal AI must never autonomously commit legal actions or fabricate citations/dates; callbacks enforce PII checks, R4 citation & modification-date verification, lawyer sign-off, and an iterative judge gate (max 3 iterations) prior to human handoff. |
| **Execution Philosophy** | **Tool-First (Deterministic Scripts Over LLM)** | Any operation that can be executed deterministically by code/scripts (parsing, diffing, date/deadline math, conflict checks, CNP/CUI/IBAN validation, official-portal HTTP/HTML metadata extraction, citation & modification-date auditing, template rendering) MUST be built as an ADK tool and called by agents rather than computed by the LLM. |

---

## 2. Research: What a Legal Team Does Day-to-Day

Legal work varies significantly by operating model, yet all legal teams share the same bottleneck: **high-volume unstructured text analysis, repetitive drafting against known standards, and strict accuracy/accountability requirements**.

### 2.1 Operating Models Compared

| Dimension | In-House Corporate Legal | Law Firms / Outside Counsel | Solo / Generalist Practitioners |
| :--- | :--- | :--- | :--- |
| **Primary Driver** | Risk control, business speed, cost containment | Billable leverage, analytical depth, client satisfaction | Time efficiency, breadth of coverage, low overhead |
| **Daily Bottlenecks** | Ad-hoc requests from Sales/HR/Procurement; contract review backlogs | Massive document sets (due diligence, discovery); deep statutory/case research | Juggling client intake, routine drafting, deadlines, and research alone |
| **AI Role** | **Gatekeeper & Accelerant:** Triage requests, enforce playbooks, self-service templates | **Co-Pilot & Producer:** Parallel research, batch document review, first-draft memos | **Force Multiplier:** Rapid intake summaries, template assembly, statutory lookups |
| **Key Success Metrics** | Contract turnaround time, % self-served low-risk requests, outside spend saved | Review hours compressed, memo quality & citation accuracy, realization rate | Response speed, reduced admin overhead, zero missed deadlines |

### 2.2 Day-to-Day Task Taxonomy & Agent Mapping

1. **Matter Intake & Triage**
   - *Reality:* Requests arrive unstructured via email, chat, or client calls ("Can we sign this vendor NDA?", "We got a formal notice from a supplier", "Client wants to incorporate an SRL"). Lawyers waste hours chasing missing facts, checking conflicts of interest, and routing work.
   - *Agent Aid:* Classifies matter type, detects persona & language (RO/EN), extracts structured metadata (parties, dates, governing law, deal value), runs conflict checks against the matter registry, assigns risk/urgency tier, and routes to the right specialist agent.

2. **Contract Lifecycle: Review & Redlining**
   - *Reality:* Reviewing third-party MSAs, NDAs, DPAs, SaaS agreements, leases, or employment contracts clause-by-clause against internal risk tolerances (liability caps, indemnities, IP ownership, termination, governing law/jurisdiction).
   - *Agent Aid:* Parses PDF/DOCX contracts, segments clauses, compares each clause against the team's **Playbook**, assigns Red/Amber/Green risk ratings, proposes fallback wording (in RO or EN), and runs an automated critique pass before presenting a lawyer-ready redline summary.

3. **Legal Research & Memorandum Drafting**
   - *Reality:* Answering concrete legal questions by cross-referencing Romanian codes/laws, EU regulations/directives, CJEU/national jurisprudence, and internal precedents, then structuring an actionable legal opinion or memo.
   - *Agent Aid:* Dispatches parallel research sub-agents (EU law, Romanian statutory law, internal precedents), synthesizes findings into a structured civil-law/IRAC memorandum with mandatory inline citations and explicit confidence/uncertainty flags.

4. **Document Review & Due Diligence**
   - *Reality:* M&A due diligence, litigation discovery, or vendor audits require reading dozens or hundreds of documents to extract change-of-control clauses, expiration/renewal dates, encumbrances, litigation risks, or missing signatures.
   - *Agent Aid:* Batch-ingests folders of PDFs/DOCX files, runs parallel extraction & issue-spotting workers, and outputs a consolidated due-diligence risk matrix and key-dates calendar.

5. **Compliance & Regulatory Monitoring**
   - *Reality:* Keeping internal policies, privacy notices, DPAs, and AI/IT practices aligned with evolving EU and Romanian regulations (GDPR, EU AI Act, NIS2, DORA, Romanian Labor Code / ANSPDCP guidance).
   - *Agent Aid:* Maps internal policy documents against structured regulatory checklists, highlights compliance gaps with article-level references, and drafts prioritized remediation tasks.

6. **Drafting & Templates**
   - *Reality:* Producing first drafts of recurring instruments — mutual/one-way NDAs, service agreements, DPAs, engagement letters, board/shareholder resolutions (*Hotărâri AGA*), formal notices (*Notificări*), or client update emails.
   - *Agent Aid:* Selects the approved template, populates variables from matter state, adapts clauses to the active jurisdiction profile and playbook, and flags every bracketed assumption for lawyer review.

### 2.3 The Non-Negotiable Constraint: The "Human-in-the-Loop" Last Mile
Across all legal environments, fully autonomous legal execution fails both ethically and operationally. LegalR is built around **governed human sign-off**:
- Agents **extract, analyze, compare, draft, and recommend**.
- Agents **never** send external communications, execute binding filings/contracts, or present outputs as formal legal advice without explicit human lawyer review and approval.
- Every substantive output carries an **audit trail** (inputs, retrieved sources, model decisions, human approvals).

---

## 3. Jurisdiction & Bilingual Strategy (EU + Romania)

### 3.1 Legal Anchors
LegalR ships with a primary **`ro_eu` Jurisdiction Profile** grounded in civil-law reasoning and EU supremacy:
- **Romanian Primary Legislation:**
  - *Codul Civil* (Legea nr. 287/2009) — contracts, obligations, liability, prescription
  - *Codul de Procedură Civilă* (Legea nr. 134/2010) — jurisdiction, procedural deadlines
  - *Codul Muncii* (Legea nr. 53/2003) — employment contracts, termination, restrictive covenants
  - *Legea societăților* (Legea nr. 31/1990) — corporate governance, SRL/SA, AGA resolutions
  - *Legea nr. 190/2018* — Romanian GDPR implementation measures & ANSPDCP enforcement
- **European Union Frameworks:**
  - **GDPR** (Regulation (EU) 2016/679)
  - **EU AI Act** (Regulation (EU) 2024/1689)
  - **NIS2** (Directive (EU) 2022/2555) & **DORA** (Regulation (EU) 2022/2554)
  - **DSA / DMA** & EU Consumer Protection Directives

### 3.2 Authoritative Search Allowlist & Live Current-Law Lookup (R2)
Agents must not rely solely on model training knowledge. LegalR provides deterministic, SSRF-safe live lookup tools (`lookup_current_law`, `fetch_official_legal_source`, `create_live_legal_search_tool` via ADK `GoogleSearchAgentTool`, and `record_grounded_source` in `src/legalr/tools/search.py`) scoped strictly to official legal portals:
- `legislatie.just.ro` (Portal Legislativ — official consolidated Romanian legislation)
- `eur-lex.europa.eu` (Official EU law repository)
- `curia.europa.eu` (Court of Justice of the European Union)
- `dataprotection.ro` (ANSPDCP — Romanian DPA)
- `edpb.europa.eu` (European Data Protection Board)
- `portal.just.ro` / `scj.ro` (Romanian courts / High Court of Cassation and Justice)
- `ccr.ro` (Constitutional Court of Romania)

When outbound HTTPS access or Gemini/Vertex AI credentials are unavailable (e.g., offline or sandboxed environments), `lookup_current_law` and `fetch_official_legal_source` degrade gracefully with `status="unavailable"` and `modification_date_status="UNVERIFIED"` rather than fabricating dates or citations.

### 3.3 Bilingual (Romanian & English) Behavior
- **Automatic Language Mirroring:** Respond in the language of the user's request (RO or EN) unless explicitly asked to translate or produce a bilingual deliverable.
- **Terminology Fidelity:** Preserve exact Romanian statutory terms (*răspundere civilă contractuală*, *clauză penală*, *forță majoră*, *caz fortuit*, *pact comisoriu*) alongside accurate English equivalents when working cross-border, avoiding misleading common-law false friends (e.g., *consideration*, *estoppel*) in civil-law analysis.
- **Bilingual Contract Support:** Support reviewing English contracts governed by Romanian law (common in Romanian tech/B2B SaaS) and generating side-by-side RO/EN redlines.

### 3.4 Extensible Jurisdiction Profile Schema & Config/Data Audit (R1)
Jurisdiction knowledge lives in validated YAML config files (`config/jurisdictions/ro_eu.yaml`) containing:
- `jurisdiction_id`, `legal_tradition` (`civil_law` | `common_law` | `hybrid`)
- `supported_languages` (`["ro", "en"]`)
- `core_statutes` (15 `statute_id`-keyed instruments in `ro_eu.yaml` with canonical names, official portal URLs, `latest_modification_date`, and `modification_date_status`)
- `authoritative_domains` (allowlist for SSRF-safe live fetching and grounded search)
- `disclaimer_templates` (per language)

`legalr.config.validate_all_configs_and_data()` programmatically validates `config/settings.yaml`, jurisdiction profiles, playbooks (`PlaybookSpec`), compliance checklists (`ComplianceChecklistSpec`), templates (placeholder hygiene), and sample documents (including Mod-11 CUI checksums). Adding US, UK, DE, or FR later requires adding a new profile file and playbook set — not rewriting agent logic.

---

## 4. Google ADK Multi-Agent Architecture

### 4.1 High-Level Topology

```mermaid
flowchart TD
    User["User (RO / EN)"] --> Entry["ADK Runner (adk web / CLI / API)"]
    Entry --> Coord["legal_coordinator (LlmAgent + after_model_coordinator_judge_gate)"]

    subgraph Callbacks["Global ADK Callback Guardrails"]
        CB1["before_model: PII Masking + UPL Guardrail"]
        CB2["before_tool: HITL Approval Gate"]
        CB3["after_tool: Structured Audit & Grounding Logger"]
        CB4["after_agent: R4 Citation & Modification-Date Verifier"]
        CB5["JudgeVerificationGate: Max 3-Iteration LLM-as-a-Judge"]
    end

    Coord --- Callbacks

    Coord --> Intake["intake_triage_agent (JudgeVerificationGate)"]
    Coord --> Contract["contract_review_pipeline (SequentialAgent)"]
    Coord --> Research["legal_research_pipeline (SequentialAgent)"]
    Coord --> DD["due_diligence_pipeline (SequentialAgent)"]
    Coord --> Comp["compliance_agent (JudgeVerificationGate)"]
    Coord --> Draft["drafting_agent (JudgeVerificationGate)"]

    subgraph ContractPipe["Contract Review Pipeline"]
        C1["clause_extractor"] --> C2["playbook_reviewer"]
        C2 --> C3["redline_drafter"]
        C3 --> C4["contract_judge_gate (JudgeVerificationGate + redline_reviser, max 3)"]
    end
    Contract --> ContractPipe

    subgraph ResearchPipe["Legal Research Pipeline"]
        R1["ParallelAgent: eu_law_researcher | ro_law_researcher | precedent_researcher"] --> R2["research_judge_gate (JudgeVerificationGate + memo_synthesizer, max 3)"]
    end
    Research --> ResearchPipe

    subgraph DDPipe["Due Diligence Pipeline"]
        D1["doc_batch_loader"] --> D2["ParallelAgent: dd_issue_spotter | dd_obligation_extractor | dd_risk_classifier"]
        D2 --> D3["dd_judge_gate (JudgeVerificationGate + dd_matrix_compiler, max 3)"]
    end
    DD --> DDPipe
```

### 4.2 Agent Roster & ADK Patterns

| Agent / Pipeline | ADK Type | Responsibility | Key Tools & State Keys |
| :--- | :--- | :--- | :--- |
| **`legal_coordinator`** | `LlmAgent` (Root) | Greets user, detects persona (`in_house` / `law_firm` / `solo`), language (`ro` / `en`), and intent; initializes matter state; routes to specialist `sub_agents`; direct replies pass through `after_model_coordinator_judge_gate`. | `set_matter_context`, `get_matter_summary`, `lookup_current_law`, `fetch_official_legal_source`, `GoogleSearchAgentTool`; delegates via `sub_agents` |
| **`intake_triage_agent`** | `JudgeVerificationGate` wrapping `intake_triage_worker` | Classifies incoming requests, extracts structured matter metadata (parties, dates, governing law, value), checks local conflict registry, assigns urgency/risk tier, and recommends next specialist. | `extract_intake_metadata`, `check_conflicts`, `register_matter` (HITL-gated), `lookup_current_law`, `GoogleSearchAgentTool` → writes `state["intake_brief"]` |
| **`contract_review_pipeline`** | `SequentialAgent` ending in `JudgeVerificationGate` | **Step 1 (`clause_extractor`):** Parses contract into structured clauses.<br>**Step 2 (`playbook_reviewer`):** Scores clauses against playbook (Red/Amber/Green) + current law.<br>**Step 3 (`redline_drafter`):** Drafts redlines & fallback wording.<br>**Step 4 (`contract_judge_gate`, max 3 iterations):** Audits redlines/citations/dates and loops back to `redline_reviser` on rejection before human handoff. | `parse_document`, `query_playbook`, `lookup_current_law`, `fetch_official_legal_source`, `GoogleSearchAgentTool`, `export_report` (HITL-gated) → writes `state["contract_review"]` |
| **`legal_research_pipeline`** | `SequentialAgent` wrapping `ParallelAgent` + `JudgeVerificationGate` | **Step 1 (Parallel):** `eu_law_researcher` (`google_search`), `ro_law_researcher` (`google_search`), and `precedent_researcher` (local RAG).<br>**Step 2 (`research_judge_gate`, max 3 iterations):** Wraps `memo_synthesizer` to produce and judge-verify a structured legal memo with grounded citations and latest modification dates. | `google_search`, `lookup_current_law`, `fetch_official_legal_source`, `query_knowledge_base`, `extract_and_verify_citations` → writes `state["legal_memo"]` |
| **`due_diligence_pipeline`** | `SequentialAgent` wrapping `ParallelAgent` + `JudgeVerificationGate` | **Step 1 (`doc_batch_loader`):** Loads batch of documents from a matter folder.<br>**Step 2 (Parallel):** `dd_issue_spotter`, `dd_obligation_extractor`, and `dd_risk_classifier` extract obligations/dates, spot red flags, and classify risk with live-law checks.<br>**Step 3 (`dd_judge_gate`, max 3 iterations):** Wraps `dd_matrix_compiler` to verify the consolidated Due Diligence Matrix before handoff. | `list_matter_documents`, `parse_document`, `lookup_current_law`, `GoogleSearchAgentTool`, `export_report` (HITL-gated) → writes `state["dd_matrix"]` |
| **`compliance_agent`** | `JudgeVerificationGate` wrapping `compliance_worker` | Evaluates internal policies, DPAs, or AI system descriptions against GDPR, EU AI Act, and Romanian labor/privacy checklists with live regulatory lookup; outputs gap analysis & remediation plan. | `parse_document`, `load_compliance_checklist`, `lookup_current_law`, `fetch_official_legal_source`, `GoogleSearchAgentTool` → writes `state["compliance_report"]` |
| **`drafting_agent`** | `JudgeVerificationGate` wrapping `drafting_worker` | Generates first drafts (NDAs, Engagement Letters, *Hotărâri AGA*) from approved templates + matter state, checking current statutory requirements and highlighting all assumptions in `[BRACKETS]`. | `list_templates`, `load_template`, `render_template`, `query_playbook`, `lookup_current_law`, `GoogleSearchAgentTool`, `save_draft_document` (HITL-gated) → writes `state["draft_output"]` |

### 4.3 Session State Schema
ADK `session.state` acts as the shared "Matter File" and grounding/verification ledger across agent handoffs:
```python
{
    "matter_id": "MAT-2026-0001",
    "persona": "in_house",           # "in_house" | "law_firm" | "solo"
    "language": "ro",                # "ro" | "en"
    "jurisdiction_profile": "ro_eu",
    "active_documents": [
        {"doc_id": "doc_1", "path": "data/samples/sample_vendor_nda.txt", "type": "contract"}
    ],
    "intake_brief": {},
    "contract_review": {},
    "legal_memo": {},
    "dd_matrix": {},
    "compliance_report": {},
    "draft_output": {},
    "grounded_sources": [],          # Retrieved official portal & Google Search URLs/excerpts
    "verified_law_registry": {},     # Statute ID / citation -> confirmed latest modification date (YYYY-MM-DD) or UNVERIFIED
    "deterministic_citation_audit": {},  # Output of extract_and_verify_citations()
    "judge_iteration": 1,            # Current iteration (1..3)
    "judge_max_iterations": 3,
    "judge_feedback": "",            # Concrete JudgeIssue feedback returned on rejection
    "judge_verdict": {},             # Latest JudgeVerdict JSON
    "pending_approvals": [],         # HITL queue
    "audit_events": []               # Summary references to JSONL audit log
}
```

---

## 5. Shared Tools, Knowledge & Data Layer

### 5.0 Tool-First Principle (Deterministic Scripts Over LLM)
LegalR follows a strict **Tool-First** architecture:
- **Build a tool whenever code can do the job:** If a subtask can be performed deterministically by a Python script or library, developers must implement it as an ADK tool under `src/legalr/tools/` and instruct agents to invoke it first — never ask the LLM to "eyeball" or approximate deterministic operations.
- **Concrete examples of mandatory script/tool offloading:**
  - Document parsing, clause segmentation, and article-number extraction (`pypdf`, `python-docx`, regex/AST parsers)
  - Statutory deadline & prescription date calculations (e.g., procedural deadlines under *Codul de Procedură Civilă*, GDPR 72-hour breach window, contract renewal/notice dates)
  - Conflict-of-interest matching against the matter registry (normalized & fuzzy string matching)
  - PII detection & Romanian identifier validation (CNP checksum, CUI/CIF, IBAN)
  - Redline diff generation & DOCX tracked-change / table rendering
  - Template variable substitution & placeholder validation (ensuring no unreplaced `[PLACEHOLDER]` slips through silently)
  - Official-portal HTTP fetching, SSRF validation, and HTML/metadata parsing for latest law modification dates (`httpx`, `lxml`)
  - Citation extraction, `verified_law_registry` cross-referencing, and anti-hallucination modification-date auditing (`extract_and_verify_citations`, `format_citation_ledger_markdown`)
- **LLM Role:** Reserve LLM calls for genuinely semantic tasks — legal reasoning, clause risk interpretation, bilingual drafting nuance, synthesis, and intent routing — always grounded in deterministic tool outputs.

### 5.1 Document Ingestion & Export
- **Input formats:** PDF (`pypdf` / `pdfplumber`), DOCX (`python-docx`), Markdown / TXT.
- **Chunking & Structure Preservation:** Preserve clause/article numbering (`Art. 1`, `Section 4.2`, `Clauza 7`) during parsing so citations and redlines map cleanly back to exact document locations.
- **Output formats:** Structured Markdown reports, DOCX drafts/redline tables, and CSV/JSON matrices for due diligence.

### 5.2 Pluggable RAG & Playbook Store (`KnowledgeStore` Protocol)
All knowledge retrieval goes through an abstract Python protocol (`src/legalr/storage/base.py`):
- **Local Adapter (Phase 1–2):** Local vector index (ChromaDB or FAISS) + YAML/Markdown playbooks and templates under `data/playbooks/`, `data/templates/`, and `data/precedents/`.
- **Cloud Adapter (Phase 4):** Swappable Vertex AI RAG Engine / Vertex AI Search + GCS bucket storage without changing a single agent or tool signature.

### 5.3 Matter Registry & Conflict Checker
- Local SQLite/JSON matter registry (`data/registry/matters.db`) storing client names, counterparties, matter IDs, and status so `intake_triage_agent` can perform deterministic conflict-of-interest screening.

---

## 6. Legal Safety, ADK Callbacks, Judge Verification & HITL

LegalR enforces guardrails at the framework level using ADK callbacks and a dedicated iterative judge gate rather than relying solely on prompt instructions:

1. **`before_model_callback` (`pii_guard.py` — PII & Scope Guardrail)**
   - Scans outbound prompt payloads for high-sensitivity Romanian/EU PII patterns (e.g., CNP — *Cod Numeric Personal*, IBAN, passport/CI numbers) and masks/tokenizes them before LLM invocation (configurable via `guardrails.pii_masking_enabled`).
   - Injects the active jurisdiction profile and non-legal-advice / lawyer-supervision framing.

2. **`before_tool_callback` (`hitl_gate.py` — HITL Approval Gate)**
   - Intercepts sensitive or state-mutating tools (`save_draft_document`, `export_report`, `register_matter`, or any future external communication integration).
   - Pauses execution using ADK's `request_confirmation()` pattern (`hitl_mode: "interactive"`), presents the exact action summary + risk level to the human lawyer, and only proceeds upon explicit approval.

3. **`after_agent_callback` (`citation_check.py` — R4 Citation & Modification-Date Verifier)**
   - Runs `extract_and_verify_citations()` on legal outputs to verify both statutory citations and their stated latest modification dates (`YYYY-MM-DD`) against `verified_law_registry` and `grounded_sources`.
   - Marks a modification date `VERIFIED` only when confirmed in `verified_law_registry` and matching the stated date; flags ungrounded citations (`[UNVERIFIED CITATION — REQUIRES LAWYER CHECK]`) and unbacked/missing dates (`[MODIFICATION DATE: UNVERIFIED — <reason>]`) and appends a formatted citation ledger via `format_citation_ledger_markdown()`.

4. **`after_tool_callback` (`audit_log.py` — Audit Trail & Grounding Logger)**
   - Appends structured JSONL audit records (`timestamp`, `matter_id`, `agent_name`, `tool_name`, `input_hash`, `approval_status`, plus retrieved search/lookup grounding metadata) to `logs/audit.jsonl` (swappable to Cloud Logging / BigQuery in production).

5. **3-Iteration LLM-as-a-Judge Verification Gate (`agents/judge.py` — R3)**
   - Wraps every user-facing specialist (`intake_triage_agent`, `compliance_agent`, `drafting_agent`) and workflow (`contract_judge_gate` with `redline_reviser`, `research_judge_gate`, `dd_judge_gate`) in `JudgeVerificationGate` with `judge.max_iterations = 3`.
   - Direct `legal_coordinator` replies pass through `after_model_coordinator_judge_gate`, and HITL-resumed worker turns pass through `after_model_worker_resume_judge_gate`.
   - On each iteration, the judge evaluates current-law grounding, explicit citations, latest modification dates, civil-law/bilingual fidelity, and PII/HITL compliance, emitting a structured `JudgeVerdict` (`passed`, `summary`, `issues`, `verified_citations`, `unverified_items`), backed by deterministic safety overrides.
   - If rejected, concrete `JudgeIssue` feedback (`judge_feedback`) is sent back to the producing agent/reviser to fix via tools and re-submit. If issues still remain after iteration 3, the gate terminates and hands off to the human flagged with `**[JUDGE VERIFICATION: UNRESOLVED AFTER 3 ITERATIONS — HANDED OFF FOR LAWYER REVIEW]**`, remaining findings, and unverified items.

---

## 7. Repository Structure & Tech Stack

### 7.1 Current Directory Layout
```text
LegalR/
├── AGENTS.md                        # Onboarding & navigation guide for AI coding agents
├── plan.md                          # This architectural & research blueprint
├── pyproject.toml                   # Python project config, dependencies (managed via uv)
├── .env.example                     # API keys / Vertex AI / LEGALR_* guardrail overrides
├── config/
│   ├── settings.yaml                # Model, guardrails (require_modification_dates), legal_lookup, judge (max_iterations=3), storage
│   └── jurisdictions/
│       └── ro_eu.yaml               # 15 statute_id-keyed EU + RO instruments, allowlists, RO/EN disclaimers
├── data/
│   ├── playbooks/                   # Contract review playbooks (dpa_gdpr, msa_ro_eu, nda_ro_eu)
│   ├── templates/                   # Bilingual RO/EN legal templates (nda_bilingual_ro_en, engagement_letter_en, hotarare_aga_ro)
│   ├── compliance_checklists/       # GDPR (RO), EU AI Act, RO Labor Code checklists
│   └── samples/                     # Validated anonymized sample documents (sample_saas_msa.md, sample_vendor_nda.txt)
├── src/
│   └── legalr/
│       ├── __init__.py
│       ├── agent.py                 # ADK entrypoint exporting `root_agent` (for `adk web`)
│       ├── config.py                # Pydantic settings, audit schemas, `validate_all_configs_and_data()`, jurisdiction loaders
│       ├── agents/
│       │   ├── shared.py            # Shared LlmAgent builder, callback wiring & live-lookup defaults
│       │   ├── judge.py             # `JudgeVerificationGate` (max 3 iterations), `JudgeVerdict`, after_model gates
│       │   ├── coordinator.py       # Root Legal Coordinator
│       │   ├── intake.py            # Judge-gated Matter Intake & Triage Agent
│       │   ├── compliance.py        # Judge-gated Compliance & Regulatory Agent
│       │   └── drafting.py          # Judge-gated Drafting & Templates Agent
│       ├── workflows/
│       │   ├── contract_review.py   # Sequential Contract Pipeline + `redline_reviser` & `contract_judge_gate`
│       │   ├── legal_research.py    # Parallel (EU/RO/Precedent) + `research_judge_gate`
│       │   └── due_diligence.py     # Batch Parallel Document Review + `dd_judge_gate`
│       ├── tools/
│       │   ├── dates.py             # Deterministic statutory deadline & prescription math
│       │   ├── documents.py         # PDF / DOCX / MD parsing, clause splitting & structured export
│       │   ├── knowledge.py         # Playbook, checklist, template rendering & RAG search tools
│       │   ├── registry.py          # Matter registry & conflict check tools
│       │   ├── search.py            # SSRF-safe official-portal lookup, `GoogleSearchAgentTool` wrapper & grounding ledger
│       │   └── validators.py        # CNP/CUI/IBAN validation, R4 citation & modification-date verifier
│       ├── callbacks/
│       │   ├── pii_guard.py         # before_model PII & UPL guardrails
│       │   ├── hitl_gate.py         # before_tool human approval gate
│       │   ├── citation_check.py    # after_agent R4 citation & modification-date verification
│       │   └── audit_log.py         # after_tool structured JSONL audit & grounding logger
│       └── storage/
│           ├── base.py              # KnowledgeStore & RegistryStore protocols
│           └── local_store.py       # Local SQLite/YAML/JSON implementations
├── tests/
│   ├── unit/                        # Config/data audit, legal lookup/dates, citations/mod-dates, dates, documents, registry/callbacks, validators
│   ├── integration/                 # Agent graph topology, live-lookup & judge-gate wiring, scripted 3-iteration & HITL tests
│   └── evals/                       # ADK eval sets (.evalset.json) for RO & EN legal tasks
└── logs/                            # Local audit logs (gitignored)
```

### 7.2 Core Dependencies
- **Runtime:** Python `>=3.11`, `uv` for virtual environments and lockfiles
- **Agent Framework:** `google-adk>=1.0.0`
- **Live Legal Portal Lookup:** `httpx>=0.27.0`, `lxml>=5.0.0`
- **Document & Config Processing:** `pypdf>=5.0.0`, `python-docx>=1.1.2`, `pydantic>=2.9.0`, `pyyaml>=6.0.2`
- **Local Storage:** SQLite (stdlib) + YAML/Markdown/JSON local stores
- **Testing & Quality:** `pytest>=8.3.0`, `pytest-asyncio>=0.24.0`, `ruff>=0.8.0`

### 7.3 Local Development, Live Prerequisites & Cloud Promotion Path
- **Local UI:** `.venv/bin/adk web src` (or `uv run adk web src`)
- **Local CLI:** `.venv/bin/adk run src/legalr`
- **Tests & Lint:** `.venv/bin/pytest -v` and `.venv/bin/ruff check src tests`
- **Live Lookup & Grounding Prerequisites:**
  - `google_search` / `GoogleSearchAgentTool` grounding requires `GOOGLE_API_KEY` (Gemini Developer API) or Vertex AI credentials (`GOOGLE_GENAI_USE_VERTEXAI=TRUE`, `GOOGLE_CLOUD_PROJECT`, `GOOGLE_CLOUD_LOCATION`, and ADC).
  - Live official-portal verification (`lookup_current_law`, `fetch_official_legal_source`, and optional live integration test `test_live_gemini_and_official_portal_verification_optional`) requires outbound HTTPS access to the allowlisted official EU/RO portals.
- **Cloud Deployment (Phase 4):**
  - Containerize via `adk deploy cloud_run` or deploy managed via **Vertex AI Agent Engine** (`adk deploy agent_engine`).
  - Swap `local_store.py` → Vertex AI RAG Engine + GCS + BigQuery audit sink via `config/settings.yaml`.

---

## 8. Phased Implementation Roadmap & Evaluation Plan

### Phase 0 — Research & Architecture *(Completed)*
- [x] Research legal team workflows across in-house, law firm, and solo personas
- [x] Finalize EU + Romania bilingual scope, ADK architecture, and safety guardrails
- [x] Author `plan.md` and `AGENTS.md`

### Phase 1 — Core Foundation + Intake + Contract Review (MVP) *(Completed)*
- [x] Scaffold `pyproject.toml`, `config/jurisdictions/ro_eu.yaml`, and `src/legalr/` package layout.
- [x] Implement deterministic tools (`documents.py`, `dates.py`, `validators.py`, `registry.py`, `knowledge.py`, `search.py`) and core callbacks (`pii_guard.py`, `hitl_gate.py`, `audit_log.py`).
- [x] Build `legal_coordinator`, `intake_triage_agent`, and `contract_review_pipeline` with RO/EN NDA, MSA & DPA playbooks.
- [x] Verify agent graph, tool schemas, callbacks, and deterministic tools via `pytest`.

### Phase 2 — Legal Research + Drafting + Local RAG *(Completed)*
- [x] Implement pluggable `KnowledgeStore` (`local_store.py`) and bilingual templates (NDA, Engagement Letter, *Hotărâre AGA*).
- [x] Build `legal_research_pipeline` (Parallel EU + RO + Precedent researchers + Memo synthesizer) and `citation_check.py` callback.
- [x] Build `drafting_agent` with deterministic `render_template` and HITL-gated export.

### Phase 3 — Due Diligence + Compliance + Bilingual Eval Suite *(Core Completed)*
- [x] Build `due_diligence_pipeline` for batch folder review and matrix export.
- [x] Build `compliance_agent` with GDPR, EU AI Act, and Romanian Labor Code checklists.
- [x] Author starter RO & EN ADK evaluation dataset (`tests/evals/ro_en_intake_and_contract.evalset.json`).
- [ ] Run live `adk eval` benchmark runs against Gemini API and expand golden eval cases.

### Production Audit Hardening (R1–R4) *(Completed)*
- [x] **R1 (Config & Data Audit):** Resolved sample CUI Mod-11 checksums, `GDPR-07` Legea nr. 190/2018 citation, and template placeholder consistency; added `validate_all_configs_and_data()`, `LegalLookupSettings`, `JudgeSettings`, and 15 `statute_id`-keyed instruments in `config/jurisdictions/ro_eu.yaml`.
- [x] **R2 (Live External Legal Lookup):** Implemented SSRF-safe `lookup_current_law` / `fetch_official_legal_source` and `GoogleSearchAgentTool` grounding across all legal-answering agents and workflows, with graceful offline `UNVERIFIED` degradation.
- [x] **R3 (3-Iteration LLM-as-a-Judge Gate):** Implemented `JudgeVerificationGate` (`max_iterations = 3`), `after_model_coordinator_judge_gate`, and `after_model_worker_resume_judge_gate` across all specialists and pipelines, with revision feedback loops and explicit unresolved handoff banners after iteration 3.
- [x] **R4 (Explicit Citations & Latest Modification Dates):** Enforced `verified_law_registry`-backed modification-date verification (`YYYY-MM-DD` or `[MODIFICATION DATE: UNVERIFIED — <reason>]`) in `validators.py`, `citation_check.py`, `audit_log.py`, and judge safety overrides.
- [x] **Verification:** `pytest` (`52 passed, 1 skipped` optional live endpoint test) and `ruff check src tests` passing cleanly.

### Phase 4 — Cloud Readiness & Integrations
- Add Vertex AI RAG Engine / GCS / BigQuery adapters behind `storage/base.py`.
- Add Cloud Run / Vertex AI Agent Engine deployment configs.
- Optional front-door connectors (Slack / Teams / email intake webhooks).
