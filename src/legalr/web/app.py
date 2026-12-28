"""FastAPI server exposing LegalR's ADK root_agent over SSE with HITL and document uploads."""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import uuid
from collections.abc import AsyncGenerator
from contextlib import aclosing
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from google.adk.agents import BaseAgent
from google.adk.events import Event, EventActions
from google.adk.runners import Runner
from google.adk.sessions.sqlite_session_service import SqliteSessionService
from google.genai import types
from pydantic import BaseModel, Field, field_validator

from legalr.agent import root_agent
from legalr.config import REPO_ROOT, get_settings, resolve_repo_path
from legalr.web.session_store import SQLiteWebSessionStore

STATIC_DIR = Path(__file__).resolve().parent / "static"
APP_NAME = "legalr_web"
DEFAULT_USER_ID = "lawyer"
ALLOWED_UPLOAD_EXTS = frozenset({".pdf", ".docx", ".txt", ".md"})
MAX_UPLOAD_BYTES = 15 * 1024 * 1024  # 15 MB


def _load_dotenv_if_present() -> None:
    """Populate environment from repo .env without overriding already-set variables."""
    env_path = REPO_ROOT / ".env"
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


class CreateSessionRequest(BaseModel):
    persona: str = "in_house"
    language: str = "en"
    jurisdiction_profile: str = "ro_eu"


class UpdateContextRequest(BaseModel):
    persona: str | None = None
    language: str | None = None
    jurisdiction_profile: str | None = None


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=32000)
    attachments: list[str] = Field(default_factory=list)

    @field_validator("message")
    @classmethod
    def _reject_blank_message(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Message cannot be blank.")
        return stripped


class ConfirmHitlRequest(BaseModel):
    confirmation_id: str = Field(min_length=1)
    confirmed: bool


def _sse(event: str, data: dict[str, Any]) -> str:
    payload = json.dumps(data, ensure_ascii=False, default=str)
    return f"event: {event}\ndata: {payload}\n\n"


def _sanitize_filename(filename: str) -> str:
    base = Path(filename or "document.txt").name
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", base).strip("._")
    return safe or "document.txt"


def _validate_attachment_paths(session_id: str, attachments: list[str]) -> list[str]:
    """Ensure attachment paths strictly reside inside data/samples or this session's uploads."""
    samples_root = resolve_repo_path("data/samples").resolve()
    uploads_root = resolve_repo_path(f"data/uploads/{session_id}").resolve()
    validated: list[str] = []
    seen: set[str] = set()

    for raw in attachments:
        rel = str(raw).strip()
        if not rel or Path(rel).is_absolute():
            raise HTTPException(
                status_code=400,
                detail=f"Invalid attachment path: '{rel}'",
            )
        candidate = resolve_repo_path(rel).resolve()
        in_samples = candidate.is_relative_to(samples_root)
        in_uploads = candidate.is_relative_to(uploads_root)
        if not (in_samples or in_uploads):
            raise HTTPException(
                status_code=400,
                detail=f"Attachment path outside allowed directories: '{rel}'",
            )
        if not candidate.is_file() or candidate.suffix.lower() not in ALLOWED_UPLOAD_EXTS:
            raise HTTPException(
                status_code=400,
                detail=f"Attachment not found or unsupported type: '{rel}'",
            )
        if rel not in seen:
            seen.add(rel)
            validated.append(rel)

    return validated


def _extract_state_snapshot(state: dict[str, Any]) -> dict[str, Any]:
    token_summary = state.get("token_usage_summary") or {}
    grounded = state.get("grounded_sources") or []
    verified_registry = state.get("verified_law_registry") or {}
    pii = state.get("pii_redactions") or {}
    return {
        "matter_id": state.get("matter_id") or None,
        "persona": state.get("persona") or "in_house",
        "language": state.get("language") or "en",
        "jurisdiction_profile": state.get("jurisdiction_profile") or "ro_eu",
        "judge_passed": state.get("judge_passed"),
        "judge_iteration": state.get("judge_iteration"),
        "judge_max_iterations": state.get("judge_max_iterations"),
        "grounded_sources_count": len(grounded),
        "verified_laws_count": len(verified_registry),
        "pii_redactions": pii,
        "token_usage": {
            "llm_calls": token_summary.get("llm_calls", 0),
            "total_tokens": token_summary.get("total_tokens", 0),
            "estimated_cost_usd": token_summary.get("estimated_cost_usd", 0.0),
        },
    }


def _list_sample_documents() -> list[dict[str, str]]:
    samples_dir = resolve_repo_path("data/samples")
    if not samples_dir.exists():
        return []
    items: list[dict[str, str]] = []
    for path in sorted(samples_dir.iterdir()):
        if path.is_file() and path.suffix.lower() in ALLOWED_UPLOAD_EXTS:
            items.append(
                {
                    "name": path.name,
                    "path": str(path.relative_to(REPO_ROOT)),
                }
            )
    return items


def _extract_hitl_payload(fc: Any) -> dict[str, Any]:
    args = getattr(fc, "args", None) or {}
    tool_conf = args.get("toolConfirmation") or args.get("tool_confirmation") or {}
    orig_call = args.get("originalFunctionCall") or args.get("original_function_call") or {}
    hint = tool_conf.get("hint") or args.get("hint") or "Lawyer approval required before proceeding."
    payload = tool_conf.get("payload") or args.get("payload") or {}
    tool_name = (
        payload.get("tool_name")
        or orig_call.get("name")
        or args.get("tool_name")
        or "sensitive_tool"
    )
    args_preview = payload.get("args_preview") or orig_call.get("args") or {}
    return {
        "confirmation_id": getattr(fc, "id", ""),
        "tool_name": str(tool_name),
        "hint": str(hint),
        "args_preview": args_preview,
    }


def create_app(
    agent: BaseAgent | None = None,
    session_db_path: Path | str | None = None,
) -> FastAPI:
    """Create the LegalR FastAPI web application."""
    _load_dotenv_if_present()

    if session_db_path is None:
        resolved_db_path = resolve_repo_path(get_settings().storage.sessions_db_path)
        resolved_db_path.parent.mkdir(parents=True, exist_ok=True)
        db_path_str = str(resolved_db_path)
    else:
        db_path_str = str(session_db_path)
        if db_path_str not in ("", ":memory:"):
            Path(db_path_str).parent.mkdir(parents=True, exist_ok=True)

    active_agent = agent or root_agent
    session_service = SqliteSessionService(db_path=db_path_str)
    session_store = SQLiteWebSessionStore(db_path=db_path_str)
    runner = Runner(
        app_name=APP_NAME,
        agent=active_agent,
        session_service=session_service,
    )

    # Per-session concurrency locks (in-memory runtime coordination)
    session_locks: dict[str, asyncio.Lock] = {}

    web_app = FastAPI(
        title="LegalR — EU & Romania Legal Aid UI",
        version="0.1.0",
    )
    web_app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @web_app.get("/", include_in_schema=False)
    async def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    @web_app.get("/api/config")
    async def get_config() -> dict[str, Any]:
        settings = get_settings()
        return {
            "app_name": "LegalR",
            "model": settings.model.default,
            "jurisdiction": settings.jurisdiction.default_profile,
            "hitl_mode": settings.guardrails.hitl_mode,
            "pii_masking_enabled": settings.guardrails.pii_masking_enabled,
            "judge_enabled": settings.judge.enabled,
            "judge_max_iterations": settings.judge.max_iterations,
            "samples": _list_sample_documents(),
        }

    @web_app.get("/api/sessions")
    async def list_sessions() -> dict[str, Any]:
        ordered = session_store.list_sessions()
        return {
            "sessions": [
                {
                    "session_id": s["session_id"],
                    "title": s["title"],
                    "created_at": s["created_at"],
                    "updated_at": s["updated_at"],
                    "message_count": len(s["messages"]),
                }
                for s in ordered
            ]
        }

    @web_app.post("/api/sessions")
    async def create_session(req: CreateSessionRequest | None = None) -> dict[str, Any]:
        payload = req or CreateSessionRequest()
        session_id = uuid.uuid4().hex[:12]
        now = datetime.now(UTC).isoformat()
        initial_state = {
            "persona": payload.persona,
            "language": payload.language,
            "jurisdiction_profile": payload.jurisdiction_profile,
        }
        await session_service.create_session(
            app_name=APP_NAME,
            user_id=DEFAULT_USER_ID,
            session_id=session_id,
            state=initial_state,
        )
        meta = {
            "session_id": session_id,
            "title": "New legal session",
            "created_at": now,
            "updated_at": now,
            "messages": [],
            "pending_hitl": None,
        }
        session_store.upsert(meta)
        session_locks[session_id] = asyncio.Lock()
        return {
            "session_id": session_id,
            "title": meta["title"],
            "state": _extract_state_snapshot(initial_state),
        }

    @web_app.get("/api/sessions/{session_id}")
    async def get_session(session_id: str) -> dict[str, Any]:
        meta = session_store.get(session_id)
        sess = await session_service.get_session(
            app_name=APP_NAME,
            user_id=DEFAULT_USER_ID,
            session_id=session_id,
        )
        if meta is None or sess is None:
            raise HTTPException(status_code=404, detail="Session not found")
        return {
            "session_id": session_id,
            "title": meta["title"],
            "messages": meta["messages"],
            "pending_hitl": meta["pending_hitl"],
            "state": _extract_state_snapshot(dict(sess.state)),
        }

    @web_app.patch("/api/sessions/{session_id}/context")
    async def update_context(session_id: str, req: UpdateContextRequest) -> dict[str, Any]:
        meta = session_store.get(session_id)
        sess = await session_service.get_session(
            app_name=APP_NAME,
            user_id=DEFAULT_USER_ID,
            session_id=session_id,
        )
        if meta is None or sess is None:
            raise HTTPException(status_code=404, detail="Session not found")

        state_delta: dict[str, Any] = {}
        if req.persona and req.persona.strip():
            state_delta["persona"] = req.persona.strip()
        if req.language and req.language.strip():
            state_delta["language"] = req.language.strip()
        if req.jurisdiction_profile and req.jurisdiction_profile.strip():
            state_delta["jurisdiction_profile"] = req.jurisdiction_profile.strip()

        if state_delta:
            await session_service.append_event(
                sess,
                Event(
                    invocation_id=f"ctx-{uuid.uuid4().hex[:8]}",
                    author="user",
                    actions=EventActions(state_delta=state_delta),
                ),
            )
            sess = await session_service.get_session(
                app_name=APP_NAME,
                user_id=DEFAULT_USER_ID,
                session_id=session_id,
            )

        meta["updated_at"] = datetime.now(UTC).isoformat()
        session_store.upsert(meta)
        snapshot_state = dict(sess.state) if sess is not None else state_delta
        return {"session_id": session_id, "state": _extract_state_snapshot(snapshot_state)}

    @web_app.delete("/api/sessions/{session_id}")
    async def delete_session(session_id: str) -> dict[str, Any]:
        if not session_store.exists(session_id):
            raise HTTPException(status_code=404, detail="Session not found")
        session_store.delete(session_id)
        session_locks.pop(session_id, None)
        await session_service.delete_session(
            app_name=APP_NAME,
            user_id=DEFAULT_USER_ID,
            session_id=session_id,
        )
        upload_dir = resolve_repo_path(f"data/uploads/{session_id}")
        if upload_dir.exists():
            shutil.rmtree(upload_dir, ignore_errors=True)
        return {"deleted": True, "session_id": session_id}

    @web_app.post("/api/sessions/{session_id}/upload")
    async def upload_document(
        session_id: str,
        file: Annotated[UploadFile, File()],
    ) -> dict[str, Any]:
        if not session_store.exists(session_id):
            raise HTTPException(status_code=404, detail="Session not found")
        safe_name = _sanitize_filename(file.filename or "document.txt")
        ext = Path(safe_name).suffix.lower()
        if ext not in ALLOWED_UPLOAD_EXTS:
            raise HTTPException(
                status_code=400,
                detail=f"Unsupported file type '{ext}'. Allowed: {', '.join(sorted(ALLOWED_UPLOAD_EXTS))}",
            )

        buf = bytearray()
        chunk_size = 64 * 1024
        while True:
            chunk = await file.read(chunk_size)
            if not chunk:
                break
            buf.extend(chunk)
            if len(buf) > MAX_UPLOAD_BYTES:
                raise HTTPException(status_code=413, detail="File exceeds 15 MB limit.")

        upload_dir = resolve_repo_path(f"data/uploads/{session_id}")
        upload_dir.mkdir(parents=True, exist_ok=True)
        dest = upload_dir / safe_name
        if dest.exists():
            stem = Path(safe_name).stem
            dest = upload_dir / f"{stem}_{uuid.uuid4().hex[:6]}{ext}"
            safe_name = dest.name
        dest.write_bytes(bytes(buf))
        rel_path = str(dest.relative_to(REPO_ROOT))
        return {"name": safe_name, "path": rel_path, "size_bytes": len(buf)}

    async def _stream_runner_turn(
        session_id: str,
        meta: dict[str, Any],
        new_message: types.Content,
        lock: asyncio.Lock,
    ) -> AsyncGenerator[str, None]:
        trace_steps: list[dict[str, Any]] = []
        final_text = ""
        final_author = active_agent.name
        hitl_payload: dict[str, Any] | None = None

        async with lock:
            try:
                async with aclosing(
                    runner.run_async(
                        user_id=DEFAULT_USER_ID,
                        session_id=session_id,
                        new_message=new_message,
                    )
                ) as agen:
                    async for ev in agen:
                        author = getattr(ev, "author", "") or active_agent.name

                        for fc in ev.get_function_calls():
                            if fc.name == "adk_request_confirmation":
                                hitl_payload = _extract_hitl_payload(fc)
                                meta["pending_hitl"] = hitl_payload
                                meta["updated_at"] = datetime.now(UTC).isoformat()
                                session_store.upsert(meta)
                                yield _sse("hitl_request", hitl_payload)
                            else:
                                step = {
                                    "type": "tool_call",
                                    "agent": author,
                                    "tool": fc.name,
                                }
                                trace_steps.append(step)
                                yield _sse("tool_call", step)

                        for fr in ev.get_function_responses():
                            resp_val = getattr(fr, "response", None)
                            status = (
                                resp_val.get("status", "ok")
                                if isinstance(resp_val, dict)
                                else "ok"
                            )
                            step = {
                                "type": "tool_result",
                                "agent": author,
                                "tool": fr.name,
                                "status": str(status),
                            }
                            trace_steps.append(step)
                            yield _sse("tool_result", step)

                        content = getattr(ev, "content", None)
                        parts = getattr(content, "parts", None) or []
                        text_chunks = [
                            p.text
                            for p in parts
                            if getattr(p, "text", None) and not getattr(p, "thought", False)
                        ]
                        if text_chunks and not getattr(ev, "partial", False):
                            joined = "\n".join(text_chunks).strip()
                            if joined:
                                final_text = joined
                                final_author = author
                                yield _sse(
                                    "agent",
                                    {"agent": author, "status": "responding"},
                                )

                sess = await session_service.get_session(
                    app_name=APP_NAME,
                    user_id=DEFAULT_USER_ID,
                    session_id=session_id,
                )
                snapshot = _extract_state_snapshot(dict(sess.state)) if sess else {}
                meta["updated_at"] = datetime.now(UTC).isoformat()

                if final_text:
                    assistant_msg = {
                        "id": uuid.uuid4().hex[:10],
                        "role": "assistant",
                        "author": final_author,
                        "content": final_text,
                        "trace": trace_steps,
                        "judge_passed": snapshot.get("judge_passed"),
                        "judge_iteration": snapshot.get("judge_iteration"),
                        "judge_max_iterations": snapshot.get("judge_max_iterations"),
                        "timestamp": meta["updated_at"],
                    }
                    meta["messages"].append(assistant_msg)
                    session_store.upsert(meta)
                    yield _sse("message", assistant_msg)
                else:
                    session_store.upsert(meta)

                yield _sse("state", snapshot)
                yield _sse(
                    "done",
                    {
                        "paused_for_hitl": hitl_payload is not None,
                        "session_id": session_id,
                    },
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                yield _sse(
                    "error",
                    {
                        "message": str(exc),
                        "type": type(exc).__name__,
                    },
                )

    @web_app.post("/api/sessions/{session_id}/chat")
    async def chat(session_id: str, req: ChatRequest) -> StreamingResponse:
        meta = session_store.get(session_id)
        if meta is None:
            raise HTTPException(status_code=404, detail="Session not found")

        lock = session_locks.setdefault(session_id, asyncio.Lock())
        if lock.locked():
            raise HTTPException(
                status_code=409,
                detail="Session already has an active turn in progress.",
            )

        validated_attachments = _validate_attachment_paths(session_id, req.attachments)
        user_text = req.message
        if meta["title"] == "New legal session":
            meta["title"] = (user_text[:54] + "…") if len(user_text) > 54 else user_text

        now = datetime.now(UTC).isoformat()
        meta["updated_at"] = now
        meta["pending_hitl"] = None
        meta["messages"].append(
            {
                "id": uuid.uuid4().hex[:10],
                "role": "user",
                "content": user_text,
                "attachments": validated_attachments,
                "timestamp": now,
            }
        )
        session_store.upsert(meta)

        prompt_for_agent = user_text
        if validated_attachments:
            attached_list = "\n".join(f"- {p}" for p in validated_attachments)
            prompt_for_agent = (
                f"{user_text}\n\n"
                f"Attached local document path(s) for deterministic parsing via `parse_document`:\n"
                f"{attached_list}"
            )

        msg = types.Content(role="user", parts=[types.Part(text=prompt_for_agent)])
        return StreamingResponse(
            _stream_runner_turn(session_id, meta, msg, lock),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @web_app.post("/api/sessions/{session_id}/confirm")
    async def confirm_hitl(session_id: str, req: ConfirmHitlRequest) -> StreamingResponse:
        meta = session_store.get(session_id)
        if meta is None:
            raise HTTPException(status_code=404, detail="Session not found")

        lock = session_locks.setdefault(session_id, asyncio.Lock())
        if lock.locked():
            raise HTTPException(
                status_code=409,
                detail="Session already has an active turn in progress.",
            )

        meta["pending_hitl"] = None
        meta["updated_at"] = datetime.now(UTC).isoformat()
        session_store.upsert(meta)
        msg = types.Content(
            role="user",
            parts=[
                types.Part(
                    function_response=types.FunctionResponse(
                        id=req.confirmation_id,
                        name="adk_request_confirmation",
                        response={"confirmed": req.confirmed},
                    )
                )
            ],
        )
        return StreamingResponse(
            _stream_runner_turn(session_id, meta, msg, lock),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    return web_app


app = create_app()
