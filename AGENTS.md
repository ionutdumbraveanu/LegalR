# AGENTS.md — LegalR Repository Guide

This file is the quick-reference map and operating manual for AI coding agents and developers working on **LegalR**, a modular multi-agent legal aid platform built on **Google Agent Development Kit (ADK)** in Python for **EU + Romania** (bilingual RO/EN).

Read [plan.md](./plan.md) for the full legal workflow research, architecture diagrams, and phased roadmap.

---

## 1. Current Repository Status
- **Phase:** Phases 1–3 Core Implemented + Production Audit Hardening Complete (R1 config/data audit, R2 live official-portal lookup + Google Search grounding across all legal agents/workflows, R3 max-3-iteration LLM-as-a-Judge verification gate prior to human handoff, R4 explicit citations with anti-hallucination latest law modification dates).
- **Existing layout:** `README.md`, `plan.md`, `AGENTS.md`, `pyproject.toml`, `.env.example`, `config/` (`settings.yaml` with `legal_lookup` and `judge` blocks; `jurisdictions/ro_eu.yaml` with 15 `statute_id`-keyed instruments and modification-date metadata), `data/` (playbooks, bilingual templates, compliance checklists, validated samples), `docs/` (architecture, tools/guardrails, configuration/operations, demo prompts), `src/legalr/` (coordinator, 3 judge-gated specialist agents, `judge.py` 3-iteration verification gate, 3 judge-gated multi-step ADK pipelines, deterministic tools including SSRF-safe live portal lookup, callbacks, local storage), and `tests/` (unit, integration, starter evalset).
- **Next milestone:** Run live `adk web src` / `adk eval` sessions with Gemini API or Vertex AI credentials, expand precedents in `data/precedents/`, and add Phase 4 GCP storage adapters (`VertexRAGStore`, BigQuery audit sink).

---

## 2. Repository Structure

```text
LegalR/
├── README.md                        # Project overview, quick start, and documentation index
├── AGENTS.md                        # This file — keep updated as the repo evolves
├── plan.md                          # Full architecture, legal research & phased roadmap
├── pyproject.toml                   # Python >=3.11 dependencies (managed with uv; includes httpx, lxml)
├── .env.example                     # API keys / Vertex AI / LEGALR_* guardrail environment variables
├── config/
│   ├── settings.yaml                # Model, guardrails (require_modification_dates), legal_lookup, judge (max_iterations=3), storage
│   └── jurisdictions/
│       └── ro_eu.yaml               # EU + Romania core_statutes (statute_id, modification_date_status), domains, RO/EN disclaimers
├── data/
│   ├── playbooks/                   # Contract playbooks (NDA, MSA, DPA)
│   ├── templates/                   # Bilingual RO/EN legal document templates
│   ├── compliance_checklists/       # GDPR, EU AI Act, RO Labor Code checklists
│   └── samples/                     # Anonymized sample documents for local testing (validated CUIs/clauses)
├── docs/
│   ├── ARCHITECTURE.md              # Multi-agent topology, ADK pipelines, 3-iteration judge gate & storage
│   ├── TOOLS_AND_GUARDRAILS.md      # 33 deterministic tools, live lookup, PII/HITL/citation/audit callbacks
│   ├── CONFIGURATION_AND_OPERATIONS.md # Settings, env vars, jurisdiction profile, testing & extension guide
│   └── DEMO_PROMPTS.md              # Copy-pasteable RO/EN test prompts for all agents, workflows & guardrails
├── src/legalr/
│   ├── agent.py                     # ADK entrypoint exporting `root_agent` (for `adk web`)
│   ├── config.py                    # Pydantic config, audit schemas, `validate_all_configs_and_data()`, jurisdiction loaders
│   ├── agents/                      # `shared.py`, `judge.py` (`JudgeVerificationGate`, `JudgeVerdict`, after_model gates),
│   │                                # `coordinator.py`, `intake.py`, `compliance.py`, `drafting.py`
│   ├── workflows/                   # Multi-step judge-gated ADK pipelines:
│   │                                # `contract_review.py` (with `redline_reviser` & `contract_judge_gate`),
│   │                                # `legal_research.py` (`research_judge_gate`), `due_diligence.py` (`dd_judge_gate`)
│   ├── tools/                       # Deterministic tools: `documents.py`, `dates.py`, `validators.py` (R4 citation & mod-date audit),
│   │                                # `knowledge.py`, `registry.py`, `search.py` (`lookup_current_law`, `fetch_official_legal_source`,
│   │                                # `create_live_legal_search_tool` via `GoogleSearchAgentTool`, `record_grounded_source`)
│   ├── callbacks/                   # ADK guardrails: `pii_guard.py`, `hitl_gate.py`,
│   │                                # `citation_check.py` (R4 citations + modification dates), `audit_log.py` (JSONL + search/lookup grounding)
│   └── storage/                     # Storage protocols (base.py) & adapters (local_store.py, future GCP)
├── tests/
│   ├── unit/                        # Config/data audit, legal lookup/dates, citations/mod-dates, dates, documents, registry/callbacks, validators
│   ├── integration/                 # Topology, live-lookup & judge-gate wiring, scripted BaseLlm 3-iteration & HITL integration tests
│   └── evals/                       # ADK evaluation sets (.evalset.json) for RO & EN
└── logs/                            # Local JSONL audit logs (gitignored)
```

---

## 3. Non-Negotiable Engineering & Legal Invariants

1. **Tool-First (Deterministic Scripts Over LLM) — CRITICAL**
   - Always prioritize tool use first. If a task can be performed deterministically by a script or Python library (document parsing, clause splitting, date/deadline math, conflict checks, CNP/CUI/IBAN validation, redline diffing, template variable rendering, official-portal HTTP fetching/metadata parsing, citation & modification-date extraction/verification), **create/use a dedicated ADK tool in `src/legalr/tools/`**.
   - Never rely on the LLM to approximate calculations, parse raw binary files, or guess statutory modification dates.
   - Reserve LLM reasoning for semantic interpretation, legal analysis, synthesis, and routing — grounded in tool outputs.

2. **External Current-Law Lookup & Zero Fabricated Citations / Dates (R2 & R4)**
   - All legal-answering agents and workflows must consult external/live legal sources (`lookup_current_law`, `fetch_official_legal_source`, `GoogleSearchAgentTool` / `google_search`) rather than relying solely on model training memory.
   - Every statutory article, EU regulation reference, or case citation must be grounded in retrieved tool/search outputs (`legislatie.just.ro`, `eur-lex.europa.eu`, `curia.europa.eu`, `dataprotection.ro`, `edpb.europa.eu`, `scj.ro`, `ccr.ro`, `portal.just.ro`) and include its **latest modification date (`YYYY-MM-DD`)** confirmed in `verified_law_registry` — or an explicit `[MODIFICATION DATE: UNVERIFIED — <reason>]` flag.
   - Unverified citations and unbacked modification dates are deterministically flagged by `extract_and_verify_citations`, `callbacks/citation_check.py`, and the judge gate's safety override.

3. **3-Iteration LLM-as-a-Judge Verification Before Human Handoff (R3)**
   - Every user-facing specialist (`intake_triage_agent`, `compliance_agent`, `drafting_agent`) and workflow (`contract_review_pipeline`, `legal_research_pipeline`, `due_diligence_pipeline`) terminates in a `JudgeVerificationGate` (`src/legalr/agents/judge.py`) configured with `max_iterations = 3` (`config/settings.yaml` -> `judge.max_iterations`).
   - Direct `legal_coordinator` replies route through `after_model_coordinator_judge_gate`, and HITL-resumed worker turns route through `after_model_worker_resume_judge_gate`.
   - Rejected outputs return concrete `JudgeIssue` feedback (`judge_feedback`) to the producer/reviser (`redline_reviser` for contract review) to fix via tools and re-submit; if issues persist after 3 iterations, the gate terminates and hands off to the human with `**[JUDGE VERIFICATION: UNRESOLVED AFTER 3 ITERATIONS — HANDED OFF FOR LAWYER REVIEW]**`, remaining findings, and unverified items clearly flagged.

4. **Human-in-the-Loop (HITL) for Sensitive Actions**
   - Any tool that writes final deliverables, registers/modifies matters, or communicates externally (`save_draft_document`, `export_report`, `register_matter`) must pass through `callbacks/hitl_gate.py` for explicit lawyer approval.
   - Outputs must always carry lawyer-supervision framing (never presented as autonomous legal advice).

5. **EU + Romania Civil-Law & Bilingual Fidelity**
   - Mirror the user's language (`ro` or `en`) unless asked to translate or produce bilingual output.
   - Preserve exact Romanian civil-law terminology (*clauză penală*, *forță majoră*, *pact comisoriu*, *răspundere civilă*) and avoid common-law false friends.
   - Keep jurisdiction-specific rules in `config/jurisdictions/*.yaml`, never hardcoded across agents.

6. **Pluggable Storage & Local-First Discipline**
   - All RAG, playbook, and matter-registry access must go through protocols in `src/legalr/storage/base.py` so local dev (`local_store.py`) and future GCP deployment (Vertex AI RAG / GCS / BigQuery) remain decoupled.

7. **Python Dependency Hygiene**
   - Use `uv` and `pyproject.toml` for all Python dependencies. Never run global `pip install`.

---

## 4. Live Lookup & Credential Prerequisites

- **Live `google_search` / `GoogleSearchAgentTool` Grounding:** Requires `GOOGLE_API_KEY` (Gemini Developer API) or Vertex AI credentials (`GOOGLE_GENAI_USE_VERTEXAI=TRUE`, `GOOGLE_CLOUD_PROJECT`, `GOOGLE_CLOUD_LOCATION`, and ADC).
- **Live Official-Portal Metadata Verification (`fetch_official_legal_source` / `lookup_current_law`):** Requires outbound HTTPS access to allowlisted official domains (`legislatie.just.ro`, `eur-lex.europa.eu`, `curia.europa.eu`, `dataprotection.ro`, `edpb.europa.eu`, `portal.just.ro`, `scj.ro`, `ccr.ro`).
- **Offline / Credential-Free Behavior:** When credentials or outbound network access are unavailable, `fetch_official_legal_source` and `lookup_current_law` degrade gracefully with `status="unavailable"` and `modification_date_status="UNVERIFIED"`, while `test_live_gemini_and_official_portal_verification_optional` skips cleanly.

---

## 5. Quick Shortcuts for Common Tasks

| When you need to... | Where to put it / What to do |
| :--- | :--- |
| Add a deterministic capability (parser, calculator, validator, exporter) | Create/update a tool function with clear type annotations & docstring in `src/legalr/tools/`, unit-test it in `tests/unit/`, and register it on the relevant agent(s). |
| Add a new single-step specialist agent | Add a module in `src/legalr/agents/`, wrap the worker in a `JudgeVerificationGate` with `after_model_worker_resume_judge_gate`, register it in `src/legalr/agents/coordinator.py` (`sub_agents`), and document its `output_key`. |
| Add a multi-step / parallel / maker-checker workflow | Add an ADK `SequentialAgent`, `ParallelAgent`, or `LoopAgent` pipeline in `src/legalr/workflows/` ending in a `JudgeVerificationGate`. |
| Add a safety check, PII filter, HITL gate, or audit hook | Implement an ADK callback (`before_model`, `after_model`, `before_tool`, `after_tool`, `after_agent`) in `src/legalr/callbacks/` or `src/legalr/agents/judge.py`. |
| Validate configs, playbooks, checklists, templates & samples | Run `legalr.config.validate_all_configs_and_data()`. |
| Support a new jurisdiction | Add a new profile YAML under `config/jurisdictions/` matching `ro_eu.yaml`. |

---

## 6. CLI Commands

> **Note:** Use `.venv/bin/...` locally (or `uv run ...` if `uv` is installed). Never install packages globally.

```bash
# Sync virtual environment & dependencies (with uv, or pip inside .venv)
uv sync
# or: python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"

# Launch interactive ADK Web UI (browser)
.venv/bin/adk web src

# Run interactive CLI session
.venv/bin/adk run src/legalr

# Run unit & integration tests
.venv/bin/pytest -v

# Run ADK legal evaluation suite (requires GOOGLE_API_KEY or Vertex AI auth)
.venv/bin/adk eval src/legalr tests/evals/

# Lint & format
.venv/bin/ruff check src tests
```

---

## 7. Maintenance Rule for Future Agents
Whenever you add or rename a directory, agent, workflow, tool, callback, or CLI command, **update this `AGENTS.md` in the same change** so the next agent starts with an accurate map of the repository.
