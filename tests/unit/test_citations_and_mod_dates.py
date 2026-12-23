"""Unit tests for R4 citation extraction, anti-hallucination modification dates, and callbacks."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from google.genai import types

from legalr.callbacks.audit_log import after_tool_audit_log
from legalr.callbacks.citation_check import after_agent_citation_check
from legalr.config import get_settings
from legalr.tools.validators import extract_and_verify_citations, format_citation_ledger_markdown


def test_expanded_citation_regex_captures_ro_and_eu_authorities() -> None:
    text = (
        "Potrivit Art. 1355 Codul Civil, Legii nr. 287/2009, OUG nr. 25/2019, "
        "Decizia CCR nr. 123/2023, Commission Implementing Decision (EU) 2021/914 "
        "(EU SCCs 2021/914), Case C-311/18, Codul Muncii, Codul de Procedură Civilă, "
        "GDPR, EU AI Act, NIS2 și DORA."
    )
    res = extract_and_verify_citations(text)
    found = res["citations_found"]
    for expected in (
        "Art. 1355 Codul Civil",
        "OUG nr. 25/2019",
        "Decizia CCR nr. 123/2023",
        "Commission Implementing Decision (EU) 2021/914",
        "EU SCCs 2021/914",
        "Case C-311/18",
        "Codul Muncii",
        "Codul de Procedură Civilă",
        "GDPR",
        "EU AI Act",
        "NIS2",
        "DORA",
    ):
        assert expected in found, f"Missing citation {expected} in {found}"


def test_anti_hallucination_registry_backed_vs_unbacked_dates() -> None:
    registry = {
        "codul civil": {
            "citation": "Codul Civil (Legea nr. 287/2009)",
            "statute_id": "ro_codul_civil_287_2009",
            "url": "https://legislatie.just.ro/Public/DetaliiDocument/109884",
            "latest_modification_date": "2024-07-15",
            "modification_date_status": "VERIFIED",
            "modification_date_reason": "Confirmed from legislatie.just.ro",
        },
        "legea nr. 8/1996": {
            "citation": "Legea nr. 8/1996",
            "statute_id": "ro_legea_8_1996",
            "url": "https://legislatie.just.ro/",
            "latest_modification_date": None,
            "modification_date_status": "UNVERIFIED",
            "modification_date_reason": "Portal root URL lacks specific document ID",
        },
    }
    grounded = ["Codul Civil (Legea nr. 287/2009) (https://legislatie.just.ro/Public/DetaliiDocument/109884)"]

    # (a) Registry-backed date stated accurately -> VERIFIED and accounted
    ok_text = "Conform Art. 1355 Codul Civil (ultima modificare: 2024-07-15), clauza este validă."
    res_ok = extract_and_verify_citations(
        ok_text,
        grounded_sources=grounded,
        verified_law_registry=registry,
    )
    assert res_ok["all_verified"] is True
    assert res_ok["all_modification_dates_accounted"] is True
    assert res_ok["missing_modification_dates"] == []
    assert res_ok["modification_dates"]["Art. 1355 Codul Civil"]["status"] == "VERIFIED"
    assert res_ok["modification_dates"]["Art. 1355 Codul Civil"]["backed_by_registry"] is True

    # (b) Unbacked YYYY-MM-DD date written in text without registry confirmation MUST NOT pass
    hallucinated_text = (
        "Conform Art. 28 GDPR (ultima modificare: 2025-11-01), prelucrarea necesită acord."
    )
    res_hallucinated = extract_and_verify_citations(
        hallucinated_text,
        grounded_sources=["Regulation (EU) 2016/679 GDPR"],
        verified_law_registry=registry,
    )
    assert res_hallucinated["all_modification_dates_accounted"] is False
    assert "Art. 28 GDPR" in res_hallucinated["missing_modification_dates"]
    assert "Art. 28 GDPR" in res_hallucinated["unverified_modification_dates"]
    assert res_hallucinated["modification_dates"]["Art. 28 GDPR"]["status"] == "UNVERIFIED"
    assert res_hallucinated["modification_dates"]["Art. 28 GDPR"]["backed_by_registry"] is False

    # (c) Registry says 2024-07-15, text states a different date 2025-01-01 -> rejected
    mismatch_text = "Art. 1355 Codul Civil (ultima modificare: 2025-01-01)."
    res_mismatch = extract_and_verify_citations(
        mismatch_text,
        grounded_sources=grounded,
        verified_law_registry=registry,
    )
    assert res_mismatch["all_modification_dates_accounted"] is False
    assert "Art. 1355 Codul Civil" in res_mismatch["missing_modification_dates"]

    # (d) Registry has verified date, but text omits it without UNVERIFIED marker -> flagged
    omitted_text = "Potrivit Art. 1355 Codul Civil, răspunderea nu poate fi exclusă."
    res_omitted = extract_and_verify_citations(
        omitted_text,
        grounded_sources=grounded,
        verified_law_registry=registry,
    )
    assert res_omitted["all_modification_dates_accounted"] is False
    assert "Art. 1355 Codul Civil" in res_omitted["missing_modification_dates"]

    # (e) Unverified law with explicit UNVERIFIED flag -> accounted, though still unverified
    explicit_unverified_text = (
        "Conform Art. 1355 Codul Civil (2024-07-15) și Legea nr. 8/1996 "
        "[MODIFICATION DATE: UNVERIFIED — portal root URL]."
    )
    res_explicit = extract_and_verify_citations(
        explicit_unverified_text,
        grounded_sources=grounded,
        verified_law_registry=registry,
    )
    assert res_explicit["all_modification_dates_accounted"] is True
    assert res_explicit["missing_modification_dates"] == []
    assert "Legea nr. 8/1996" in res_explicit["unverified_modification_dates"]
    assert "Art. 1355 Codul Civil" not in res_explicit["unverified_modification_dates"]


def test_format_citation_ledger_markdown_output() -> None:
    registry = {
        "287/2009": {
            "citation": "Codul Civil (Legea nr. 287/2009)",
            "statute_id": "ro_codul_civil_287_2009",
            "url": "https://legislatie.just.ro/Public/DetaliiDocument/109884",
            "latest_modification_date": "2024-07-15",
            "modification_date_status": "VERIFIED",
        }
    }
    text = (
        "Under Art. 1355 Codul Civil (2024-07-15) and Legea nr. 8/1996 "
        "[MODIFICATION DATE: UNVERIFIED]."
    )
    report = extract_and_verify_citations(
        text,
        grounded_sources=["Codul Civil Legea 287/2009"],
        verified_law_registry=registry,
    )
    ledger = format_citation_ledger_markdown(report, verified_law_registry=registry)
    assert "| Citation | Grounded | Source URL | Latest Modification Date |" in ledger
    assert "https://legislatie.just.ro/Public/DetaliiDocument/109884" in ledger
    assert "2024-07-15" in ledger
    assert "[MODIFICATION DATE: UNVERIFIED" in ledger


def test_after_agent_citation_check_enforces_modification_dates() -> None:
    registry = {
        "codul civil": {
            "citation": "Codul Civil (Legea nr. 287/2009)",
            "statute_id": "ro_codul_civil_287_2009",
            "url": "https://legislatie.just.ro/Public/DetaliiDocument/109884",
            "latest_modification_date": "2024-07-15",
            "modification_date_status": "VERIFIED",
        }
    }

    # Case 1: Grounded citation with missing modification date -> appends modification date warning
    ev_missing_date = SimpleNamespace(
        author="memo_synthesizer",
        content=types.Content(
            role="model",
            parts=[types.Part(text="Potrivit Art. 1355 Codul Civil, clauza este validă.")],
        ),
    )
    ctx_missing = SimpleNamespace(
        agent_name="memo_synthesizer",
        state={
            "grounded_sources": ["Codul Civil Legea 287/2009"],
            "verified_law_registry": registry,
        },
        session=SimpleNamespace(events=[ev_missing_date]),
    )
    amended = after_agent_citation_check(ctx_missing)
    assert amended is not None
    assert "UNVERIFIED MODIFICATION DATES — REQUIRES LAWYER CHECK" in amended.parts[0].text
    assert "UNVERIFIED CITATIONS" not in amended.parts[0].text

    # Case 2: Grounded citation with matching registry date -> returns None (passes)
    ev_ok = SimpleNamespace(
        author="memo_synthesizer",
        content=types.Content(
            role="model",
            parts=[
                types.Part(
                    text="Potrivit Art. 1355 Codul Civil (ultima modificare: 2024-07-15), clauza este validă."
                )
            ],
        ),
    )
    ctx_ok = SimpleNamespace(
        agent_name="memo_synthesizer",
        state={
            "grounded_sources": ["Codul Civil Legea 287/2009"],
            "verified_law_registry": registry,
        },
        session=SimpleNamespace(events=[ev_ok]),
    )
    assert after_agent_citation_check(ctx_ok) is None


def test_after_tool_audit_log_captures_search_agent_and_lookup_results(
    tmp_path: Path,
    monkeypatch,
) -> None:
    settings = get_settings()
    log_file = tmp_path / "audit.jsonl"
    monkeypatch.setattr(settings.storage, "audit_log_path", str(log_file))

    ctx = SimpleNamespace(
        agent_name="memo_synthesizer",
        state={
            "matter_id": "MAT-R2",
            "temp:_adk_grounding_metadata": {
                "grounding_chunks": [
                    {
                        "web": {
                            "title": "EUR-Lex GDPR",
                            "uri": "https://eur-lex.europa.eu/eli/reg/2016/679/oj",
                        }
                    }
                ]
            },
        },
    )

    # 1. google_search_agent string response + grounding metadata
    after_tool_audit_log(
        SimpleNamespace(name="google_search_agent"),
        {"request": "GDPR Regulation (EU) 2016/679"},
        ctx,
        "GDPR Regulation (EU) 2016/679 applies to EU controllers.",
    )
    assert any("EUR-Lex GDPR" in src for src in ctx.state["grounded_sources"])

    # 2. fetch_official_legal_source structured response
    after_tool_audit_log(
        SimpleNamespace(name="fetch_official_legal_source"),
        {"url_or_statute": "GDPR"},
        ctx,
        {
            "status": "ok",
            "citation": "GDPR — Regulation (EU) 2016/679",
            "statute_id": "eu_gdpr_2016_679",
            "url": "https://eur-lex.europa.eu/eli/reg/2016/679/oj",
            "latest_modification_date": "2024-07-15",
            "modification_date_status": "VERIFIED",
            "modification_date_reason": "Confirmed via ELI",
            "amending_act": "",
            "excerpt": "Regulation (EU) 2016/679 text",
        },
    )
    assert ctx.state["verified_law_registry"]["gdpr"]["latest_modification_date"] == "2024-07-15"
    assert log_file.exists()


def test_cod_without_ul_dotted_abbreviations_genitives_and_per_occurrence_checks() -> None:
    # Fix 1, 2, 3: "Cod Civil", "Cod Muncii", "Cod de Procedură Civilă", "O.U.G. nr. ...",
    # "H.G. nr. ...", "Directivei (UE) 2016/943", "Regulamentului (UE) 2016/679"
    sample = (
        "Conform Art. 1355 Cod Civil, Art. 10 Cod Muncii, Art. 181 Cod de Procedură Civilă, "
        "O.U.G. nr. 25/2019, H.G. nr. 905/2017, Directivei (UE) 2016/943 și "
        "Regulamentului (UE) 2016/679, măsurile sunt aplicabile."
    )
    extracted = extract_and_verify_citations(sample)
    found = extracted["citations_found"]
    for expected in (
        "Art. 1355 Cod Civil",
        "Art. 10 Cod Muncii",
        "Art. 181 Cod de Procedură Civilă",
        "O.U.G. nr. 25/2019",
        "H.G. nr. 905/2017",
        "Directivei (UE) 2016/943",
        "Regulamentului (UE) 2016/679",
    ):
        assert expected in found, f"Expected '{expected}' in {found}"

    # Verify Fix 1 & 2 grounding + registry matching against canonical entries
    from legalr.tools.search import _build_registry_keys

    cod_keys = _build_registry_keys(
        "Codul Civil (Legea nr. 287/2009)",
        "ro_codul_civil_287_2009",
        "https://legislatie.just.ro/Public/DetaliiDocument/109884",
    )
    assert "cod civil" in cod_keys
    oug_keys = _build_registry_keys(
        "OUG nr. 25/2019",
        "ro_oug_25_2019",
        "https://legislatie.just.ro/Public/DetaliiDocument/212817",
    )
    assert "o.u.g. nr. 25/2019" in oug_keys

    registry = {
        "cod civil": {
            "citation": "Codul Civil (Legea nr. 287/2009)",
            "statute_id": "ro_codul_civil_287_2009",
            "url": "https://legislatie.just.ro/Public/DetaliiDocument/109884",
            "latest_modification_date": "2024-07-15",
            "modification_date_status": "VERIFIED",
        },
        "o.u.g. nr. 25/2019": {
            "citation": "OUG nr. 25/2019",
            "statute_id": "ro_oug_25_2019",
            "url": "https://legislatie.just.ro/Public/DetaliiDocument/212817",
            "latest_modification_date": "2024-05-10",
            "modification_date_status": "VERIFIED",
        },
    }
    res_cod_oug = extract_and_verify_citations(
        "Conform Art. 1355 Cod Civil (2024-07-15) și O.U.G. nr. 25/2019 (2024-05-10).",
        grounded_sources=["Codul Civil (Legea nr. 287/2009)", "OUG nr. 25/2019"],
        verified_law_registry=registry,
    )
    assert res_cod_oug["all_verified"] is True
    assert res_cod_oug["all_modification_dates_accounted"] is True
    assert res_cod_oug["modification_dates"]["Art. 1355 Cod Civil"]["status"] == "VERIFIED"
    assert res_cod_oug["modification_dates"]["O.U.G. nr. 25/2019"]["status"] == "VERIFIED"

    # Fix 4: Per-occurrence anti-hallucination check across multiple occurrences of same citation
    # Prose states unbacked date without UNVERIFIED flag, even though later table row says UNVERIFIED
    mixed_text = (
        "Potrivit Art. 28 GDPR (ultima modificare: 2025-11-01), operatorul răspunde.\n\n"
        "| Citation | Grounded | Source URL | Latest Modification Date |\n"
        "| Art. 28 GDPR | VERIFIED | https://eur-lex.europa.eu/ | [MODIFICATION DATE: UNVERIFIED] |\n"
    )
    res_mixed = extract_and_verify_citations(
        mixed_text,
        grounded_sources=["Regulation (EU) 2016/679 GDPR"],
        verified_law_registry=registry,
    )
    assert res_mixed["all_modification_dates_accounted"] is False
    assert "Art. 28 GDPR" in res_mixed["missing_modification_dates"]
    assert "Art. 28 GDPR" in res_mixed["unverified_modification_dates"]


def test_clean_final_response_formatting_passed_and_unresolved() -> None:
    from legalr.agents.judge import (
        JudgeIssue,
        JudgeVerdict,
        _format_passed_output,
        _format_unresolved_handoff,
    )

    clean_audit = {
        "all_verified": True,
        "unverified": [],
        "missing_modification_dates": [],
        "unverified_modification_dates": [],
    }

    # Romanian text with no explicit language in state -> auto-selects RO disclaimer and collapses stacked rules
    ro_out = _format_passed_output(
        "---\n\n### Concluzie\n\n\n\nTermenul de apel expiră marți.\n\n---\n\n---\n",
        clean_audit,
        {},
        iteration=1,
        max_iters=3,
    )
    assert "[NECESITĂ VALIDARE JURIDICĂ]" in ro_out
    assert "[JUDGE VERIFICATION: PASSED (Iteration 1/3)]" in ro_out
    assert "---\n\n---" not in ro_out
    assert "\n\n\n" not in ro_out

    # Unresolved handoff renders a compact callout without raw internal Fix instructions or vertical item wall
    verdict = JudgeVerdict(
        passed=False,
        summary="Missing confirmed modification dates.",
        issues=[
            JudgeIssue(
                category="missing_modification_date",
                severity="HIGH",
                description="Art. 28 GDPR lacks a confirmed modification date.",
                fix_instruction="Invoke lookup_current_law to confirm.",
            )
        ],
        unverified_items=["Art. 28 GDPR", "EU AI Act"],
    )
    handoff = _format_unresolved_handoff(
        "### Assessment\n\nSummary body.",
        verdict,
        ["GDPR"],
        clean_audit,
        {"language": "en"},
        max_iters=3,
    )
    assert "**[JUDGE VERIFICATION: UNRESOLVED AFTER 3 ITERATIONS — HANDED OFF FOR LAWYER REVIEW]**" in handoff
    assert "`Art. 28 GDPR`, `EU AI Act`, `GDPR`" in handoff
    assert "Invoke lookup_current_law" not in handoff
    assert "[LAWYER SUPERVISION REQUIRED]" in handoff
    assert "---\n\n---" not in handoff


