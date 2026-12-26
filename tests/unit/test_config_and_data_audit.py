"""Unit tests for config schemas, environment overrides, and data/eval audit checks."""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from legalr.config import (
    CONFIG_DIR,
    DATA_DIR,
    REPO_ROOT,
    JudgeSettings,
    LegalLookupSettings,
    _citation_matches_profile,
    _extract_statute_citations,
    clear_settings_cache,
    get_settings,
    load_jurisdiction_profile,
    validate_all_configs_and_data,
)
from legalr.tools.knowledge import load_compliance_checklist, load_template, render_template
from legalr.tools.validators import validate_cui

_RO_CUI_RE = re.compile(r"\bRO\s*\d{2,10}\b", re.IGNORECASE)
_MALFORMED_PLACEHOLDER_RE = re.compile(r"\[(?=[A-Z0-9_ /]*[ /])([A-Z0-9_ /]+)\]")


def test_validate_all_configs_and_data_passes_on_repo() -> None:
    res = validate_all_configs_and_data()
    assert res["valid"] is True, f"Audit errors: {res['errors']}"
    assert res["errors"] == []
    assert "ro_eu" in res["checked"]["jurisdictions"]
    assert set(res["checked"]["playbooks"]) >= {"dpa_gdpr", "msa_ro_eu", "nda_ro_eu"}
    assert set(res["checked"]["compliance_checklists"]) >= {
        "eu_ai_act",
        "gdpr_ro",
        "ro_labor_code",
    }
    assert len(res["checked"]["templates"]) >= 3
    assert set(res["checked"]["samples"]) >= {"sample_saas_msa.md", "sample_vendor_nda.txt"}


def test_all_cuis_in_samples_and_evals_are_valid() -> None:
    targets = list((DATA_DIR / "samples").glob("*")) + list((REPO_ROOT / "tests" / "evals").glob("*.json"))
    found_cuis: list[str] = []
    for path in targets:
        if not path.is_file() or path.name.startswith("."):
            continue
        text = path.read_text(encoding="utf-8")
        for cui in _RO_CUI_RE.findall(text):
            found_cuis.append(cui)
            res = validate_cui(cui)
            assert res["valid"] is True, f"Invalid CUI '{cui}' in {path}: {res}"

    assert len(found_cuis) >= 4
    assert "RO39485718" in found_cuis
    assert "RO40112232" in found_cuis
    assert "RO12345674" in found_cuis


def test_nda_template_signing_date_and_no_malformed_placeholders() -> None:
    loaded = load_template("nda_bilingual_ro_en")
    assert loaded["status"] == "ok"
    assert "SIGNING_DATE" in loaded["placeholders"]

    rendered = render_template(
        "nda_bilingual_ro_en",
        json.dumps({"SIGNING_DATE": "2026-05-01"}),
    )
    assert rendered["status"] == "ok"
    assert "2026-05-01" in rendered["rendered_text"]
    assert "SIGNING_DATE" not in rendered["unfilled_placeholders"]

    for tpl in (DATA_DIR / "templates").glob("*.md"):
        content = tpl.read_text(encoding="utf-8")
        assert _MALFORMED_PLACEHOLDER_RE.findall(content) == [], (
            f"Malformed placeholder in {tpl.name}"
        )


def test_gdpr_07_cites_art_4_and_art_5() -> None:
    gdpr = load_compliance_checklist("gdpr_ro")
    assert gdpr["status"] == "ok"
    gdpr_07 = next(c for c in gdpr["checks"] if c["id"] == "GDPR-07")
    assert gdpr_07["article"] == "Art. 4 & Art. 5 Legea nr. 190/2018"


def test_ro_eu_profile_has_all_required_statutes_and_unverified_dates() -> None:
    clear_settings_cache()
    profile = load_jurisdiction_profile("ro_eu")
    all_statutes = [s for group in profile.core_statutes.values() for s in group]
    names = " | ".join(s.name for s in all_statutes)

    for expected in (
        "8/1996",
        "25/2019",
        "2016/943",
        "81/2018",
        "51/1995",
        "2021/914",
    ):
        assert expected in names, f"Missing expected statute {expected} in ro_eu.yaml"

    for s in all_statutes:
        assert s.statute_id
        assert s.modification_date_status == "unverified"
        assert s.latest_modification_date is None


def test_legal_lookup_and_judge_settings_and_env_overrides(monkeypatch) -> None:
    lookup = LegalLookupSettings()
    assert lookup.enabled is True
    assert lookup.prefer_official_portals is True

    judge = JudgeSettings()
    assert judge.enabled is True
    assert judge.max_iterations == 3
    assert judge.flag_unresolved_after_max is True

    with pytest.raises(ValidationError):
        JudgeSettings(max_iterations=0)
    with pytest.raises(ValidationError):
        JudgeSettings(max_iterations=6)

    clear_settings_cache()
    try:
        monkeypatch.setenv("LEGALR_JUDGE_MAX_ITERATIONS", "4")
        monkeypatch.setenv("LEGALR_LIVE_LOOKUP", "false")
        monkeypatch.setenv("LEGALR_REQUIRE_MOD_DATES", "false")
        monkeypatch.setenv("LEGALR_CITATION_VERIFICATION", "false")
        monkeypatch.setenv("LEGALR_HITL_MODE", "auto_approve_local")
        monkeypatch.setenv("LEGALR_MODEL", "gemini-2.5-pro")

        settings = get_settings()
        assert settings.judge.max_iterations == 4
        assert settings.judge.model == "gemini-2.5-pro"
        assert settings.model.default == "gemini-2.5-pro"
        assert settings.legal_lookup.allow_live_fetch is False
        assert settings.guardrails.require_modification_dates is False
        assert settings.guardrails.citation_verification_enabled is False
        assert settings.guardrails.hitl_mode == "auto_approve_local"
    finally:
        clear_settings_cache()


def test_validate_all_configs_and_data_detects_synthetic_failures(tmp_path: Path) -> None:
    cfg_dir = tmp_path / "config"
    dat_dir = tmp_path / "data"
    shutil.copytree(CONFIG_DIR, cfg_dir)
    shutil.copytree(DATA_DIR, dat_dir)

    # 1. Invalid CUI in sample
    bad_sample = dat_dir / "samples" / "sample_vendor_nda.txt"
    bad_sample.write_text(
        bad_sample.read_text(encoding="utf-8").replace("RO12345674", "RO12345678"),
        encoding="utf-8",
    )

    # 2. Malformed placeholder in template
    bad_tpl = dat_dir / "templates" / "nda_bilingual_ro_en.md"
    bad_tpl.write_text(
        bad_tpl.read_text(encoding="utf-8").replace("[SIGNING_DATE]", "[DATA_SEMNARII / SIGNING_DATE]"),
        encoding="utf-8",
    )

    # 3. Unmapped statute in checklist
    bad_cl = dat_dir / "compliance_checklists" / "gdpr_ro.yaml"
    cl_raw = yaml.safe_load(bad_cl.read_text(encoding="utf-8"))
    cl_raw["statutes"].append("Legea nr. 999/2099")
    bad_cl.write_text(yaml.safe_dump(cl_raw, allow_unicode=True), encoding="utf-8")

    # 4. Non-authoritative URL in jurisdiction YAML
    bad_jur = cfg_dir / "jurisdictions" / "ro_eu.yaml"
    jur_raw = yaml.safe_load(bad_jur.read_text(encoding="utf-8"))
    jur_raw["core_statutes"]["eu"][0]["url"] = "https://untrusted.example.com/gdpr"
    bad_jur.write_text(yaml.safe_dump(jur_raw, allow_unicode=True), encoding="utf-8")

    res = validate_all_configs_and_data(config_dir=cfg_dir, data_dir=dat_dir)
    assert res["valid"] is False
    joined = "\n".join(res["errors"])
    assert "RO12345678" in joined
    assert "DATA_SEMNARII / SIGNING_DATE" in joined
    assert "999/2099" in joined
    assert "untrusted.example.com" in joined


def test_dotted_romanian_statute_abbreviations_and_genitives() -> None:
    profile = load_jurisdiction_profile("ro_eu")
    sample_text = (
        "Conform O.U.G. nr. 25/2019, H.G. nr. 999/2099, "
        "Directivei (UE) 2016/943 și Regulamentului (UE) 2016/679."
    )
    extracted = _extract_statute_citations(sample_text)
    assert "O.U.G. nr. 25/2019" in extracted
    assert "H.G. nr. 999/2099" in extracted
    assert "Directivei (UE) 2016/943" in extracted
    assert "Regulamentului (UE) 2016/679" in extracted

    assert _citation_matches_profile("O.U.G. nr. 25/2019", profile) is True
    assert _citation_matches_profile("Directivei (UE) 2016/943", profile) is True
    assert _citation_matches_profile("Regulamentului (UE) 2016/679", profile) is True
    assert _citation_matches_profile("H.G. nr. 999/2099", profile) is False
