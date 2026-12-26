"""Deterministic tools for jurisdiction profiles, playbooks, checklists, templates & local RAG."""

from __future__ import annotations

import json
import re
from typing import Any

import yaml
from google.adk.tools import ToolContext

from legalr.config import DATA_DIR, load_jurisdiction_profile
from legalr.storage.local_store import LocalKnowledgeStore

_PLACEHOLDER_RE = re.compile(r"`?\[([A-Z0-9_ /]+)\]`?")


def _record_grounded(tool_context: ToolContext | None, snippet: str) -> None:
    if tool_context is None or not snippet.strip():
        return
    sources = list(tool_context.state.get("grounded_sources", []))
    sources.append(snippet)
    tool_context.state["grounded_sources"] = sources


def get_jurisdiction_profile(
    jurisdiction_id: str = "ro_eu",
    tool_context: ToolContext | None = None,
) -> dict[str, Any]:
    """Load the configured jurisdiction profile (statutes, domains, terminology notes, disclaimers).

    Args:
        jurisdiction_id: Profile identifier (default `ro_eu`).

    Returns:
        Dict representation of the jurisdiction profile.
    """
    profile = load_jurisdiction_profile(jurisdiction_id)
    data = profile.model_dump()
    statute_text = " ".join(
        f"{s.name} {s.scope} {s.url}"
        for group in profile.core_statutes.values()
        for s in group
    )
    _record_grounded(tool_context, statute_text)
    return {"status": "ok", "profile": data}


def query_playbook(
    playbook_type: str,
    topic: str = "",
    tool_context: ToolContext | None = None,
) -> dict[str, Any]:
    """Load and optionally filter a contract review playbook (`nda`, `msa`, `dpa`).

    Args:
        playbook_type: Playbook name or keyword (e.g., `nda`, `msa`, `dpa`).
        topic: Optional clause topic filter (e.g., `liability`, `termination`, `penalty`).

    Returns:
        Matched playbook clauses and red flags.
    """
    playbooks_dir = DATA_DIR / "playbooks"
    if not playbooks_dir.exists():
        return {"status": "error", "error": "Playbooks directory not found."}

    target = playbook_type.lower().strip()
    matched_path = None
    for path in sorted(playbooks_dir.glob("*.yaml")):
        if target in path.stem.lower():
            matched_path = path
            break

    if matched_path is None:
        available = [p.stem for p in sorted(playbooks_dir.glob("*.yaml"))]
        return {
            "status": "error",
            "error": f"No playbook matching '{playbook_type}'. Available: {available}",
        }

    raw = yaml.safe_load(matched_path.read_text(encoding="utf-8")) or {}
    clauses = raw.get("clauses", [])
    if topic.strip():
        t_low = topic.lower().strip()
        filtered = [c for c in clauses if t_low in json.dumps(c, ensure_ascii=False).lower()]
        if filtered:
            clauses = filtered

    _record_grounded(tool_context, json.dumps(raw, ensure_ascii=False))
    return {
        "status": "ok",
        "playbook_id": raw.get("playbook_id", matched_path.stem),
        "title": raw.get("title", matched_path.stem),
        "governing_law_preference": raw.get("governing_law_preference"),
        "clauses": clauses,
    }


def load_compliance_checklist(
    framework: str,
    tool_context: ToolContext | None = None,
) -> dict[str, Any]:
    """Load a deterministic regulatory compliance checklist (`gdpr`, `ai_act`, `labor`).

    Args:
        framework: Keyword matching checklist file (`gdpr_ro`, `eu_ai_act`, `ro_labor_code`).

    Returns:
        Structured checklist items with statute articles and severity levels.
    """
    checklists_dir = DATA_DIR / "compliance_checklists"
    target = framework.lower().strip().replace("-", "_").replace(" ", "_")
    for path in sorted(checklists_dir.glob("*.yaml")):
        if target in path.stem.lower():
            raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
            _record_grounded(tool_context, json.dumps(raw, ensure_ascii=False))
            return {"status": "ok", **raw}

    available = [p.stem for p in sorted(checklists_dir.glob("*.yaml"))]
    return {
        "status": "error",
        "error": f"No checklist matching '{framework}'. Available: {available}",
    }


def list_templates() -> dict[str, Any]:
    """List all available bilingual RO/EN legal document templates."""
    templates_dir = DATA_DIR / "templates"
    if not templates_dir.exists():
        return {"status": "ok", "templates": []}
    items = [
        {"template_name": p.stem, "file_name": p.name, "path": str(p)}
        for p in sorted(templates_dir.glob("*"))
        if p.is_file()
    ]
    return {"status": "ok", "count": len(items), "templates": items}


def load_template(
    template_name: str,
    tool_context: ToolContext | None = None,
) -> dict[str, Any]:
    """Load a raw legal document template and extract all `[PLACEHOLDER]` fields deterministically.

    Args:
        template_name: Template stem or partial name (e.g., `nda_bilingual_ro_en`, `engagement_letter`).

    Returns:
        Dict with template content and sorted list of required placeholder keys.
    """
    templates_dir = DATA_DIR / "templates"
    target = template_name.lower().strip()
    for path in sorted(templates_dir.glob("*")):
        if path.is_file() and target in path.stem.lower():
            content = path.read_text(encoding="utf-8")
            placeholders = sorted(set(re.findall(r"\[([A-Z0-9_]+)\]", content)))
            _record_grounded(tool_context, content)
            return {
                "status": "ok",
                "template_name": path.stem,
                "placeholders": placeholders,
                "content": content,
            }
    available = [p.stem for p in sorted(templates_dir.glob("*")) if p.is_file()]
    return {
        "status": "error",
        "error": f"Template '{template_name}' not found. Available: {available}",
    }


def render_template(
    template_name: str,
    variables_json: str,
    tool_context: ToolContext | None = None,
) -> dict[str, Any]:
    """Render a template with a JSON object of variables and report any remaining unfilled placeholders.

    Args:
        template_name: Template stem or partial name.
        variables_json: JSON string mapping placeholder names to values (e.g., `{"PARTY_A_NAME": "Acme SRL"}`).

    Returns:
        Dict containing rendered text and `unfilled_placeholders` list for lawyer review.
    """
    loaded = load_template(template_name, tool_context=tool_context)
    if loaded["status"] != "ok":
        return loaded

    try:
        variables = json.loads(variables_json)
        if not isinstance(variables, dict):
            return {"status": "error", "error": "variables_json must decode to a JSON object."}
    except json.JSONDecodeError as exc:
        return {"status": "error", "error": f"Invalid JSON in variables_json: {exc}"}

    rendered = loaded["content"]
    for key, val in variables.items():
        clean_key = str(key).strip("[] ")
        rendered = rendered.replace(f"[{clean_key}]", str(val))

    remaining = sorted(set(re.findall(r"\[([A-Z0-9_]+)\]", rendered)))
    if tool_context is not None:
        tool_context.state["draft_output"] = {
            "template_name": loaded["template_name"],
            "unfilled_placeholders": remaining,
        }

    return {
        "status": "ok",
        "template_name": loaded["template_name"],
        "rendered_text": rendered,
        "unfilled_placeholders": remaining,
        "is_complete": len(remaining) == 0,
    }


def query_knowledge_base(
    query: str,
    category: str = "",
    top_k: int = 5,
    tool_context: ToolContext | None = None,
) -> dict[str, Any]:
    """Search LegalR's local knowledge store (playbooks, templates, checklists, precedents).

    Args:
        query: Search keywords (RO or EN).
        category: Optional filter (`playbook`, `template`, `checklist`, `precedent`).
        top_k: Maximum results to return.

    Returns:
        Matched knowledge documents with scores and snippets.
    """
    store = LocalKnowledgeStore()
    cat = category.strip().lower() or None
    results = store.search(query, category=cat, top_k=top_k)

    payload = []
    for doc in results:
        _record_grounded(tool_context, f"{doc.title}\n{doc.content}")
        payload.append(
            {
                "doc_id": doc.doc_id,
                "category": doc.category,
                "title": doc.title,
                "source_path": doc.source_path,
                "score": doc.score,
                "excerpt": doc.content[:1500],
            }
        )
    return {"status": "ok", "query": query, "count": len(payload), "results": payload}
