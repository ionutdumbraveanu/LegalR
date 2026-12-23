# LegalR — Multi-Agent Legal Aid Platform (EU & Romania)

**LegalR** is a modular multi-agent legal aid platform built on the **Google Agent Development Kit (ADK)** in Python. Designed for in-house legal teams, law firms, and solo practitioners operating in the **European Union and Romania**, LegalR supports bilingual **Romanian (`ro`)** and **English (`en`)** workflows grounded in civil-law terminology, deterministic Python tooling, live official-portal verification, and a mandatory 3-iteration LLM-as-a-Judge quality gate.

> **Lawyer Supervision Notice:** LegalR produces AI-assisted legal drafts, analyses, and triage briefs for qualified lawyer review. It does not provide autonomous legal advice, and every mutating or export action requires explicit Human-in-the-Loop (HITL) approval.

---

## Core Capabilities

LegalR's root agent (`legal_coordinator`) routes requests across **six specialized capabilities**:

| Capability | Agent / Pipeline | What It Does |
| :--- | :--- | :--- |
| **Intake & Triage** | `intake_triage_agent` | Classifies matters, detects language/persona, parses files, validates RO CUI/CNP/IBAN, screens conflicts, calculates urgent deadlines, and registers matters (HITL-gated). |
| **Contract Review & Redlining** | `contract_review_pipeline` | Parses PDF/DOCX/TXT/MD contracts, scores clauses (RED/AMBER/GREEN) against EU/RO playbooks (`NDA`, `MSA`, `DPA`), generates deterministic unified diffs, and refines redlines in a maker-checker loop. |
| **Legal Research & Memos** | `legal_research_pipeline` | Fans out parallel EU law (`EUR-Lex`, `CURIA`, `EDPB`), Romanian law (`legislatie.just.ro`, `dataprotection.ro`, `scj.ro`, `ccr.ro`), and internal precedent searches, then synthesizes a grounded bilingual memorandum. |
| **Batch Due Diligence** | `due_diligence_pipeline` | Ingests matter folders, runs parallel red-flag spotting, obligation/date extraction, and risk classification, and compiles a consolidated Due Diligence Risk Matrix & Key-Dates Calendar. |
| **Regulatory Compliance** | `compliance_agent` | Performs structured gap analyses against **GDPR + Legea 190/2018**, the **EU AI Act (Reg. 2024/1689)**, and the **Romanian Labor Code (*Codul Muncii*)**. |
| **Bilingual Legal Drafting** | `drafting_agent` | Renders approved RO/EN templates (NDAs, engagement letters, *Hotărâri AGA*) deterministically, validates party IDs, drafts playbook-aligned fallback clauses, and flags unfilled placeholders. |

---

## Architecture Overview

```mermaid
flowchart TD
    User["User (RO / EN)"] --> Coord["legal_coordinator (root_agent)"]

    Coord -->|Direct utility tools| Util["Deterministic Tools\n(Deadlines, CUI/CNP/IBAN, Live Lookup)"]
    Coord -->|Direct legal answers| CoordJudge["after_model_coordinator_judge_gate"]

    Coord --> Intake["intake_triage_agent\n(Worker + 3-Iter Judge Gate)"]
    Coord --> Contract["contract_review_pipeline\n(Extract -> Playbook -> Loop -> Judge Gate)"]
    Coord --> Research["legal_research_pipeline\n(Parallel EU/RO/Internal -> Memo -> Judge Gate)"]
    Coord --> DD["due_diligence_pipeline\n(Batch Load -> Parallel Analysis -> Matrix -> Judge Gate)"]
    Coord --> Comp["compliance_agent\n(Worker + 3-Iter Judge Gate)"]
    Coord --> Draft["drafting_agent\n(Worker + 3-Iter Judge Gate)"]

    subgraph Guardrails ["Cross-Cutting ADK Guardrails"]
        direction LR
        PII["before_model_guard\n(PII Masking + Framing)"]
        HITL["before_tool_hitl_gate\n(Lawyer Approval)"]
        Audit["after_tool_audit_log &\nafter_model_token_usage_log"]
        Cite["after_agent_citation_check\n(R4 Citations & Mod Dates)"]
    end
```

### Key Safety & Reliability Guarantees
1. **Tool-First Execution:** Document parsing, clause splitting, Romanian holiday/procedural deadline math, CUI/CNP/IBAN checksum validation, redline diffs, template rendering, and citation auditing are executed deterministically in Python (`src/legalr/tools/`).
2. **Live Official-Portal Verification (R2):** Legal-answering agents verify current law via SSRF-safe official-portal fetching (`lookup_current_law`, `fetch_official_legal_source`) and Google Search grounding (`google_search_agent` / `google_search`).
3. **3-Iteration LLM-as-a-Judge Gate (R3):** Every specialist and pipeline ends in a `JudgeVerificationGate` (up to 3 revision loops) backed by deterministic citation and modification-date overrides. Unresolved issues after 3 iterations are handed off to the human lawyer with explicit findings.
4. **Anti-Hallucination Citations & Modification Dates (R4):** Every cited statute must be grounded in session tool/search outputs and state either a confirmed `YYYY-MM-DD` latest modification date or an explicit `[MODIFICATION DATE: UNVERIFIED — <reason>]` flag.
5. **PII Redaction & HITL Approval:** Raw Romanian CNPs and IBANs are masked before leaving for the LLM (`before_model_guard`), and sensitive actions (`save_draft_document`, `export_report`, `register_matter`) pause for explicit lawyer confirmation (`before_tool_hitl_gate`).

---

## Quick Start

### 1. Prerequisites
- Python **3.11+**
- [`uv`](https://docs.astral.sh/uv/) (recommended) or `python3 -m venv`
- Either a **Gemini Developer API key** (`GOOGLE_API_KEY`) or **Google Cloud Vertex AI** credentials (ADC)

### 2. Install Dependencies
```bash
# Recommended: using uv
uv sync

# Alternative: using standard venv
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
```

### 3. Configure Environment
Copy `.env.example` to `.env` and configure your credentials:
```bash
cp .env.example .env
```

For **Gemini Developer API**:
```dotenv
GOOGLE_GENAI_USE_VERTEXAI=FALSE
GOOGLE_API_KEY=your-gemini-api-key-here
```

For **Vertex AI**:
```dotenv
GOOGLE_GENAI_USE_VERTEXAI=TRUE
GOOGLE_CLOUD_PROJECT=your-gcp-project
GOOGLE_CLOUD_LOCATION=europe-west1
```

### 4. Run LegalR
```bash
# Interactive ADK Web UI (browser)
.venv/bin/adk web src

# Interactive CLI session
.venv/bin/adk run src/legalr
```

### 5. Run Tests & Linting
```bash
# Unit and integration tests (works offline without API keys)
.venv/bin/pytest -v

# Lint check
.venv/bin/ruff check src tests

# ADK evaluation suite (requires GOOGLE_API_KEY or Vertex AI auth)
.venv/bin/adk eval src/legalr tests/evals/
```

---

## Documentation Index

- **[Architecture & Agent Topology](docs/ARCHITECTURE.md)** — Detailed breakdown of `legal_coordinator`, all 6 specialists/pipelines, session state keys, the 3-iteration `JudgeVerificationGate`, and pluggable storage interfaces.
- **[Tools & Guardrails Reference](docs/TOOLS_AND_GUARDRAILS.md)** — Complete catalog of all 33 deterministic tools, live legal lookup mechanics, PII masking, HITL confirmation, R4 citation/modification-date checks, and JSONL audit/cost tracking.
- **[Configuration, Data & Operations](docs/CONFIGURATION_AND_OPERATIONS.md)** — Environment variables, `settings.yaml`, `ro_eu.yaml` jurisdiction profile, playbooks/checklists/templates, testing, offline degradation, and extension guides.
- **[Demo & Testing Prompts](docs/DEMO_PROMPTS.md)** — Ready-to-run bilingual (RO/EN) prompts for manually testing every agent, workflow, and guardrail.
- **[Repository Guide for AI Agents](AGENTS.md)** — Quick-reference operating manual and non-negotiable invariants for coding agents working in this repo.
- **[Architecture Plan & Roadmap](plan.md)** — Legal workflow research, design rationale, and phased roadmap (Phases 1–4).
