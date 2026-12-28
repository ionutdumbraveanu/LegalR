"""Configuration, audit schemas, and jurisdiction profile loaders for LegalR."""

from __future__ import annotations

import os
import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlparse

import yaml
from pydantic import BaseModel, Field, ValidationError

REPO_ROOT = Path(__file__).resolve().parents[2]
CONFIG_DIR = REPO_ROOT / "config"
DATA_DIR = REPO_ROOT / "data"

_MALFORMED_PLACEHOLDER_RE = re.compile(r"\[(?=[A-Z0-9_ /]*[ /])([A-Z0-9_ /]+)\]")
_VALID_PLACEHOLDER_RE = re.compile(r"\[([A-Z0-9_]+)\]")
_RO_CUI_RE = re.compile(r"\bRO\s*\d{2,10}\b", re.IGNORECASE)
_CNP_CANDIDATE_RE = re.compile(r"\b[1-8]\d{12}\b")
_RO_IBAN_RE = re.compile(r"\bRO\d{2}[A-Z0-9]{11,30}\b")
_STATUTE_CITATION_RE = re.compile(
    r"(?:"
    r"Leg(?:ea|ii)(?:\s+societăților)?\s+(?:nr\.?\s*)?\d+/\d{4}"
    r"|(?:O\.?U\.?G\.?|H\.?G\.?)\s+(?:nr\.?\s*)?\d+/\d{4}"
    r"|(?:Regulation|Regulament(?:ul|ului)?|Directivei?|Directiva|EU\s+Directive|"
    r"Commission\s+Implementing\s+Decision|Decision|Decizi(?:a|ei))\s*"
    r"(?:\((?:EU|UE)\)\s*)?\d{4}/\d+"
    r"|EU\s+SCCs\s+\d{4}/\d+"
    r"|Copyright\s+Law\s+\d+/\d{4}"
    r"|Cod(?:ul|ului)?\s+(?:Civil|Muncii|de\s+Procedură\s+Civilă)"
    r"|\b(?:GDPR|EU\s+AI\s+Act|NIS2|DORA)\b"
    r")",
    re.IGNORECASE,
)


def _parse_bool_env(value: str) -> bool:
    return value.strip().lower() in {"1", "true", "yes", "on"}


class ModelSettings(BaseModel):
    default: str = "gemini-3.5-flash-lite"
    research: str = "gemini-3.5-flash-lite"
    complex_drafting: str = "gemini-3.5-flash-lite"


class JurisdictionSettings(BaseModel):
    default_profile: str = "ro_eu"


class GuardrailSettings(BaseModel):
    hitl_mode: Literal["interactive", "auto_approve_local"] = "interactive"
    pii_masking_enabled: bool = True
    citation_verification_enabled: bool = True
    require_modification_dates: bool = True
    unverified_date_label: str = "UNVERIFIED"


class LegalLookupSettings(BaseModel):
    enabled: bool = True
    allow_live_fetch: bool = True
    google_search_enabled: bool = True
    timeout_seconds: float = Field(default=10.0, gt=0.0, le=60.0)
    max_results_per_source: int = Field(default=5, ge=1, le=20)
    prefer_official_portals: bool = True


class JudgeSettings(BaseModel):
    enabled: bool = True
    max_iterations: int = Field(default=3, ge=1, le=5)
    model: str = "gemini-3.5-flash-lite"
    flag_unresolved_after_max: bool = True


class StorageSettings(BaseModel):
    backend: str = "local"
    registry_db_path: str = "data/registry/matters.db"
    sessions_db_path: str = "data/sessions/web_sessions.db"
    exports_dir: str = "data/exports"
    audit_log_path: str = "logs/audit.jsonl"


class AppSettings(BaseModel):
    model: ModelSettings = Field(default_factory=ModelSettings)
    jurisdiction: JurisdictionSettings = Field(default_factory=JurisdictionSettings)
    guardrails: GuardrailSettings = Field(default_factory=GuardrailSettings)
    legal_lookup: LegalLookupSettings = Field(default_factory=LegalLookupSettings)
    judge: JudgeSettings = Field(default_factory=JudgeSettings)
    storage: StorageSettings = Field(default_factory=StorageSettings)


class StatuteRef(BaseModel):
    statute_id: str = ""
    name: str
    scope: str
    url: str
    latest_modification_date: str | None = None
    modification_date_status: Literal["verified", "unverified"] = "unverified"


class TerminologyNote(BaseModel):
    term_ro: str
    term_en: str
    note: str


class JurisdictionProfile(BaseModel):
    jurisdiction_id: str
    name: str
    legal_tradition: str
    supported_languages: list[str]
    core_statutes: dict[str, list[StatuteRef]]
    authoritative_domains: dict[str, list[str]]
    terminology_notes: list[TerminologyNote] = Field(default_factory=list)
    disclaimers: dict[str, str] = Field(default_factory=dict)

    def all_domains(self) -> list[str]:
        """Return flattened list of authoritative legal domains."""
        domains: list[str] = []
        for group in self.authoritative_domains.values():
            domains.extend(group)
        return domains


class GoverningLawPreference(BaseModel):
    preferred: str
    acceptable_fallback: str = ""
    red_flag: str = ""


class PlaybookClause(BaseModel):
    topic: str
    preferred_position: str
    fallback_position: str | None = None
    red_flags: list[str] = Field(default_factory=list)
    risk_if_missing: Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"] = "MEDIUM"


class PlaybookSpec(BaseModel):
    playbook_id: str
    title: str
    applies_to: list[str] = Field(min_length=1)
    governing_law_preference: GoverningLawPreference | None = None
    clauses: list[PlaybookClause] = Field(min_length=1)


class ChecklistItem(BaseModel):
    id: str
    article: str
    requirement: str
    severity: Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"]


class ComplianceChecklistSpec(BaseModel):
    framework_id: str
    title: str
    statutes: list[str] = Field(min_length=1)
    checks: list[ChecklistItem] = Field(min_length=1)


def resolve_repo_path(relative_or_abs: str | Path) -> Path:
    """Resolve a path relative to the repository root unless already absolute."""
    path = Path(relative_or_abs)
    return path if path.is_absolute() else (REPO_ROOT / path)


@lru_cache(maxsize=1)
def get_settings() -> AppSettings:
    """Load global settings from config/settings.yaml with environment overrides."""
    settings_path = CONFIG_DIR / "settings.yaml"
    raw: dict[str, Any] = {}
    if settings_path.exists():
        raw = yaml.safe_load(settings_path.read_text(encoding="utf-8")) or {}
    settings = AppSettings.model_validate(raw)

    if env_model := os.getenv("LEGALR_MODEL"):
        settings.model.default = env_model
        settings.model.research = env_model
        settings.model.complex_drafting = env_model
        settings.judge.model = env_model
    if env_hitl := os.getenv("LEGALR_HITL_MODE"):
        settings.guardrails = GuardrailSettings.model_validate(
            {**settings.guardrails.model_dump(), "hitl_mode": env_hitl.strip()}
        )
    if env_pii := os.getenv("LEGALR_PII_MASKING"):
        settings.guardrails.pii_masking_enabled = _parse_bool_env(env_pii)
    if env_citation := os.getenv("LEGALR_CITATION_VERIFICATION"):
        settings.guardrails.citation_verification_enabled = _parse_bool_env(env_citation)
    if env_mod_dates := os.getenv("LEGALR_REQUIRE_MOD_DATES"):
        settings.guardrails.require_modification_dates = _parse_bool_env(env_mod_dates)
    if env_live := os.getenv("LEGALR_LIVE_LOOKUP"):
        settings.legal_lookup.allow_live_fetch = _parse_bool_env(env_live)
    if env_judge_iters := os.getenv("LEGALR_JUDGE_MAX_ITERATIONS"):
        settings.judge = JudgeSettings.model_validate(
            {**settings.judge.model_dump(), "max_iterations": int(env_judge_iters)}
        )
    if env_sessions_db := os.getenv("LEGALR_SESSIONS_DB_PATH"):
        settings.storage.sessions_db_path = env_sessions_db.strip()
    return settings


@lru_cache(maxsize=8)
def load_jurisdiction_profile(jurisdiction_id: str = "ro_eu") -> JurisdictionProfile:
    """Load a jurisdiction profile YAML from config/jurisdictions/."""
    profile_path = CONFIG_DIR / "jurisdictions" / f"{jurisdiction_id}.yaml"
    if not profile_path.exists():
        available = sorted(p.stem for p in (CONFIG_DIR / "jurisdictions").glob("*.yaml"))
        raise FileNotFoundError(
            f"Jurisdiction profile '{jurisdiction_id}' not found. Available: {available}"
        )
    raw = yaml.safe_load(profile_path.read_text(encoding="utf-8")) or {}
    return JurisdictionProfile.model_validate(raw)


def clear_settings_cache() -> None:
    """Clear cached settings and jurisdiction profiles."""
    get_settings.cache_clear()
    load_jurisdiction_profile.cache_clear()


def _domain_matches(hostname: str | None, allowed_domains: list[str]) -> bool:
    if not hostname:
        return False
    host = hostname.lower().rstrip(".")
    for allowed in allowed_domains:
        dom = allowed.lower().strip().rstrip(".")
        if host == dom or host.endswith(f".{dom}"):
            return True
    return False


def _extract_statute_citations(text: str) -> list[str]:
    raw_matches = [
        re.sub(r"\s+", " ", m.group(0)).strip()
        for m in _STATUTE_CITATION_RE.finditer(text)
    ]
    return list(dict.fromkeys(raw_matches))


def _citation_matches_profile(citation: str, profile: JurisdictionProfile) -> bool:
    cit_low = citation.lower()
    statute_names = [
        statute.name.lower()
        for group in profile.core_statutes.values()
        for statute in group
    ]

    num_match = re.search(r"\b(?:\d{4}/\d+|\d+/\d{4})\b", cit_low)
    if num_match:
        num_token = num_match.group(0)
        num_re = re.compile(rf"(?<!\d){re.escape(num_token)}(?!\d)")
        return any(num_re.search(name) for name in statute_names)

    alias = cit_low
    alias = re.sub(r"\bcod(?:ul|ului)?\s+civil\b", "codul civil", alias)
    alias = re.sub(r"\bcod(?:ul|ului)?\s+muncii\b", "codul muncii", alias)
    alias = re.sub(
        r"\bcod(?:ul|ului)?\s+de\s+procedură\s+civilă\b",
        "codul de procedură civilă",
        alias,
    )
    return any(alias in name for name in statute_names)


def validate_all_configs_and_data(
    config_dir: Path | None = None,
    data_dir: Path | None = None,
) -> dict[str, Any]:
    """Deterministically validate all YAML configs, playbooks, checklists, templates, and samples."""
    from legalr.tools.documents import parse_document
    from legalr.tools.validators import validate_cnp, validate_cui, validate_iban

    cfg_root = config_dir or CONFIG_DIR
    dat_root = data_dir or DATA_DIR
    errors: list[str] = []
    checked: dict[str, Any] = {
        "settings": None,
        "jurisdictions": [],
        "playbooks": [],
        "compliance_checklists": [],
        "templates": [],
        "samples": [],
    }

    # 1. Validate settings.yaml
    settings: AppSettings | None = None
    settings_path = cfg_root / "settings.yaml"
    if not settings_path.exists():
        errors.append(f"Missing settings file: {settings_path}")
    else:
        try:
            raw_settings = yaml.safe_load(settings_path.read_text(encoding="utf-8")) or {}
            settings = AppSettings.model_validate(raw_settings)
            checked["settings"] = str(settings_path)
        except (yaml.YAMLError, ValidationError) as exc:
            errors.append(f"Invalid settings.yaml ({settings_path}): {exc}")

    # 2. Validate jurisdiction profiles & authoritative URL domains
    jurisdictions_dir = cfg_root / "jurisdictions"
    profiles: dict[str, JurisdictionProfile] = {}
    jurisdiction_files = sorted(jurisdictions_dir.glob("*.yaml")) if jurisdictions_dir.exists() else []
    if not jurisdiction_files:
        errors.append(f"No jurisdiction profiles found in {jurisdictions_dir}")
    for j_path in jurisdiction_files:
        try:
            raw_j = yaml.safe_load(j_path.read_text(encoding="utf-8")) or {}
            profile = JurisdictionProfile.model_validate(raw_j)
            profiles[profile.jurisdiction_id] = profile
            checked["jurisdictions"].append(profile.jurisdiction_id)

            allowed_domains = profile.all_domains()
            seen_ids: set[str] = set()
            for group_name, statutes in profile.core_statutes.items():
                for statute in statutes:
                    if not statute.statute_id.strip():
                        errors.append(
                            f"Jurisdiction '{profile.jurisdiction_id}' ({group_name}): "
                            f"statute '{statute.name}' is missing statute_id"
                        )
                    elif statute.statute_id in seen_ids:
                        errors.append(
                            f"Jurisdiction '{profile.jurisdiction_id}': duplicate statute_id '{statute.statute_id}'"
                        )
                    else:
                        seen_ids.add(statute.statute_id)

                    parsed_url = urlparse(statute.url)
                    if parsed_url.scheme not in {"http", "https"} or not _domain_matches(
                        parsed_url.hostname, allowed_domains
                    ):
                        errors.append(
                            f"Jurisdiction '{profile.jurisdiction_id}': statute '{statute.name}' "
                            f"URL '{statute.url}' is not in authoritative_domains {allowed_domains}"
                        )
        except (yaml.YAMLError, ValidationError) as exc:
            errors.append(f"Invalid jurisdiction profile ({j_path.name}): {exc}")

    default_profile: JurisdictionProfile | None = None
    if settings is not None:
        default_id = settings.jurisdiction.default_profile
        default_profile = profiles.get(default_id)
        if default_profile is None:
            errors.append(
                f"Default jurisdiction profile '{default_id}' in settings.yaml not found in {jurisdictions_dir}"
            )

    # 3. Validate playbooks
    playbooks_dir = dat_root / "playbooks"
    if not playbooks_dir.exists():
        errors.append(f"Missing playbooks directory: {playbooks_dir}")
    else:
        for pb_path in sorted(playbooks_dir.glob("*.yaml")):
            try:
                raw_pb = yaml.safe_load(pb_path.read_text(encoding="utf-8")) or {}
                pb = PlaybookSpec.model_validate(raw_pb)
                checked["playbooks"].append(pb.playbook_id)
                if default_profile is not None:
                    pb_text = pb_path.read_text(encoding="utf-8")
                    for cit in _extract_statute_citations(pb_text):
                        if not _citation_matches_profile(cit, default_profile):
                            errors.append(
                                f"Playbook '{pb_path.name}' cites unmapped statute '{cit}' "
                                f"(missing from {default_profile.jurisdiction_id}.yaml)"
                            )
            except (yaml.YAMLError, ValidationError) as exc:
                errors.append(f"Invalid playbook ({pb_path.name}): {exc}")

    # 4. Validate compliance checklists
    checklists_dir = dat_root / "compliance_checklists"
    if not checklists_dir.exists():
        errors.append(f"Missing compliance_checklists directory: {checklists_dir}")
    else:
        for cl_path in sorted(checklists_dir.glob("*.yaml")):
            try:
                raw_cl = yaml.safe_load(cl_path.read_text(encoding="utf-8")) or {}
                cl = ComplianceChecklistSpec.model_validate(raw_cl)
                checked["compliance_checklists"].append(cl.framework_id)
                item_ids = [c.id for c in cl.checks]
                if len(item_ids) != len(set(item_ids)):
                    errors.append(f"Checklist '{cl_path.name}' contains duplicate check IDs")
                if default_profile is not None:
                    cl_text = cl_path.read_text(encoding="utf-8")
                    for cit in _extract_statute_citations(cl_text):
                        if not _citation_matches_profile(cit, default_profile):
                            errors.append(
                                f"Checklist '{cl_path.name}' cites unmapped statute '{cit}' "
                                f"(missing from {default_profile.jurisdiction_id}.yaml)"
                            )
            except (yaml.YAMLError, ValidationError) as exc:
                errors.append(f"Invalid compliance checklist ({cl_path.name}): {exc}")

    # 5. Validate templates
    templates_dir = dat_root / "templates"
    if not templates_dir.exists():
        errors.append(f"Missing templates directory: {templates_dir}")
    else:
        for tpl_path in sorted(templates_dir.glob("*.md")):
            content = tpl_path.read_text(encoding="utf-8")
            if not content.strip():
                errors.append(f"Template '{tpl_path.name}' is empty")
                continue
            malformed = _MALFORMED_PLACEHOLDER_RE.findall(content)
            if malformed:
                errors.append(
                    f"Template '{tpl_path.name}' contains malformed placeholders: {malformed}"
                )
            if not _VALID_PLACEHOLDER_RE.search(content):
                errors.append(f"Template '{tpl_path.name}' has no valid [PLACEHOLDER] fields")
            if default_profile is not None:
                for cit in _extract_statute_citations(content):
                    if not _citation_matches_profile(cit, default_profile):
                        errors.append(
                            f"Template '{tpl_path.name}' cites unmapped statute '{cit}' "
                            f"(missing from {default_profile.jurisdiction_id}.yaml)"
                        )
            checked["templates"].append(tpl_path.name)

    # 6. Validate sample documents & embedded RO identifiers
    samples_dir = dat_root / "samples"
    if not samples_dir.exists():
        errors.append(f"Missing samples directory: {samples_dir}")
    else:
        for sample_path in sorted(samples_dir.iterdir()):
            if not sample_path.is_file() or sample_path.name.startswith("."):
                continue
            parsed = parse_document(str(sample_path))
            if parsed.get("status") != "ok":
                errors.append(
                    f"Sample '{sample_path.name}' failed parsing: {parsed.get('error', 'unknown error')}"
                )
                continue
            if parsed.get("clause_count", 0) <= 0:
                errors.append(f"Sample '{sample_path.name}' produced 0 clauses")

            text = parsed.get("full_text", "")
            for cui_match in _RO_CUI_RE.findall(text):
                res = validate_cui(cui_match)
                if not res["valid"]:
                    errors.append(
                        f"Sample '{sample_path.name}' contains invalid CUI '{cui_match}': {res['reason']}"
                    )
            for cnp_match in _CNP_CANDIDATE_RE.findall(text):
                res = validate_cnp(cnp_match)
                if not res["valid"]:
                    errors.append(
                        f"Sample '{sample_path.name}' contains invalid CNP '{cnp_match}': {res['reason']}"
                    )
            for iban_match in _RO_IBAN_RE.findall(text):
                res = validate_iban(iban_match)
                if not res["valid"]:
                    errors.append(
                        f"Sample '{sample_path.name}' contains invalid IBAN '{iban_match}': {res['reason']}"
                    )
            checked["samples"].append(sample_path.name)

    return {
        "valid": len(errors) == 0,
        "errors": errors,
        "checked": checked,
    }
