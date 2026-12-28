# LegalR Architecture & Agent Topology

This document details the multi-agent architecture of **LegalR**, built on **Google Agent Development Kit (ADK)** (`google-adk`).

---

## 1. Entrypoint & Root Coordinator

The ADK entrypoint is [src/legalr/agent.py](../src/legalr/agent.py), which exports:

```python
root_agent = legal_coordinator
```

`legal_coordinator` ([src/legalr/agents/coordinator.py](../src/legalr/agents/coordinator.py)) is an `LlmAgent` built via `build_legal_llm_agent()`. It serves two roles:
1. **Direct Utility & Quick Legal Queries:** Handles deterministic utility calls directly (`set_matter_context`, `get_matter_summary`, `get_jurisdiction_profile`, `list_matter_documents`, `calculate_legal_deadline`, `calculate_gdpr_72h_deadline`, `validate_cnp`, `validate_cui`, `validate_iban`) and live legal lookups (`lookup_current_law`, `fetch_official_legal_source`, `record_grounded_source`, `google_search_agent`). Any direct substantive legal reply is audited by `after_model_coordinator_judge_gate`.
2. **Intent Classification & Routing:** Transfers substantive workflows to one of six registered `sub_agents`:
   - `intake_triage_agent`
   - `contract_review_pipeline`
   - `legal_research_pipeline`
   - `due_diligence_pipeline`
   - `compliance_agent`
   - `drafting_agent`

All `LlmAgent` instances are constructed by `build_legal_llm_agent()` in [src/legalr/agents/shared.py](../src/legalr/agents/shared.py), which uniformly wires:
- `before_model_callback = before_model_guard`
- `before_tool_callback = before_tool_hitl_gate`
- `after_tool_callback = after_tool_audit_log`
- `after_model_callback = after_model_token_usage_log` (plus optional judge-resume callbacks)
- `after_agent_callback = after_agent_citation_check` (when `verify_citations=True`)

---

## 2. Specialist Agents (Single-Worker + Judge Gate)

Each specialist is a `JudgeVerificationGate` wrapping a dedicated worker `LlmAgent` and a dedicated judge `LlmAgent`. Workers set `disallow_transfer_to_parent=True` and `disallow_transfer_to_peers=True` so control returns cleanly to the enclosing gate.

### 2.1 `intake_triage_agent`
- **Source:** [src/legalr/agents/intake.py](../src/legalr/agents/intake.py)
- **Structure:** `JudgeVerificationGate(producer="intake_triage_worker", judge="intake_judge_agent")`
- **Output State Key:** `intake_brief`
- **Workflow:** Sets matter context (`persona`, `language`, `jurisdiction_profile`), parses uploaded documents, validates CUI/CNP/IBAN, scans for PII, screens conflicts of interest (`check_conflicts`), calculates urgent procedural or GDPR 72h deadlines, grounds statutory references via live lookup, and offers HITL-gated `register_matter`.

### 2.2 `compliance_agent`
- **Source:** [src/legalr/agents/compliance.py](../src/legalr/agents/compliance.py)
- **Structure:** `JudgeVerificationGate(producer="compliance_worker", judge="compliance_judge_agent")`
- **Output State Key:** `compliance_report` (`verify_citations=True`)
- **Workflow:** Parses policies/DPAs/employment docs, loads checklists (`gdpr_ro`, `eu_ai_act`, `ro_labor_code`), queries internal knowledge and jurisdiction profile, verifies current statutes & latest modification dates via live lookup, scans PII / computes breach deadlines if relevant, and produces a gap table + prioritized remediation plan (Immediate / 30-day / 90-day) with optional HITL-gated `export_report`.

### 2.3 `drafting_agent`
- **Source:** [src/legalr/agents/drafting.py](../src/legalr/agents/drafting.py)
- **Structure:** `JudgeVerificationGate(producer="drafting_worker", judge="drafting_judge_agent")`
- **Output State Key:** `draft_output` (`verify_citations=True`)
- **Workflow:** Lists and loads approved bilingual templates (`list_templates`, `load_template`), renders placeholders deterministically (`render_template`), validates party CUI/IBAN, aligns fallback clauses with playbooks (`query_playbook`), verifies cited statutes and modification dates, lists any remaining `[UNFILLED_PLACEHOLDER]` tokens, and offers HITL-gated `save_draft_document`.

---

## 3. Multi-Step ADK Workflow Pipelines

### 3.1 `contract_review_pipeline`
- **Source:** [src/legalr/workflows/contract_review.py](../src/legalr/workflows/contract_review.py)
- **ADK Pattern:** `SequentialAgent` → `LoopAgent` (Maker-Checker) → `JudgeVerificationGate` (with dedicated reviser)

```mermaid
flowchart LR
    A["1. clause_extractor\n(output: extracted_clauses)"] --> B["2. playbook_reviewer\n(output: playbook_findings)"]
    B --> C

    subgraph C ["3. contract_judge_gate (max 3 iterations)"]
        direction TB
        Loop["redline_refinement_loop (LoopAgent, max 2)\nredline_drafter <-> redline_critic (exit_loop)"]
        Judge["contract_judge_agent\n(output: judge_verdict)"]
        Reviser["redline_reviser\n(fixes judge findings)"]
        Loop --> Judge
        Judge -->|Rejected & iter < 3| Reviser
        Reviser --> Judge
    end
```

- **State Keys:** `extracted_clauses` → `playbook_findings` → `contract_review` / `redline_critique` → verified `contract_review`.
- **Key Detail:** `contract_judge_gate` uses `producer_name="redline_refinement_loop"` for the initial pass and `reviser_name="redline_reviser"` for targeted judge-driven revisions so the inner maker-checker loop does not need to re-run from scratch.

### 3.2 `legal_research_pipeline`
- **Source:** [src/legalr/workflows/legal_research.py](../src/legalr/workflows/legal_research.py)
- **ADK Pattern:** `SequentialAgent` (`ParallelAgent` fan-out → `JudgeVerificationGate`)

```mermaid
flowchart LR
    subgraph Fanout ["1. legal_research_fanout (ParallelAgent)"]
        EU["eu_law_researcher\n(google_search -> eu_research_notes)"]
        RO["ro_law_researcher\n(google_search -> ro_research_notes)"]
        INT["precedent_researcher\n(KB + profile -> precedent_research_notes)"]
    end

    Fanout --> Gate

    subgraph Gate ["2. research_judge_gate (max 3 iterations)"]
        Synth["memo_synthesizer\n(live lookup + synthesis -> legal_memo)"]
        Judge["research_judge_agent\n(judge_verdict)"]
        Synth <--> Judge
    end
```

- **Cross-API Compatibility:** `google_search` is isolated on dedicated search sub-agents (`eu_law_researcher` and `ro_law_researcher`), while `memo_synthesizer` combines deterministic tools (`lookup_current_law`, `fetch_official_legal_source`, `record_grounded_source`, `calculate_legal_deadline`, `export_report`) with `GoogleSearchAgentTool` (`google_search_agent`).

### 3.3 `due_diligence_pipeline`
- **Source:** [src/legalr/workflows/due_diligence.py](../src/legalr/workflows/due_diligence.py)
- **ADK Pattern:** `SequentialAgent` (Batch Loader → `ParallelAgent` Analysis → `JudgeVerificationGate`)

```mermaid
flowchart LR
    Load["1. doc_batch_loader\n(output: dd_documents)"] --> Fanout

    subgraph Fanout ["2. dd_analysis_fanout (ParallelAgent)"]
        Spot["dd_issue_spotter\n(output: dd_issues)"]
        Obl["dd_obligation_extractor\n(output: dd_obligations)"]
        Risk["dd_risk_classifier\n(output: dd_risks)"]
    end

    Fanout --> Gate

    subgraph Gate ["3. dd_judge_gate (max 3 iterations)"]
        Comp["dd_matrix_compiler\n(output: dd_matrix)"]
        Judge["dd_judge_agent\n(judge_verdict)"]
        Comp <--> Judge
    end
```

---

## 4. The 3-Iteration LLM-as-a-Judge Gate (`JudgeVerificationGate`)

Implemented in [src/legalr/agents/judge.py](../src/legalr/agents/judge.py), `JudgeVerificationGate` is a custom ADK `BaseAgent` that guarantees no unverified legal draft is emitted to the user.

### Execution Lifecycle
1. **Producer Pass:** Streams `producer_agent` while suppressing raw intermediate draft text events (tool calls and HITL confirmation events still pass through). Captures the candidate output from `output_state_key`.
2. **HITL Pause Handling:** If a child agent triggers a HITL confirmation pause (`ctx.should_pause_invocation(ev)`), the gate yields the confirmation event and exits cleanly. When the user approves/declines and the worker resumes, `after_model_worker_resume_judge_gate` automatically runs the judge verification loop on the resumed turn.
3. **Verification Loop (Iterations `1..max_iterations`, default `3`):**
   - Runs deterministic `extract_and_verify_citations()` against `grounded_sources` and `verified_law_registry`, storing the result in `deterministic_citation_audit`.
   - Invokes `judge_agent` (configured with `response_mime_type="application/json"`) to produce a structured `JudgeVerdict`:
     - `passed: bool`
     - `summary: str`
     - `issues: list[JudgeIssue]` (categories: `factual_accuracy`, `legal_error`, `missing_citation`, `missing_modification_date`, `unverified_citation`, `jurisdiction_language`, `missing_disclaimer`, `pii_or_hitl`; severities: `CRITICAL`, `HIGH`, `MEDIUM`, `LOW`)
     - `verified_citations: list[str]`
     - `unverified_items: list[str]`
   - **Deterministic Safety Override:** Even if the LLM judge returns `passed=True`, `_apply_deterministic_safety_override()` forces `passed=False` if there are unflagged unverified citations or cited statutes lacking a registry-confirmed `YYYY-MM-DD` modification date (or explicit `UNVERIFIED` flag).
   - **Pass:** Appends lawyer-supervision framing (if absent) and `[JUDGE VERIFICATION: PASSED (Iteration X/3)]`, then emits the final response.
   - **Reject (`iteration < max_iterations`):** Formats concrete `judge_feedback` and invokes `reviser_agent` (or `producer_agent` if no dedicated reviser is configured) to fix the issues using tools and re-submit.
   - **Unresolved (`iteration == max_iterations`):** Terminates the loop and hands off to the human lawyer with:
     - Header: `**[JUDGE VERIFICATION: UNRESOLVED AFTER 3 ITERATIONS — HANDED OFF FOR LAWYER REVIEW]**`
     - **Remaining Judge Findings** (severity, category, description, fix instruction)
     - **Unverified Citations / Modification Dates**
     - The best available draft with citation/date warnings and supervision disclaimer.

### Direct Coordinator Replies
When `legal_coordinator` answers a substantive legal question directly (without delegating to a sub-agent), `after_model_coordinator_judge_gate` intercepts the response and runs the same 3-iteration judge + deterministic audit check before returning text to the user.

---

## 5. Session State Schema

Key session state keys shared across agents, tools, and callbacks:

| State Key | Written By | Purpose |
| :--- | :--- | :--- |
| `matter_id`, `persona`, `language`, `jurisdiction_profile` | `set_matter_context`, `register_matter` | Active matter and language/jurisdiction context. |
| `active_documents` | `parse_document`, `list_matter_documents` | Paths of documents ingested in the session. |
| `grounded_sources` | `after_tool_audit_log`, `record_grounded_source` | Grounded excerpts/URLs from search and official-portal fetches. |
| `verified_law_registry` | `lookup_current_law`, `fetch_official_legal_source`, `after_tool_audit_log` | Map of cited statutes to official URLs and confirmed/unverified `YYYY-MM-DD` modification dates. |
| `deterministic_citation_audit`, `last_citation_audit` | `JudgeVerificationGate`, `after_agent_citation_check` | Latest deterministic citation & modification-date audit report. |
| `judge_iteration`, `judge_max_iterations`, `judge_passed`, `judge_verdict`, `judge_history`, `judge_feedback`, `judge_remaining_findings`, `judge_unverified_items` | `JudgeVerificationGate` | Full audit trail of judge iterations and feedback. |
| `pii_redactions` | `before_model_guard` | Running counts of masked CNPs and IBANs. |
| `pending_approvals`, `approved_actions` | `before_tool_hitl_gate` | HITL confirmation tracking for sensitive tools. |
| `audit_events`, `token_usage_summary` | `after_tool_audit_log`, `after_model_token_usage_log` | Recent tool calls and per-session/per-agent token & USD cost totals. |

---

## 6. Pluggable Storage Layer

All knowledge retrieval and matter persistence go through Python `Protocol` interfaces in [src/legalr/storage/base.py](../src/legalr/storage/base.py):

- **`KnowledgeStore`:** `search(query, category=None, top_k=5) -> list[KnowledgeDocument]` and `get_by_id(doc_id) -> KnowledgeDocument | None`.
- **`RegistryStore`:** `register_matter(record)`, `list_matters()`, `get_matter(matter_id)`.

The default local implementation in [src/legalr/storage/local_store.py](../src/legalr/storage/local_store.py) uses:
- **`LocalKnowledgeStore`:** Indexes `data/playbooks/`, `data/compliance_checklists/`, `data/templates/`, and `data/precedents/` locally.
- **`SQLiteRegistryStore`:** Persists matters in `data/registry/matters.db` for local conflict screening and matter tracking.

### Web UI Session Persistence
The FastAPI web interface ([src/legalr/web/app.py](../src/legalr/web/app.py)) persists conversations across server restarts in a single local SQLite database (`storage.sessions_db_path`, defaulting to `data/sessions/web_sessions.db`):
- **ADK Session State & Events:** Stored via ADK's `SqliteSessionService` so multi-turn memory, grounded sources, verified law registries, and matter context survive restarts.
- **UI Conversation Metadata:** Stored via `SQLiteWebSessionStore` ([src/legalr/web/session_store.py](../src/legalr/web/session_store.py)) in the `web_sessions_meta` table (titles, timestamps, rendered message history, tool traces, and pending HITL confirmations).

Future Phase 4 GCP adapters (Vertex AI RAG, GCS, Cloud SQL/Firestore, BigQuery audit sink) can swap in behind these protocols without modifying any agent or tool code.
