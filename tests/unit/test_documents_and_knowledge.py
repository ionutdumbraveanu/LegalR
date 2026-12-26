"""Unit tests for document parsing, clause segmentation, diffs, and knowledge tools."""

import json
from pathlib import Path

from docx import Document as DocxDocument

from legalr.tools.documents import (
    generate_redline_diff,
    list_matter_documents,
    parse_document,
    segment_clauses,
)
from legalr.tools.knowledge import (
    get_jurisdiction_profile,
    list_templates,
    load_compliance_checklist,
    query_knowledge_base,
    query_playbook,
    render_template,
)


def test_parse_sample_nda_and_segment_clauses() -> None:
    res = parse_document("data/samples/sample_vendor_nda.txt")
    assert res["status"] == "ok"
    assert res["clause_count"] >= 5
    headings = [c["heading"] for c in res["clauses"]]
    assert any("Section 3. Penalty Clause" in h for h in headings)


def test_parse_generated_docx(tmp_path: Path) -> None:
    docx_path = tmp_path / "sample.docx"
    doc = DocxDocument()
    doc.add_paragraph("Art. 1 Obiectul contractului")
    doc.add_paragraph("Prestatorul furnizează servicii juridice.")
    doc.add_paragraph("Art. 2 Răspunderea")
    doc.add_paragraph("Răspunderea este limitată conform legii.")
    doc.save(str(docx_path))

    res = parse_document(str(docx_path))
    assert res["status"] == "ok"
    assert res["extension"] == ".docx"
    assert res["clause_count"] == 2
    assert "Prestatorul" in res["clauses"][0]["body"]


def test_list_matter_documents_and_redline_diff() -> None:
    listing = list_matter_documents("data/samples")
    assert listing["status"] == "ok"
    assert listing["count"] >= 2

    diff = generate_redline_diff(
        "Confidentiality survives in perpetuity.",
        "Confidentiality survives for 3 years from termination.",
        label="Section 2",
    )
    assert diff["has_changes"] is True
    assert "-Confidentiality survives in perpetuity." in diff["unified_diff"]
    assert "+Confidentiality survives for 3 years from termination." in diff["unified_diff"]


def test_playbooks_checklists_templates_and_rag() -> None:
    profile = get_jurisdiction_profile("ro_eu")
    assert profile["status"] == "ok"
    assert profile["profile"]["legal_tradition"] == "civil_law"

    nda_pb = query_playbook("nda", topic="penalty")
    assert nda_pb["status"] == "ok"
    assert len(nda_pb["clauses"]) >= 1

    gdpr = load_compliance_checklist("gdpr")
    assert gdpr["status"] == "ok"
    assert len(gdpr["checks"]) >= 5

    templates = list_templates()
    assert templates["count"] >= 3

    rendered = render_template(
        "nda_bilingual_ro_en",
        json.dumps({"PARTY_A_NAME": "AlphaTech S.R.L.", "TERM_YEARS": "3"}),
    )
    assert rendered["status"] == "ok"
    assert "AlphaTech S.R.L." in rendered["rendered_text"]
    assert "PARTY_B_NAME" in rendered["unfilled_placeholders"]
    assert rendered["is_complete"] is False

    kb = query_knowledge_base("clauză penală")
    assert kb["status"] == "ok"
    assert kb["count"] >= 1


def test_segment_clauses_markdown() -> None:
    clauses = segment_clauses("# Intro\nHello\n## 1. Scope\nWork\n## 2. Fees\nPay")
    assert len(clauses) == 3
