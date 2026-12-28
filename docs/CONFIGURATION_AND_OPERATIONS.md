# LegalR Configuration, Data Assets & Operations

This guide covers runtime configuration, jurisdiction profiles, local knowledge assets, validation, testing, and how to extend LegalR.

---

## 1. Runtime Configuration

Global defaults live in [config/settings.yaml](../config/settings.yaml) and are validated at startup by Pydantic models in [src/legalr/config.py](../src/legalr/config.py) (`AppSettings`).

### 1.1 `config/settings.yaml` Structure

| Section | Key | Default | Description |
| :--- | :--- | :--- | :--- |
| `model` | `default`, `research`, `complex_drafting` | `gemini-3.5-flash-lite` | Gemini model IDs for coordinator/specialists, research, and complex drafting. |
| `jurisdiction` | `default_profile` | `ro_eu` | Default YAML profile loaded from `config/jurisdictions/`. |
| `guardrails` | `hitl_mode` | `interactive` | `interactive` (ADK confirmation pause) or `auto_approve_local` (CI/local tests). |
| `guardrails` | `pii_masking_enabled` | `true` | Enables deterministic CNP/IBAN masking in `before_model_guard`. |
| `guardrails` | `citation_verification_enabled` | `true` | Enables deterministic citation checking in callbacks and judge gates. |
| `guardrails` | `require_modification_dates` | `true` | Enforces R4 latest modification dates (`YYYY-MM-DD` or explicit `UNVERIFIED` flag). |
| `guardrails` | `unverified_date_label` | `UNVERIFIED` | Label used when a statute's latest modification date cannot be confirmed. |
| `legal_lookup` | `enabled`, `allow_live_fetch`, `google_search_enabled` | `true` | Controls live official-portal fetching and `GoogleSearchAgentTool` attachment. |
| `legal_lookup` | `timeout_seconds`, `max_results_per_source`, `prefer_official_portals` | `10.0`, `5`, `true` | HTTP fetch timeout (`0 < t <= 60`), result cap, and portal preference. |
| `judge` | `enabled`, `max_iterations`, `model`, `flag_unresolved_after_max` | `true`, `3`, `gemini-3.5-flash-lite`, `true` | Controls the iterative `JudgeVerificationGate` (`1 <= max_iterations <= 5`). |
| `storage` | `backend`, `registry_db_path`, `sessions_db_path`, `exports_dir`, `audit_log_path` | `local`, `data/registry/matters.db`, `data/sessions/web_sessions.db`, `data/exports`, `logs/audit.jsonl` | Local storage paths (knowledge/registry abstracted behind `storage/base.py`; web chat sessions persisted in SQLite). |

### 1.2 Environment Variable Overrides (`.env`)

Environment variables override `config/settings.yaml` when loaded via `get_settings()`:

| Variable | Overrides | Example |
| :--- | :--- | :--- |
| `GOOGLE_GENAI_USE_VERTEXAI` | ADK backend mode (`FALSE` = Gemini API, `TRUE` = Vertex AI) | `FALSE` |
| `GOOGLE_API_KEY` | Gemini Developer API key | `your-gemini-api-key` |
| `GOOGLE_CLOUD_PROJECT` | GCP project ID (Vertex AI mode) | `my-gcp-project` |
| `GOOGLE_CLOUD_LOCATION` | GCP region (Vertex AI mode) | `europe-west1` |
| `LEGALR_MODEL` | Sets `model.default`, `model.research`, `model.complex_drafting`, and `judge.model` | `gemini-2.5-flash` |
| `LEGALR_HITL_MODE` | `guardrails.hitl_mode` (`interactive` \| `auto_approve_local`) | `interactive` |
| `LEGALR_PII_MASKING` | `guardrails.pii_masking_enabled` | `true` |
| `LEGALR_CITATION_VERIFICATION` | `guardrails.citation_verification_enabled` | `true` |
| `LEGALR_REQUIRE_MOD_DATES` | `guardrails.require_modification_dates` | `true` |
| `LEGALR_LIVE_LOOKUP` | `legal_lookup.allow_live_fetch` | `true` |
| `LEGALR_JUDGE_MAX_ITERATIONS` | `judge.max_iterations` (`1`–`5`) | `3` |
| `LEGALR_SESSIONS_DB_PATH` | `storage.sessions_db_path` (Web UI SQLite DB for ADK sessions & chat history) | `data/sessions/web_sessions.db` |

---

## 2. Jurisdiction Profiles & Knowledge Assets

### 2.1 Jurisdiction Profile (`config/jurisdictions/ro_eu.yaml`)
Defines the EU + Romania civil-law baseline:
- **15 `statute_id`-keyed core statutes** (9 Romanian: *Codul Civil*, *Codul de Procedură Civilă*, *Codul Muncii*, *Legea 31/1990*, *Legea 190/2018*, *Legea 8/1996*, *OUG 25/2019*, *Legea 81/2018*, *Legea 51/1995*; 6 EU: *GDPR*, *EU AI Act*, *NIS2*, *DORA*, *Trade Secrets Directive 2016/943*, *EU SCCs 2021/914*).
- **Allowlisted authoritative domains** used by `fetch_official_legal_source` (SSRF protection) and site-restricted search queries: `legislatie.just.ro`, `eur-lex.europa.eu`, `curia.europa.eu`, `dataprotection.ro`, `edpb.europa.eu`, `portal.just.ro`, `scj.ro`, `ccr.ro`.
- **Civil-law terminology notes** (*clauză penală*, *forță majoră*, *pact comisoriu*, *răspundere civilă*) and localized `ro`/`en` supervision disclaimers.

### 2.2 Local Knowledge Assets (`data/`)
| Directory | Contents |
| :--- | :--- |
| `data/playbooks/` | `nda_ro_eu.yaml`, `msa_ro_eu.yaml`, `dpa_gdpr.yaml` — clause-level preferred positions, fallbacks, and red flags. |
| `data/compliance_checklists/` | `gdpr_ro.yaml`, `eu_ai_act.yaml`, `ro_labor_code.yaml` — structured regulatory check items with severity and statutory references. |
| `data/templates/` | `nda_bilingual_ro_en.md`, `engagement_letter_en.md`, `hotarare_aga_ro.md` — approved templates with `[UPPER_SNAKE_CASE]` placeholders. |
| `data/samples/` | `sample_vendor_nda.txt`, `sample_saas_msa.md` — anonymized contracts with validated CUIs and intentional legal red flags for testing. |
| `data/registry/` | `matters.db` — local SQLite matter registry for conflict screening. |
| `data/sessions/` | `web_sessions.db` — local SQLite database persisting Web UI conversations, ADK session state/events, and pending HITL state across server restarts (gitignored). |
| `data/uploads/` | Per-session uploaded documents for the Web UI (cleaned up when a session is deleted; gitignored). |
| `data/exports/` | Destination for HITL-approved drafts and reports. |

### 2.3 Config & Data Integrity Audit
`legalr.config.validate_all_configs_and_data()` programmatically validates all settings, jurisdiction profiles, playbooks, compliance checklists, template placeholders, and sample documents (including checking that sample CUIs pass checksum validation and that all cited statutes map cleanly to `ro_eu.yaml`). It is exercised automatically in `tests/unit/test_config_and_data_audit.py`.

---

## 3. Testing, Evaluation & Code Quality

```bash
# Run all unit and integration tests (offline-safe; uses scripted BaseLlm fakes for integration)
.venv/bin/pytest -v

# Run config & data audit tests only
.venv/bin/pytest tests/unit/test_config_and_data_audit.py -v

# Run judge-gate & live-lookup integration tests
.venv/bin/pytest tests/integration/test_judge_gate_and_lookup.py -v

# Run ADK evaluation sets (requires GOOGLE_API_KEY or Vertex AI credentials)
.venv/bin/adk eval src/legalr tests/evals/

# Lint with Ruff
.venv/bin/ruff check src tests
```

- **Optional Live Smoke Test:** `test_live_gemini_and_official_portal_verification_optional` skips cleanly when credentials or outbound network access are absent.
- **Audit Logs:** Tool calls and per-call Gemini token usage/cost estimates are written to `logs/audit.jsonl`.

---

## 4. Extending LegalR

- **Add a Deterministic Tool:** Implement a typed, documented function in `src/legalr/tools/<module>.py`, export it in `src/legalr/tools/__init__.py`, add unit tests in `tests/unit/`, and register it on the relevant agent(s). If the tool writes files, mutates state externally, or registers matters, add its name to `SENSITIVE_TOOLS` in `src/legalr/callbacks/hitl_gate.py`.
- **Add a Specialist Agent:** Create a module in `src/legalr/agents/`, build the worker via `build_legal_llm_agent(..., after_model_callback=after_model_worker_resume_judge_gate, disallow_transfer_to_parent=True, disallow_transfer_to_peers=True)`, wrap it with a `JudgeVerificationGate`, and register the gate in `legal_coordinator.sub_agents`.
- **Add a Multi-Step Workflow:** Compose ADK `SequentialAgent`, `ParallelAgent`, and/or `LoopAgent` stages in `src/legalr/workflows/`, terminating in a `JudgeVerificationGate`, and register the pipeline in `legal_coordinator.sub_agents`.
- **Add a Jurisdiction:** Create `config/jurisdictions/<jurisdiction_id>.yaml` matching `JurisdictionProfile` in `src/legalr/config.py`, and run `validate_all_configs_and_data()` to verify schema compliance.
