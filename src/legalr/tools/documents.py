"""Deterministic document parsing, clause segmentation, redline diff, and export tools."""

from __future__ import annotations

import difflib
import re
from pathlib import Path
from typing import Any

from docx import Document as DocxDocument
from google.adk.tools import ToolContext
from pypdf import PdfReader

from legalr.config import get_settings, resolve_repo_path

_SUPPORTED_EXTENSIONS = {".pdf", ".docx", ".md", ".txt", ".yaml", ".yml", ".json"}
_CLAUSE_HEADING_RE = re.compile(
    r"^(?:"
    r"(?:Art\.?|Articolul|Clauza|Section|Secțiunea|Clause)\s+\d+(?:\.\d+)*[.:]?\s*.*"
    r"|#{1,4}\s+.*"
    r"|\d+(?:\.\d+)*[.)]\s+[A-ZĂÂÎȘȚ].*"
    r")$",
    re.MULTILINE,
)


def segment_clauses(text: str) -> list[dict[str, str]]:
    """Deterministically split legal text into numbered clauses/sections.

    Args:
        text: Raw legal document text.

    Returns:
        List of dicts containing `clause_id`, `heading`, and `body`.
    """
    lines = text.splitlines()
    clauses: list[dict[str, str]] = []
    current_heading = "Preamble"
    current_lines: list[str] = []

    for line in lines:
        stripped = line.strip()
        if stripped and _CLAUSE_HEADING_RE.match(stripped):
            if current_lines and "\n".join(current_lines).strip():
                clauses.append(
                    {
                        "clause_id": f"C{len(clauses) + 1:02d}",
                        "heading": current_heading,
                        "body": "\n".join(current_lines).strip(),
                    }
                )
            current_heading = stripped
            current_lines = []
        else:
            current_lines.append(line)

    if current_lines and "\n".join(current_lines).strip():
        clauses.append(
            {
                "clause_id": f"C{len(clauses) + 1:02d}",
                "heading": current_heading,
                "body": "\n".join(current_lines).strip(),
            }
        )

    return clauses


def parse_document(
    file_path: str,
    tool_context: ToolContext | None = None,
) -> dict[str, Any]:
    """Parse a PDF, DOCX, Markdown, or text legal document and segment its clauses.

    Args:
        file_path: Absolute or repo-relative path to the document.

    Returns:
        Structured dict with metadata, extracted text, and segmented clauses.
    """
    resolved = resolve_repo_path(file_path)
    if not resolved.exists() or not resolved.is_file():
        return {"status": "error", "error": f"Document not found: {file_path}"}

    ext = resolved.suffix.lower()
    if ext not in _SUPPORTED_EXTENSIONS:
        return {"status": "error", "error": f"Unsupported file format: {ext}"}

    pages: int | None = None
    if ext == ".pdf":
        reader = PdfReader(str(resolved))
        pages = len(reader.pages)
        text = "\n\n".join((page.extract_text() or "") for page in reader.pages)
    elif ext == ".docx":
        doc = DocxDocument(str(resolved))
        paragraphs = [p.text for p in doc.paragraphs if p.text.strip()]
        for table in doc.tables:
            for row in table.rows:
                row_text = " | ".join(cell.text.strip() for cell in row.cells)
                if row_text.strip(" |"):
                    paragraphs.append(row_text)
        text = "\n".join(paragraphs)
    else:
        text = resolved.read_text(encoding="utf-8", errors="replace")

    clauses = segment_clauses(text)
    result = {
        "status": "ok",
        "file_path": str(resolved),
        "file_name": resolved.name,
        "extension": ext,
        "pages": pages,
        "char_count": len(text),
        "clause_count": len(clauses),
        "clauses": clauses,
        "full_text": text,
    }

    if tool_context is not None:
        docs = list(tool_context.state.get("active_documents", []))
        entry = {"file_name": resolved.name, "path": str(resolved), "clause_count": len(clauses)}
        if entry not in docs:
            docs.append(entry)
            tool_context.state["active_documents"] = docs

    return result


def list_matter_documents(directory_path: str) -> dict[str, Any]:
    """List all supported legal documents in a folder for intake or due diligence.

    Args:
        directory_path: Absolute or repo-relative folder path.

    Returns:
        Dict with discovered files, extensions, and byte sizes.
    """
    resolved = resolve_repo_path(directory_path)
    if not resolved.exists() or not resolved.is_dir():
        return {"status": "error", "error": f"Directory not found: {directory_path}"}

    files = []
    for path in sorted(resolved.rglob("*")):
        if path.is_file() and path.suffix.lower() in _SUPPORTED_EXTENSIONS:
            files.append(
                {
                    "file_name": path.name,
                    "path": str(path),
                    "extension": path.suffix.lower(),
                    "size_bytes": path.stat().st_size,
                }
            )
    return {"status": "ok", "directory": str(resolved), "count": len(files), "files": files}


def generate_redline_diff(original_text: str, proposed_text: str, label: str = "Clause") -> dict[str, Any]:
    """Generate a deterministic unified diff and inline redline summary between two clause versions.

    Args:
        original_text: Existing counterparty clause text.
        proposed_text: Proposed fallback/redlined clause text.
        label: Clause identifier or heading.

    Returns:
        Dict with unified diff lines and change statistics.
    """
    orig_lines = original_text.strip().splitlines()
    prop_lines = proposed_text.strip().splitlines()
    diff_lines = list(
        difflib.unified_diff(
            orig_lines,
            prop_lines,
            fromfile=f"{label} (Original)",
            tofile=f"{label} (Proposed)",
            lineterm="",
        )
    )
    similarity = round(difflib.SequenceMatcher(None, original_text, proposed_text).ratio(), 3)
    return {
        "status": "ok",
        "label": label,
        "similarity_ratio": similarity,
        "has_changes": bool(diff_lines),
        "unified_diff": "\n".join(diff_lines),
    }


def _write_export_file(filename: str, content: str, output_format: str = "md") -> Path:
    exports_dir = resolve_repo_path(get_settings().storage.exports_dir)
    exports_dir.mkdir(parents=True, exist_ok=True)
    safe_stem = re.sub(r"[^a-zA-Z0-9._-]+", "_", Path(filename).stem).strip("_") or "legal_output"
    fmt = output_format.lower().lstrip(".")

    if fmt == "docx":
        out_path = exports_dir / f"{safe_stem}.docx"
        doc = DocxDocument()
        for block in content.splitlines():
            stripped = block.strip()
            if stripped.startswith("# "):
                doc.add_heading(stripped[2:], level=1)
            elif stripped.startswith("## "):
                doc.add_heading(stripped[3:], level=2)
            elif stripped.startswith("### "):
                doc.add_heading(stripped[4:], level=3)
            else:
                doc.add_paragraph(block)
        doc.save(str(out_path))
        return out_path

    ext = "md" if fmt not in {"txt", "md", "csv", "json"} else fmt
    out_path = exports_dir / f"{safe_stem}.{ext}"
    out_path.write_text(content, encoding="utf-8")
    return out_path


def save_draft_document(
    filename: str,
    content: str,
    output_format: str = "md",
    tool_context: ToolContext | None = None,
) -> dict[str, Any]:
    """Save a drafted legal document (Markdown or DOCX) to the exports folder. HITL-gated.

    Args:
        filename: Target base filename (e.g., `mutual_nda_draft`).
        content: Full document content.
        output_format: `md`, `docx`, or `txt`.

    Returns:
        Dict confirming saved file path and format.
    """
    out_path = _write_export_file(filename, content, output_format=output_format)
    if tool_context is not None:
        tool_context.state["last_exported_file"] = str(out_path)
    return {"status": "ok", "saved_path": str(out_path), "format": output_format}


def export_report(
    filename: str,
    content: str,
    output_format: str = "md",
    tool_context: ToolContext | None = None,
) -> dict[str, Any]:
    """Export a redline report, legal memo, or due-diligence matrix. HITL-gated.

    Args:
        filename: Target base filename (e.g., `nda_redline_report`).
        content: Full report content.
        output_format: `md`, `docx`, `csv`, or `json`.

    Returns:
        Dict confirming exported file path.
    """
    out_path = _write_export_file(filename, content, output_format=output_format)
    if tool_context is not None:
        tool_context.state["last_exported_report"] = str(out_path)
    return {"status": "ok", "exported_path": str(out_path), "format": output_format}
