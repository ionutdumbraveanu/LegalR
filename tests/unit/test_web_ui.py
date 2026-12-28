"""Tests for LegalR's Gemini-style FastAPI Web UI backend and SSE chat endpoints."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from google.adk.agents import LlmAgent
from google.adk.models import LlmRequest, LlmResponse
from google.adk.models.base_llm import BaseLlm
from google.genai import types

from legalr.web.app import create_app


class _EchoLegalLlm(BaseLlm):
    model: str = "echo-legal-test"
    seen_texts: list[list[str]] = []

    async def generate_content_async(
        self,
        llm_request: LlmRequest,
        stream: bool = False,
    ) -> AsyncGenerator[LlmResponse, None]:
        turn_texts: list[str] = []
        for content in llm_request.contents or []:
            for part in content.parts or []:
                if getattr(part, "text", None):
                    turn_texts.append(part.text)
        self.seen_texts.append(turn_texts)
        yield LlmResponse(
            content=types.Content(
                role="model",
                parts=[
                    types.Part(
                        text=(
                            "### Summary\n\nTest legal response.\n\n"
                            "[LAWYER SUPERVISION REQUIRED]"
                        )
                    )
                ],
            )
        )


def _make_test_client(
    session_db_path: Path | str = ":memory:",
    llm: _EchoLegalLlm | None = None,
) -> TestClient:
    fake_agent = LlmAgent(
        name="test_legal_coordinator",
        model=llm or _EchoLegalLlm(seen_texts=[]),
        instruction="Respond concisely.",
    )
    app = create_app(agent=fake_agent, session_db_path=session_db_path)
    return TestClient(app)


def test_web_ui_serves_html_and_config() -> None:
    client = _make_test_client()

    html_res = client.get("/")
    assert html_res.status_code == 200
    assert '<meta name="color-scheme" content="light dark">' in html_res.text
    assert 'id="hitl-dialog"' in html_res.text
    assert 'id="attach-popover"' in html_res.text
    assert 'id="stop-btn"' in html_res.text
    assert 'id="scroll-bottom-btn"' in html_res.text
    assert 'id="confirm-delete-dialog"' in html_res.text
    assert 'id="toast-region"' in html_res.text

    cfg_res = client.get("/api/config")
    assert cfg_res.status_code == 200
    cfg: dict[str, Any] = cfg_res.json()
    assert cfg["app_name"] == "LegalR"
    assert cfg["judge_max_iterations"] >= 1
    assert any(s["name"] == "sample_vendor_nda.txt" for s in cfg["samples"])


def test_web_ui_session_lifecycle_upload_and_sse_chat(tmp_path: Path, monkeypatch) -> None:
    import importlib

    web_app_mod = importlib.import_module("legalr.web.app")
    monkeypatch.setattr(
        web_app_mod,
        "resolve_repo_path",
        lambda rel: (tmp_path / rel)
        if str(rel).startswith("data/uploads")
        else (Path(__file__).resolve().parents[2] / rel),
    )
    monkeypatch.setattr(web_app_mod, "REPO_ROOT", tmp_path)

    client = _make_test_client(session_db_path=tmp_path / "web_sessions.db")

    # 1. Create session
    created = client.post(
        "/api/sessions",
        json={"persona": "law_firm", "language": "ro", "jurisdiction_profile": "ro_eu"},
    )
    assert created.status_code == 200
    session_id = created.json()["session_id"]
    assert created.json()["state"]["persona"] == "law_firm"
    assert created.json()["state"]["language"] == "ro"

    # 2. Update context & verify it persists on a fresh GET (not just local copy)
    patched = client.patch(
        f"/api/sessions/{session_id}/context",
        json={"persona": "solo", "language": "en"},
    )
    assert patched.status_code == 200
    assert patched.json()["state"]["persona"] == "solo"
    assert patched.json()["state"]["language"] == "en"

    reloaded = client.get(f"/api/sessions/{session_id}")
    assert reloaded.status_code == 200
    assert reloaded.json()["state"]["persona"] == "solo"
    assert reloaded.json()["state"]["language"] == "en"

    # 3. Upload valid, duplicate-name, and invalid files
    bad_upload = client.post(
        f"/api/sessions/{session_id}/upload",
        files={"file": ("malware.exe", b"nope", "application/octet-stream")},
    )
    assert bad_upload.status_code == 400

    good_upload = client.post(
        f"/api/sessions/{session_id}/upload",
        files={"file": ("nda.txt", b"Mutual NDA clause 1", "text/plain")},
    )
    assert good_upload.status_code == 200
    uploaded_path = good_upload.json()["path"]
    assert uploaded_path.endswith("nda.txt")

    dup_upload = client.post(
        f"/api/sessions/{session_id}/upload",
        files={"file": ("nda.txt", b"Second version", "text/plain")},
    )
    assert dup_upload.status_code == 200
    assert dup_upload.json()["path"] != uploaded_path
    assert (tmp_path / uploaded_path).read_bytes() == b"Mutual NDA clause 1"

    # 3b. Reject whitespace-only messages and unauthorized attachment paths
    blank_res = client.post(
        f"/api/sessions/{session_id}/chat",
        json={"message": "   \n\t  ", "attachments": []},
    )
    assert blank_res.status_code == 422

    for bad_path in (".env", "../README.md", "/etc/passwd", "data/uploads/other_sess/secret.txt"):
        trav_res = client.post(
            f"/api/sessions/{session_id}/chat",
            json={"message": "Parse this", "attachments": [bad_path]},
        )
        assert trav_res.status_code == 400

    # 4. SSE chat turn
    with client.stream(
        "POST",
        f"/api/sessions/{session_id}/chat",
        json={"message": "Review this NDA", "attachments": [uploaded_path]},
    ) as stream_res:
        assert stream_res.status_code == 200
        body = "".join(stream_res.iter_text())

    assert "event: message" in body
    assert "Test legal response." in body
    assert "event: state" in body
    assert "event: done" in body

    # 5. Session history persisted, deletable, and cleans up uploaded files on disk
    fetched = client.get(f"/api/sessions/{session_id}")
    assert fetched.status_code == 200
    assert len(fetched.json()["messages"]) == 2
    upload_dir = tmp_path / "data" / "uploads" / session_id
    assert upload_dir.exists()

    deleted = client.delete(f"/api/sessions/{session_id}")
    assert deleted.status_code == 200
    assert client.get(f"/api/sessions/{session_id}").status_code == 404
    assert not upload_dir.exists()


def test_web_ui_persists_conversations_across_server_restarts(tmp_path: Path) -> None:
    db_path = tmp_path / "sessions" / "web_sessions.db"

    # Server instance #1: create a session, update context, and send a message
    client1 = _make_test_client(session_db_path=db_path)
    created = client1.post(
        "/api/sessions",
        json={"persona": "law_firm", "language": "ro", "jurisdiction_profile": "ro_eu"},
    )
    assert created.status_code == 200
    session_id = created.json()["session_id"]

    patched = client1.patch(
        f"/api/sessions/{session_id}/context",
        json={"persona": "solo", "language": "ro"},
    )
    assert patched.status_code == 200

    with client1.stream(
        "POST",
        f"/api/sessions/{session_id}/chat",
        json={"message": "Verifică clauza penală din contractul de prestări servicii", "attachments": []},
    ) as stream_res:
        assert stream_res.status_code == 200
        body1 = "".join(stream_res.iter_text())
    assert "event: done" in body1

    # Server instance #2 (simulated restart pointing to the same SQLite DB)
    llm2 = _EchoLegalLlm(seen_texts=[])
    client2 = _make_test_client(session_db_path=db_path, llm=llm2)

    listed = client2.get("/api/sessions")
    assert listed.status_code == 200
    sessions = listed.json()["sessions"]
    assert len(sessions) == 1
    assert sessions[0]["session_id"] == session_id
    assert sessions[0]["message_count"] == 2
    assert sessions[0]["title"].startswith("Verifică clauza penală")

    reloaded = client2.get(f"/api/sessions/{session_id}")
    assert reloaded.status_code == 200
    reloaded_data = reloaded.json()
    assert reloaded_data["state"]["persona"] == "solo"
    assert reloaded_data["state"]["language"] == "ro"
    assert len(reloaded_data["messages"]) == 2
    assert reloaded_data["messages"][0]["role"] == "user"
    assert reloaded_data["messages"][1]["role"] == "assistant"

    # Follow-up turn on restarted server retains prior ADK conversation memory
    with client2.stream(
        "POST",
        f"/api/sessions/{session_id}/chat",
        json={"message": "Adaugă și analiza art. 1538 Cod Civil", "attachments": []},
    ) as stream_res2:
        assert stream_res2.status_code == 200
        body2 = "".join(stream_res2.iter_text())
    assert "event: done" in body2
    assert llm2.seen_texts
    flat_history = "\n".join(llm2.seen_texts[-1])
    assert "clauza penală" in flat_history
    assert "art. 1538 Cod Civil" in flat_history

    reloaded2 = client2.get(f"/api/sessions/{session_id}")
    assert reloaded2.status_code == 200
    assert len(reloaded2.json()["messages"]) == 4

    # Deleting persists across a third restart
    assert client2.delete(f"/api/sessions/{session_id}").status_code == 200
    client3 = _make_test_client(session_db_path=db_path)
    assert client3.get("/api/sessions").json()["sessions"] == []
    assert client3.get(f"/api/sessions/{session_id}").status_code == 404
