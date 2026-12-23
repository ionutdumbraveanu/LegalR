"""ADK before_tool callback: Human-in-the-Loop (HITL) approval gate for sensitive actions."""

from __future__ import annotations

from typing import Any

from google.adk.tools import ToolContext
from google.adk.tools.base_tool import BaseTool

from legalr.config import get_settings

SENSITIVE_TOOLS: frozenset[str] = frozenset(
    {
        "save_draft_document",
        "export_report",
        "register_matter",
    }
)


def before_tool_hitl_gate(
    tool: BaseTool,
    args: dict[str, Any],
    tool_context: ToolContext,
) -> dict[str, Any] | None:
    """Require explicit lawyer confirmation before executing mutating or export tools."""
    tool_name = getattr(tool, "name", str(tool))
    if tool_name not in SENSITIVE_TOOLS:
        return None

    settings = get_settings()
    if settings.guardrails.hitl_mode == "auto_approve_local":
        approvals = list(tool_context.state.get("approved_actions", []))
        approvals.append({"tool": tool_name, "mode": "auto_approve_local"})
        tool_context.state["approved_actions"] = approvals
        return None

    confirmation = tool_context.tool_confirmation
    if confirmation is None:
        arg_preview = {k: (v[:120] + "..." if isinstance(v, str) and len(v) > 120 else v) for k, v in args.items()}
        hint = (
            f"Lawyer approval required before executing '{tool_name}'. "
            f"Arguments preview: {arg_preview}"
        )
        if tool_context.function_call_id:
            tool_context.request_confirmation(
                hint=hint,
                payload={"tool_name": tool_name, "args_preview": arg_preview},
            )
        pending = list(tool_context.state.get("pending_approvals", []))
        pending.append({"tool": tool_name, "args_preview": arg_preview})
        tool_context.state["pending_approvals"] = pending
        return {
            "status": "pending_lawyer_approval",
            "tool": tool_name,
            "message": hint,
        }

    if not confirmation.confirmed:
        return {
            "status": "rejected_by_lawyer",
            "tool": tool_name,
            "message": f"Execution of '{tool_name}' was declined by the reviewing lawyer.",
        }

    approvals = list(tool_context.state.get("approved_actions", []))
    approvals.append({"tool": tool_name, "mode": "interactive_confirmed"})
    tool_context.state["approved_actions"] = approvals
    return None
