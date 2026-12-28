# Getting Started & Local Setup

This guide preserves the full local installation, configuration, CLI launch commands, testing workflow, and capability reference for **LegalR**.

For the high-level project showcase, UI screenshots, engineering highlights, and tech stack overview, see the root [README.md](../README.md).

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
# Gemini-style LegalR Chat UI (http://127.0.0.1:8080)
# Conversations & ADK session state persist in SQLite (data/sessions/web_sessions.db) across restarts
.venv/bin/python -m legalr.web

# ADK Developer Web UI (browser)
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

- **[Architecture & Agent Topology](ARCHITECTURE.md)** — Detailed breakdown of `legal_coordinator`, all 6 specialists/pipelines, session state keys, the 3-iteration `JudgeVerificationGate`, and pluggable storage interfaces.
- **[Tools & Guardrails Reference](TOOLS_AND_GUARDRAILS.md)** — Complete catalog of all 33 deterministic tools, live legal lookup mechanics, PII masking, HITL confirmation, R4 citation/modification-date checks, and JSONL audit/cost tracking.
- **[Configuration, Data & Operations](CONFIGURATION_AND_OPERATIONS.md)** — Environment variables, `settings.yaml`, `ro_eu.yaml` jurisdiction profile, playbooks/checklists/templates, testing, offline degradation, and extension guides.
- **[Demo & Testing Prompts](DEMO_PROMPTS.md)** — Ready-to-run bilingual (RO/EN) prompts for manually testing every agent, workflow, and guardrail.
- **[Architecture Plan & Roadmap](../plan.md)** — Legal workflow research, design rationale, and phased roadmap (Phases 1–4).
