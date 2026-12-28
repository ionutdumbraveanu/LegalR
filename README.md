# LegalR — Production-Grade Multi-Agent Legal AI Platform (EU & Romania)

![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)
![Google ADK](https://img.shields.io/badge/Framework-Google%20ADK-4285F4?logo=google&logoColor=white)
![FastAPI + SSE](https://img.shields.io/badge/Backend-FastAPI%20%2B%20SSE-009688?logo=fastapi&logoColor=white)
![Pydantic v2](https://img.shields.io/badge/Validation-Pydantic%20v2-E92063?logo=pydantic&logoColor=white)
![SQLite WAL](https://img.shields.io/badge/Persistence-SQLite%20WAL-003B57?logo=sqlite&logoColor=white)
![Tests](https://img.shields.io/badge/Tests-58%20Offline%20Unit%20%26%20Integration-2ea44f)

**LegalR** is an end-to-end, bilingual (**Romanian / English**) multi-agent legal workspace engineered on the **Google Agent Development Kit (ADK)**. Built for high-stakes **EU and Romanian civil-law** workflows—contract redlining, legal research, regulatory compliance (GDPR, EU AI Act, Labor Code), intake triage, drafting, and batch due diligence—it solves the hardest failure modes of enterprise AI: **hallucinated citations, stale statutes, non-deterministic math, PII leakage, and unsupervised mutations**.

<p align="center">
  <img src="docs/assets/ui-welcome.png" alt="LegalR Gemini-style Legal AI Workspace Welcome Screen" width="100%" />
</p>

> **Engineering Philosophy:** LLMs should reason and synthesize—never guess dates, approximate statutory checksums, parse raw binaries, or write final legal deliverables without deterministic verification and human counsel sign-off.

---

## Why This Project Matters (The Engineering Challenge)

Generic RAG chatbots break down immediately in regulated legal environments:
- **Hallucinated or outdated law:** Models routinely invent article numbers or cite repealed statutory text.
- **Unreliable calculations:** Procedural deadlines (*Art. 181 Codul de Procedură Civilă* free-day rules + Romanian public holidays) and GDPR 72-hour breach clocks cannot be left to LLM arithmetic.
- **Data privacy & liability:** Raw national IDs (Romanian CNP) and IBANs cannot be sent unmasked to external LLM APIs, and autonomous file exports or matter registrations require explicit lawyer approval.

**LegalR** addresses these constraints with a **tool-first multi-agent architecture**, **SSRF-safe live official-portal grounding**, a **3-iteration LLM-as-a-Judge verification gate**, and **cross-cutting ADK guardrail callbacks**, wrapped in a custom **FastAPI + SSE** real-time web application.

---

## Application Showcase

### 1. Multi-Agent Contract Review, Playbook Scoring & Unified Diff Redlines
Users upload contracts (`.pdf`, `.docx`, `.txt`, `.md`) or attach sample agreements. The `contract_review_pipeline` parses the document, splits clauses deterministically, scores every clause (`RED` / `AMBER` / `GREEN`) against YAML EU/RO playbooks, generates color-coded `unified diff` fallback redlines, verifies cited statutes against official portals, and exposes the full **agent & tool execution trace** alongside live **grounded-source and token-cost telemetry** in the sidebar.

<p align="center">
  <img src="docs/assets/ui-contract-review.png" alt="LegalR Contract Review Pipeline with Playbook Risk Matrix, Unified Diff Redlines, Tool Trace, and Session Telemetry" width="100%" />
</p>

### 2. Human-in-the-Loop (HITL) Lawyer Approval Gate
Every mutating or export tool (`export_report`, `save_draft_document`, `register_matter`) is intercepted by `before_tool_hitl_gate`. The ADK runner pauses mid-turn via `request_confirmation()`, persists the pending confirmation in SQLite, and presents a native HTML `<dialog>` approval modal displaying the exact tool name and JSON payload so counsel can inspect and **Approve & Execute** or **Decline** before any side effect occurs.

<p align="center">
  <img src="docs/assets/ui-hitl-gate.png" alt="LegalR Human-in-the-Loop Lawyer Approval Modal intercepting export_report" width="100%" />
</p>

---

## System Architecture

```mermaid
flowchart TD
    UI["Custom Web UI (Vanilla JS / CSS + SSE)\nor ADK Web / CLI"] --> API["FastAPI Server\n(SSE Streaming · Per-Session Locks · SQLite WAL)"]
    API --> Coord["legal_coordinator (root_agent)"]

    Coord -->|Direct utility calls| Util["33 Deterministic Python Tools\n(Parsing · Diffs · RO Deadlines · CUI/CNP/IBAN · Live Lookup)"]
    Coord -->|Direct legal answers| CoordJudge["after_model_coordinator_judge_gate"]

    Coord --> Intake["intake_triage_agent\n(Worker + 3-Iter Judge Gate)"]
    Coord --> Contract["contract_review_pipeline\n(Sequential -> Loop Maker-Checker -> Judge Gate)"]
    Coord --> Research["legal_research_pipeline\n(Parallel EU/RO/Internal Fan-Out -> Memo -> Judge Gate)"]
    Coord --> DD["due_diligence_pipeline\n(Batch Ingest -> Parallel Analysis -> Risk Matrix -> Judge Gate)"]
    Coord --> Comp["compliance_agent\n(GDPR · EU AI Act · RO Labor Code + Judge Gate)"]
    Coord --> Draft["drafting_agent\n(Template Render + Validation + Judge Gate)"]

    subgraph Guardrails ["Cross-Cutting ADK Guardrail Callbacks"]
        direction LR
        PII["before_model_guard\n(CNP/IBAN Redaction)"]
        HITL["before_tool_hitl_gate\n(Lawyer Approval Pause)"]
        Cite["after_agent_citation_check\n(Citations & Mod Dates)"]
        Audit["after_tool & after_model\n(JSONL Audit & Token Cost)"]
    end
```

---

## Key AI Engineering Techniques Implemented

| Technique | How It Is Built in LegalR | Why It Matters |
| :--- | :--- | :--- |
| **Tool-First Deterministic Execution** | **33 typed Python ADK tools** (`src/legalr/tools/`) handle PDF/DOCX extraction (`pypdf`, `python-docx`), clause segmentation, `difflib` redlining, Romanian holiday & Art. 181 CPC deadline math, GDPR 72h breach clocks, and CUI/CNP/IBAN checksum validation. | Eliminates arithmetic, parsing, and formatting hallucinations by delegating all deterministic work to testable Python code. |
| **Composite Multi-Agent Topologies** | Combines **Coordinator Routing** (`legal_coordinator`), **Parallel Fan-Out/Gather** (`ParallelAgent` querying EU law, Romanian law, and internal precedents simultaneously), **Sequential Pipelines** (`SequentialAgent`), and **Maker-Checker Loops** (`LoopAgent`). | Matches the orchestration primitive to the workflow—cutting latency on multi-source research while enforcing iterative refinement on contract redlines. |
| **3-Iteration LLM-as-a-Judge Gate** | `JudgeVerificationGate` (`src/legalr/agents/judge.py`) wraps every specialist and workflow in a structured `JudgeVerdict` loop (max 3 iterations) paired with deterministic safety overrides. | Catches unsupported claims, missing fallback clauses, or unverified citations automatically; hands off to human counsel with explicit findings if unresolved after 3 passes. |
| **SSRF-Safe Live Legal Grounding & Anti-Hallucination Citations** | `lookup_current_law` and `fetch_official_legal_source` use `httpx` + `lxml` restricted to an official domain allowlist (`legislatie.just.ro`, `eur-lex.europa.eu`, `curia.europa.eu`, `dataprotection.ro`, `edpb.europa.eu`, `scj.ro`, `ccr.ro`, `portal.just.ro`), complemented by `GoogleSearchAgentTool`. | Every statutory reference must be grounded in session tool/search outputs and include a verified `YYYY-MM-DD` latest modification date (or an explicit `[MODIFICATION DATE: UNVERIFIED]` flag). |
| **Defense-in-Depth Guardrail Callbacks** | ADK lifecycle hooks (`src/legalr/callbacks/`): `before_model_guard` masks raw CNPs/IBANs prior to LLM transmission; `before_tool_hitl_gate` pauses mutating tools; `after_agent_citation_check` audits citations; `after_tool`/`after_model` write structured JSONL audit & token-cost logs. | Enforces security, privacy, FinOps visibility, and legal accountability uniformly across every agent without duplicating prompt logic. |
| **Real-Time SSE Streaming & Crash-Resilient Sessions** | FastAPI streams live agent transitions, tool calls, HITL prompts, and markdown responses over SSE, backed by per-session `asyncio.Lock` guards and **SQLite WAL** (`SqliteSessionService` + `SQLiteWebSessionStore`). | Delivers responsive, ChatGPT/Gemini-class UX while preserving full conversation history, uploaded files, and pending HITL approvals across server restarts. |
| **Pluggable Storage & Offline-First Testing** | Protocol-based storage layer (`src/legalr/storage/base.py`) separates local SQLite/filesystem adapters from future GCP Vertex AI RAG / GCS / BigQuery backends. Verified by **58 offline unit & integration tests** (including scripted `BaseLlm` 3-iteration judge & HITL tests) and ADK `.evalset.json` suites. | Enables zero-cost CI testing without live API keys and clean cloud migration without touching agent or tool code. |

---

## Tech Stack

| Layer | Technologies |
| :--- | :--- |
| **Agent Orchestration** | Google Agent Development Kit (`google-adk`), `LlmAgent`, `SequentialAgent`, `ParallelAgent`, `LoopAgent`, custom `BaseAgent` (`JudgeVerificationGate`) |
| **Models & Grounding** | Gemini Developer API / Google Cloud Vertex AI, `GoogleSearchAgentTool`, structured Pydantic verdicts |
| **Backend & Streaming** | Python 3.11+, FastAPI, Uvicorn, Server-Sent Events (SSE), `asyncio` |
| **Frontend Workspace** | Zero-framework modern HTML5 / CSS3 / ES Modules — native `<dialog>` (`closedby`), Popover API, 3-state `color-scheme` theming, safe custom Markdown & unified-diff renderer |
| **Document & Web Tooling** | `httpx`, `lxml`, `pypdf`, `python-docx`, `difflib`, `PyYAML` |
| **Validation & Config** | Pydantic v2 schemas (`validate_all_configs_and_data()`), YAML jurisdiction profiles (`ro_eu.yaml`), playbooks, bilingual templates, compliance checklists |
| **Persistence & Observability** | SQLite (WAL mode) for ADK sessions, web metadata & matter registry; structured JSONL audit & token-cost logs |
| **Testing & Tooling** | `pytest`, `pytest-asyncio`, `ruff`, `uv`, ADK Eval (`adk eval`) |

---

## Try It Locally (3 Steps)

```bash
uv sync                                # 1. Install dependencies (Python 3.11+)
cp .env.example .env                   # 2. Add GOOGLE_API_KEY or Vertex AI credentials
.venv/bin/python -m legalr.web         # 3. Launch Web UI at http://127.0.0.1:8080
```

Run the offline unit & integration test suite (no API key required):
```bash
.venv/bin/pytest -v
```

---

## Deep-Dive Documentation

All operational setup instructions, capability matrices, architecture specs, and test prompts are organized in `docs/`:

- **[Getting Started & Local Setup](docs/GETTING_STARTED.md)** — Full installation, Vertex AI vs. Gemini API setup, CLI commands (`legalr.web`, `adk web`, `adk run`, `adk eval`), and the 6-capability reference table.
- **[Architecture & Agent Topology](docs/ARCHITECTURE.md)** — Detailed breakdown of `legal_coordinator`, all 6 specialists/pipelines, session state keys, `JudgeVerificationGate`, and pluggable storage protocols.
- **[Tools & Guardrails Reference](docs/TOOLS_AND_GUARDRAILS.md)** — Complete catalog of all 33 deterministic tools, live legal lookup mechanics, PII masking, HITL confirmation, citation checks, and JSONL audit logging.
- **[Configuration, Data & Operations](docs/CONFIGURATION_AND_OPERATIONS.md)** — Environment variables, `settings.yaml`, `ro_eu.yaml`, playbooks/checklists/templates, offline degradation, and extension guides.
- **[Demo & Testing Prompts](docs/DEMO_PROMPTS.md)** — Copy-pasteable bilingual (RO/EN) prompts for testing every agent, workflow, and guardrail.
- **[Architecture Plan & Roadmap](plan.md)** — Legal domain research, design rationale, and Phases 1–4 roadmap.
