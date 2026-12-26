"""Unit tests for R2/R4 official-portal lookup, SSRF guardrails, and date parsing."""

from __future__ import annotations

from types import SimpleNamespace

import httpx
from google.adk.tools.google_search_agent_tool import GoogleSearchAgentTool

import legalr.tools.search as search_mod
from legalr.config import clear_settings_cache, get_settings
from legalr.tools.search import (
    create_live_legal_search_tool,
    fetch_official_legal_source,
    lookup_current_law,
)


def _install_mock_transport(monkeypatch, handler):
    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(
        search_mod,
        "_HTTP_CLIENT_FACTORY",
        lambda timeout: httpx.Client(
            transport=transport,
            timeout=timeout,
            follow_redirects=False,
        ),
    )


def test_fetch_legislatie_just_ro_parses_romanian_dates_and_amending_act(monkeypatch) -> None:
    html = """
    <html>
      <head><script>console.log("ignore me");</script><style>body{color:red}</style></head>
      <body>
        <h1>Codul Civil - Legea nr. 287/2009</h1>
        <p>Forma consolidată la data de 10.02.2024</p>
        <p>Ultima modificare: 15 ianuarie 2025</p>
        <p>Modificat de: Legea nr. 12/2025 privind digitalizarea</p>
        <div>Art. 1355 Răspunderea civilă contractuală.</div>
      </body>
    </html>
    """
    _install_mock_transport(
        monkeypatch,
        lambda req: httpx.Response(200, text=html, request=req),
    )
    ctx = SimpleNamespace(state={})
    res = fetch_official_legal_source("Codul Civil", tool_context=ctx)

    assert res["status"] == "ok"
    assert res["url"] == "https://legislatie.just.ro/Public/DetaliiDocument/109884"
    assert res["latest_modification_date"] == "2025-01-15"
    assert res["modification_date_status"] == "VERIFIED"
    assert res["amending_act"] == "Legea nr. 12/2025"
    assert "ignore me" not in res["excerpt"]
    assert "Art. 1355" in res["excerpt"]

    # State updates: grounded_sources + verified_law_registry with canonical and alias keys
    assert len(ctx.state["grounded_sources"]) == 1
    assert "2025-01-15" in ctx.state["grounded_sources"][0]
    reg = ctx.state["verified_law_registry"]
    assert reg["ro_codul_civil_287_2009"]["latest_modification_date"] == "2025-01-15"
    assert reg["codul civil"]["modification_date_status"] == "VERIFIED"
    assert reg["287/2009"]["url"] == res["url"]


def test_fetch_legislatie_just_ro_forma_consolidata_and_missing_marker(monkeypatch) -> None:
    html_consolidata = """
    <html><body>
      <div>Legea nr. 190/2018 — Forma consolidată la data de 03.03.2024</div>
      <div>Art. 4 Prelucrarea unui număr de identificare național.</div>
    </body></html>
    """
    _install_mock_transport(
        monkeypatch,
        lambda req: httpx.Response(200, text=html_consolidata, request=req),
    )
    res = fetch_official_legal_source("Legea 190/2018")
    assert res["status"] == "ok"
    assert res["latest_modification_date"] == "2024-03-03"
    assert res["modification_date_status"] == "VERIFIED"

    html_no_date = "<html><body><div>Text fără dată de modificare.</div></body></html>"
    _install_mock_transport(
        monkeypatch,
        lambda req: httpx.Response(200, text=html_no_date, request=req),
    )
    res_unverified = fetch_official_legal_source("Legea 190/2018")
    assert res_unverified["status"] == "ok"
    assert res_unverified["latest_modification_date"] is None
    assert res_unverified["modification_date_status"] == "UNVERIFIED"


def test_fetch_eur_lex_eli_meta_and_text_dates(monkeypatch) -> None:
    html_eli = """
    <html>
      <head>
        <meta property="eli:version_date" content="2024-07-15" />
        <meta name="DC.date" content="2016-04-27" />
      </head>
      <body>
        <p>Regulation (EU) 2016/679 (GDPR)</p>
        <p>Amended by Regulation (EU) 2024/1689</p>
      </body>
    </html>
    """
    _install_mock_transport(
        monkeypatch,
        lambda req: httpx.Response(200, text=html_eli, request=req),
    )
    ctx = SimpleNamespace(state={})
    res = fetch_official_legal_source("GDPR", tool_context=ctx)
    assert res["status"] == "ok"
    assert res["latest_modification_date"] == "2024-07-15"
    assert res["modification_date_status"] == "VERIFIED"
    assert res["amending_act"] == "Regulation (EU) 2024/1689"
    assert ctx.state["verified_law_registry"]["2016/679"]["latest_modification_date"] == "2024-07-15"

    html_text_dmy = """
    <html><body>
      <p>Commission Implementing Decision (EU) 2021/914</p>
      <p>Latest consolidated version: 20/05/2024</p>
    </body></html>
    """
    _install_mock_transport(
        monkeypatch,
        lambda req: httpx.Response(200, text=html_text_dmy, request=req),
    )
    res_scc = fetch_official_legal_source("2021/914")
    assert res_scc["status"] == "ok"
    assert res_scc["latest_modification_date"] == "2024-05-20"
    assert res_scc["modification_date_status"] == "VERIFIED"


def test_portal_root_url_guard_does_not_fetch_homepage(monkeypatch) -> None:
    called = False

    def fail_if_called(req):
        nonlocal called
        called = True
        return httpx.Response(200, text="<html>Ultima modificare: 01.01.2025</html>", request=req)

    _install_mock_transport(monkeypatch, fail_if_called)

    ctx = SimpleNamespace(state={})
    res_root = fetch_official_legal_source("https://legislatie.just.ro/", tool_context=ctx)
    assert called is False
    assert res_root["status"] == "ok"
    assert res_root["latest_modification_date"] is None
    assert res_root["modification_date_status"] == "UNVERIFIED"
    assert "Portal root URL" in res_root["modification_date_reason"]

    # Statute whose configured URL in ro_eu.yaml is portal root (e.g. Legea nr. 8/1996)
    res_statute = fetch_official_legal_source("Legea nr. 8/1996", tool_context=ctx)
    assert called is False
    assert res_statute["status"] == "ok"
    assert res_statute["latest_modification_date"] is None
    assert res_statute["modification_date_status"] == "UNVERIFIED"
    assert ctx.state["verified_law_registry"]["8/1996"]["modification_date_status"] == "UNVERIFIED"


def test_ssrf_allowlist_and_redirect_protection(monkeypatch) -> None:
    requested_hosts: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        requested_hosts.append(req.url.host)
        if req.url.path.endswith("/redir-evil"):
            return httpx.Response(
                302,
                headers={"Location": "https://evil.example.com/payload"},
                request=req,
            )
        if req.url.path.endswith("/redir-loop"):
            return httpx.Response(
                302,
                headers={"Location": "https://legislatie.just.ro/Public/redir-loop"},
                request=req,
            )
        if req.url.path.endswith("/redir-ok"):
            return httpx.Response(
                301,
                headers={"Location": "https://legislatie.just.ro/Public/DetaliiDocument/109884"},
                request=req,
            )
        return httpx.Response(
            200,
            text="<html><body>Ultima modificare: 01.04.2024</body></html>",
            request=req,
        )

    _install_mock_transport(monkeypatch, handler)

    bad_urls = [
        "http://legislatie.just.ro/Public/DetaliiDocument/109884",
        "https://evil.example.com/law",
        "https://127.0.0.1/admin",
        "https://169.254.169.254/latest/meta-data/",
        "https://10.0.0.1/internal",
        "https://[::1]/secret",
        "https://localhost/test",
    ]
    for url in bad_urls:
        res = fetch_official_legal_source(url)
        assert res["status"] == "unavailable", url
        assert res["modification_date_status"] == "UNVERIFIED", url

    assert requested_hosts == []

    # Redirect to non-allowlisted domain must be blocked without contacting evil.example.com
    redir_evil = fetch_official_legal_source("https://legislatie.just.ro/Public/redir-evil")
    assert redir_evil["status"] == "unavailable"
    assert redir_evil["modification_date_status"] == "UNVERIFIED"
    assert "evil.example.com" not in requested_hosts

    # Excessive redirect hops (> 3) must fail gracefully
    redir_loop = fetch_official_legal_source("https://legislatie.just.ro/Public/redir-loop")
    assert redir_loop["status"] == "unavailable"
    assert "redirect" in redir_loop["error"].lower()

    # Valid redirect within allowlisted host succeeds
    redir_ok = fetch_official_legal_source("https://legislatie.just.ro/Public/redir-ok")
    assert redir_ok["status"] == "ok"
    assert redir_ok["latest_modification_date"] == "2024-04-01"
    assert redir_ok["modification_date_status"] == "VERIFIED"


def test_offline_timeout_http_error_and_disabled_fetch_graceful_fallback(monkeypatch) -> None:
    def raise_connect_error(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("DNS lookup failed", request=req)

    _install_mock_transport(monkeypatch, raise_connect_error)
    res_conn = fetch_official_legal_source("Codul Civil")
    assert res_conn["status"] == "unavailable"
    assert res_conn["modification_date_status"] == "UNVERIFIED"
    assert res_conn["latest_modification_date"] is None

    def raise_timeout(req: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("Timed out", request=req)

    _install_mock_transport(monkeypatch, raise_timeout)
    res_timeout = fetch_official_legal_source("GDPR")
    assert res_timeout["status"] == "unavailable"
    assert res_timeout["modification_date_status"] == "UNVERIFIED"

    _install_mock_transport(
        monkeypatch,
        lambda req: httpx.Response(503, text="Service Unavailable", request=req),
    )
    res_503 = fetch_official_legal_source("Codul Muncii")
    assert res_503["status"] == "unavailable"
    assert res_503["modification_date_status"] == "UNVERIFIED"
    assert "503" in res_503["error"]

    # Disabled live fetch in settings
    clear_settings_cache()
    settings = get_settings()
    monkeypatch.setattr(settings.legal_lookup, "allow_live_fetch", False)
    res_disabled = fetch_official_legal_source("Codul Civil")
    assert res_disabled["status"] == "unavailable"
    assert res_disabled["modification_date_status"] == "UNVERIFIED"
    clear_settings_cache()


def test_lookup_current_law_and_live_search_tool(monkeypatch) -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        if "eur-lex.europa.eu" in req.url.host:
            return httpx.Response(
                200,
                text='<meta property="eli:version_date" content="2024-06-01"/>EU GDPR text',
                request=req,
            )
        return httpx.Response(
            200,
            text="<html><body>Ultima modificare: 05.05.2024</body></html>",
            request=req,
        )

    _install_mock_transport(monkeypatch, handler)
    ctx = SimpleNamespace(state={})
    res = lookup_current_law("GDPR", scope="eu", tool_context=ctx)

    assert res["status"] == "ok"
    assert res["verified_count"] >= 1
    assert "site:eur-lex.europa.eu" in res["scoped_search_query"]
    assert "verified_law_registry" in ctx.state
    assert ctx.state["verified_law_registry"]["gdpr"]["latest_modification_date"] == "2024-06-01"

    no_match = lookup_current_law("quantum space law treaty 2099", tool_context=ctx)
    assert no_match["status"] == "no_direct_statute_match"
    assert "site:legislatie.just.ro" in no_match["scoped_search_query"]

    search_tool = create_live_legal_search_tool("gemini-2.5-flash")
    assert isinstance(search_tool, GoogleSearchAgentTool)
    assert search_tool.name == "google_search_agent"


def test_xml_declared_xhtml_malformed_url_and_redirect_registry_regressions(monkeypatch) -> None:
    # Fix 5: XML-declaration-prefixed XHTML (e.g. EUR-Lex) preserves <meta> and <time>
    xhtml_with_decl = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<html xmlns="http://www.w3.org/1999/xhtml">'
        "<head>"
        '<meta property="eli:version_date" content="2024-09-12" />'
        "</head>"
        "<body><p>Directive (EU) 2022/2555 NIS2</p><time datetime=\"2024-09-12\">12 Sep 2024</time></body>"
        "</html>"
    )
    _install_mock_transport(
        monkeypatch,
        lambda req: httpx.Response(200, text=xhtml_with_decl, request=req),
    )
    ctx_xml = SimpleNamespace(state={})
    res_xml = fetch_official_legal_source("NIS2", tool_context=ctx_xml)
    assert res_xml["status"] == "ok"
    assert res_xml["latest_modification_date"] == "2024-09-12"
    assert res_xml["modification_date_status"] == "VERIFIED"

    # Also verify _FallbackTextExtractor extracts <meta> and <time> if lxml raises
    clean_text, meta_recs, time_vals = search_mod._html_to_clean_text_and_meta(xhtml_with_decl)
    assert any(m.get("property") == "eli:version_date" for m in meta_recs)
    assert "2024-09-12" in time_vals

    # Fix 6: Malformed URL with invalid IPv6 bracket / port never raises uncaught ValueError/InvalidURL
    res_malformed = fetch_official_legal_source("https://legislatie.just.ro:notaport/Public/1")
    assert res_malformed["status"] == "unavailable"
    assert res_malformed["modification_date_status"] == "UNVERIFIED"

    def raise_invalid_url(req: httpx.Request) -> httpx.Response:
        raise httpx.InvalidURL("Invalid URL encountered")

    _install_mock_transport(monkeypatch, raise_invalid_url)
    res_invalid_url = fetch_official_legal_source("Codul Civil")
    assert res_invalid_url["status"] == "unavailable"
    assert res_invalid_url["modification_date_status"] == "UNVERIFIED"

    # Fix 7: Redirect error branches update verified_law_registry when tool_context is provided
    def redir_handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            302,
            headers={"Location": "https://evil.example.com/blocked"},
            request=req,
        )

    _install_mock_transport(monkeypatch, redir_handler)
    ctx_redir = SimpleNamespace(state={})
    res_redir = fetch_official_legal_source("Codul Civil", tool_context=ctx_redir)
    assert res_redir["status"] == "unavailable"
    assert "verified_law_registry" in ctx_redir.state
    assert ctx_redir.state["verified_law_registry"]["cod civil"]["modification_date_status"] == "UNVERIFIED"

