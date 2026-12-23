"""Authoritative EU/RO legal lookup, SSRF-safe portal fetcher, and grounding-ledger tools."""

from __future__ import annotations

import ipaddress
import re
import unicodedata
from collections.abc import Callable, MutableMapping
from datetime import UTC, date, datetime
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx
from google.adk.models.base_llm import BaseLlm
from google.adk.tools import ToolContext
from google.adk.tools.base_tool import BaseTool
from google.adk.tools.google_search_agent_tool import (
    GoogleSearchAgentTool,
    create_google_search_agent,
)
from lxml import html as lxml_html

from legalr.config import JurisdictionProfile, StatuteRef, get_settings, load_jurisdiction_profile

# Optional test-injection hook for HTTP transport/mocking without polluting ADK tool schemas.
_HTTP_CLIENT_FACTORY: Callable[[float], httpx.Client] | None = None

_MAX_REDIRECT_HOPS = 3
_MAX_EXCERPT_CHARS = 4000

_RO_MONTHS: dict[str, int] = {
    "ianuarie": 1,
    "ian": 1,
    "februarie": 2,
    "feb": 2,
    "martie": 3,
    "mar": 3,
    "aprilie": 4,
    "apr": 4,
    "mai": 5,
    "iunie": 6,
    "iun": 6,
    "iulie": 7,
    "iul": 7,
    "august": 8,
    "aug": 8,
    "septembrie": 9,
    "sept": 9,
    "sep": 9,
    "octombrie": 10,
    "oct": 10,
    "noiembrie": 11,
    "nov": 11,
    "decembrie": 12,
    "dec": 12,
}

_EN_MONTHS: dict[str, int] = {
    "january": 1,
    "jan": 1,
    "february": 2,
    "feb": 2,
    "march": 3,
    "mar": 3,
    "april": 4,
    "apr": 4,
    "may": 5,
    "june": 6,
    "jun": 6,
    "july": 7,
    "jul": 7,
    "august": 8,
    "aug": 8,
    "september": 9,
    "sept": 9,
    "sep": 9,
    "october": 10,
    "oct": 10,
    "november": 11,
    "nov": 11,
    "december": 12,
    "dec": 12,
}

_ALL_MONTHS: dict[str, int] = {**_RO_MONTHS, **_EN_MONTHS}

_ISO_DATE_RE = re.compile(r"\b((?:19|20)\d{2})-(0?[1-9]|1[0-2])-(0?[1-9]|[12]\d|3[01])\b")
_DMY_NUM_RE = re.compile(r"\b(0?[1-9]|[12]\d|3[01])[./-](0?[1-9]|1[0-2])[./-]((?:19|20)\d{2})\b")
_DMY_TEXT_RE = re.compile(
    r"\b(0?[1-9]|[12]\d|3[01])\s+([a-zA-ZăâîșțĂÂÎȘȚşţ]+)\.?\s+((?:19|20)\d{2})\b",
    re.IGNORECASE,
)

_AMENDING_ACT_RE = re.compile(
    r"(?:Legea|O\.?U\.?G\.?|OUG|H\.?G\.?|HG|Regulation\s*\((?:EU|UE)\)|"
    r"Regulamentul\s*\((?:EU|UE)\)|Directive\s*\((?:EU|UE)\)|Directiva\s*\((?:EU|UE)\))"
    r"\s*(?:nr\.?\s*)?\d+/\d{4}|(?:20\d{2}/\d+)",
    re.IGNORECASE,
)


class _FallbackTextExtractor(HTMLParser):
    """Stdlib fallback HTML-to-text extractor when lxml.html fails."""

    def __init__(self) -> None:
        super().__init__()
        self._skip_depth = 0
        self._in_time = False
        self._time_chunks: list[str] = []
        self._chunks: list[str] = []
        self.meta_records: list[dict[str, str]] = []
        self.time_values: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag_low = tag.lower()
        if tag_low in {"script", "style", "noscript"}:
            self._skip_depth += 1
        elif tag_low == "meta":
            parsed_attrs = {k.lower(): (v or "").strip() for k, v in attrs if k}
            if parsed_attrs:
                self.meta_records.append(parsed_attrs)
        elif tag_low == "time":
            self._in_time = True
            self._time_chunks = []
            for k, v in attrs:
                if k and k.lower() == "datetime" and v and v.strip():
                    self.time_values.append(v.strip())

    def handle_endtag(self, tag: str) -> None:
        tag_low = tag.lower()
        if tag_low in {"script", "style", "noscript"} and self._skip_depth > 0:
            self._skip_depth -= 1
        elif tag_low == "time" and self._in_time:
            txt = " ".join(self._time_chunks).strip()
            if txt:
                self.time_values.append(txt)
            self._in_time = False
            self._time_chunks = []

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0 and data.strip():
            stripped = data.strip()
            self._chunks.append(stripped)
            if self._in_time:
                self._time_chunks.append(stripped)

    def get_text(self) -> str:
        return re.sub(r"\s+", " ", " ".join(self._chunks)).strip()


def _strip_diacritics(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch))


def _normalize_date_candidate(raw: str) -> str | None:
    """Convert earliest ISO, DD.MM.YYYY, DD/MM/YYYY, or Romanian/English month date to YYYY-MM-DD."""
    if not raw:
        return None
    cleaned = re.sub(r"\s+", " ", raw.strip())
    found = _extract_all_dates_with_positions(cleaned)
    return found[0][1] if found else None


def _extract_all_dates_with_positions(text: str) -> list[tuple[int, str]]:
    """Find all valid normalized YYYY-MM-DD dates in text ordered by appearance."""
    found: list[tuple[int, str]] = []

    for m in _ISO_DATE_RE.finditer(text):
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        try:
            found.append((m.start(), date(y, mo, d).isoformat()))
        except ValueError:
            pass

    for m in _DMY_NUM_RE.finditer(text):
        d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        try:
            found.append((m.start(), date(y, mo, d).isoformat()))
        except ValueError:
            pass

    for m in _DMY_TEXT_RE.finditer(text):
        d = int(m.group(1))
        month_tok = _strip_diacritics(m.group(2).lower().rstrip("."))
        y = int(m.group(3))
        mo = _ALL_MONTHS.get(month_tok)
        if mo is not None:
            try:
                found.append((m.start(), date(y, mo, d).isoformat()))
            except ValueError:
                pass

    found.sort(key=lambda item: item[0])
    return found


def _is_ip_literal(hostname: str) -> bool:
    """Detect IPv4/IPv6/numeric IP literals to block SSRF IP bypasses."""
    host = hostname.strip().strip("[]")
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        pass
    # Reject bare integer / hex / octal IP representations like 2130706433 or 0x7f000001
    if re.fullmatch(r"(?:0x[0-9a-f]+|0[0-7]+|\d+)", host, re.IGNORECASE):
        return True
    return False


def _is_allowed_official_url(url: str, profile: JurisdictionProfile) -> tuple[bool, str]:
    """Validate URL against strict HTTPS-only, non-IP, and authoritative domain allowlist."""
    if not url or not isinstance(url, str):
        return False, "URL is empty."
    try:
        parsed = urlparse(url.strip())
        hostname = (parsed.hostname or "").lower().rstrip(".")
        port = parsed.port
    except ValueError:
        return False, "Malformed URL."

    if parsed.scheme.lower() != "https":
        return False, f"Disallowed URL scheme '{parsed.scheme}'; only https:// is allowed."
    if parsed.username or parsed.password:
        return False, "Credentials in URL are not allowed."

    if not hostname:
        return False, "URL is missing a valid hostname."
    if _is_ip_literal(hostname):
        return False, f"IP literal host '{hostname}' is blocked by SSRF policy."
    if hostname in {"localhost", "localhost.localdomain"} or hostname.endswith(
        (".local", ".internal")
    ):
        return False, f"Local/internal host '{hostname}' is blocked by SSRF policy."

    if port is not None and port != 443:
        return False, f"Non-standard port {port} is blocked; only standard HTTPS port 443 is allowed."

    for allowed in profile.all_domains():
        dom = allowed.lower().strip().rstrip(".")
        if hostname == dom or hostname.endswith(f".{dom}"):
            return True, ""

    return False, (
        f"Host '{hostname}' is not in authoritative domains for '{profile.jurisdiction_id}'."
    )


def _is_portal_root_url(url: str) -> bool:
    """Return True if URL points to a portal homepage without a specific statute path/ID."""
    try:
        parsed = urlparse(url.strip())
    except ValueError:
        return False
    path = (parsed.path or "").strip()
    return path in {"", "/"} and not parsed.query


def _create_http_client(timeout_seconds: float) -> httpx.Client:
    if _HTTP_CLIENT_FACTORY is not None:
        return _HTTP_CLIENT_FACTORY(timeout_seconds)
    return httpx.Client(
        timeout=timeout_seconds,
        follow_redirects=False,
        headers={
            "User-Agent": "LegalR-VerificationClient/0.1 (+https://legislatie.just.ro)",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        },
    )


def _html_to_clean_text_and_meta(raw_html: str) -> tuple[str, list[dict[str, str]], list[str]]:
    """Extract clean visible text, <meta> attributes, and <time datetime> values from HTML."""
    meta_records: list[dict[str, str]] = []
    time_values: list[str] = []
    if not raw_html or not raw_html.strip():
        return "", meta_records, time_values

    try:
        doc = lxml_html.fromstring(
            raw_html.encode("utf-8"),
            parser=lxml_html.HTMLParser(encoding="utf-8"),
        )
        for el in doc.xpath(".//meta"):
            attrs = {k.lower(): (v or "").strip() for k, v in el.attrib.items()}
            if attrs:
                meta_records.append(attrs)
        for el in doc.xpath(".//time"):
            dt = (el.attrib.get("datetime") or "").strip()
            if dt:
                time_values.append(dt)
            txt = (el.text_content() or "").strip()
            if txt:
                time_values.append(txt)

        # Strip non-content elements before text extraction
        for bad in doc.xpath(".//script | .//style | .//noscript"):
            parent = bad.getparent()
            if parent is not None:
                parent.remove(bad)

        raw_text = doc.text_content() or ""
        clean_text = re.sub(r"\s+", " ", raw_text).strip()
        return clean_text, meta_records, time_values
    except Exception:
        parser = _FallbackTextExtractor()
        parser.feed(raw_html)
        return parser.get_text(), parser.meta_records, parser.time_values


def _extract_legislatie_just_ro_date(clean_text: str) -> tuple[str | None, str, str]:
    """Parse Romanian consolidation and modification markers from legislatie.just.ro text."""
    norm_text = _strip_diacritics(clean_text)

    marker_specs: list[tuple[str, re.Pattern[str], bool]] = [
        (
            "Ultima modificare",
            re.compile(r"ultima\s+modificare\s*[:\-–]?\s*([^\n;|]{1,120})", re.IGNORECASE),
            True,
        ),
        (
            "Forma consolidată",
            re.compile(
                r"forma\s+consolidat[aă]\s*(?:la\s+data\s+de)?\s*[:\-–]?\s*([^\n;|]{1,120})",
                re.IGNORECASE,
            ),
            False,
        ),
        (
            "Modificat de",
            re.compile(
                r"(?:modificat[aă]?\s+(?:de|prin)|act\s+modificator)\s*[:\-–]?\s*([^\n;|]{1,160})",
                re.IGNORECASE,
            ),
            True,
        ),
        (
            "Data republicării",
            re.compile(
                r"(?:data\s+republic[aă]rii|republicat[aă]?\s+(?:in|în)?)\s*[:\-–]?\s*([^\n;|]{1,120})",
                re.IGNORECASE,
            ),
            False,
        ),
        (
            "Publicat în M.Of.",
            re.compile(
                r"publicat[aă]?\s+(?:in|în)\s+m\.?\s*of\.?[^\n;|]{0,60}([^\n;|]{1,100})",
                re.IGNORECASE,
            ),
            False,
        ),
    ]

    amending_act = ""
    amend_act_pattern = re.compile(
        r"(?:modificat[aă]?\s+(?:de|prin)|act\s+modificator)\s*[:\-–]?\s*([^\n;|]{1,160})",
        re.IGNORECASE,
    )
    for m_act in amend_act_pattern.finditer(norm_text):
        act_m = _AMENDING_ACT_RE.search(m_act.group(1))
        if act_m:
            amending_act = act_m.group(0).strip()
            break

    # Search amendment/consolidation markers in priority order; for repeating markers take latest date
    for label, pattern, collect_latest in marker_specs:
        candidates: list[tuple[str, str]] = []
        for match in pattern.finditer(norm_text):
            snippet = match.group(0)
            iso = _normalize_date_candidate(match.group(1)) or _normalize_date_candidate(snippet)
            act_match = _AMENDING_ACT_RE.search(match.group(1))
            found_act = act_match.group(0).strip() if act_match else ""
            if found_act and not amending_act:
                amending_act = found_act
            if iso:
                candidates.append((iso, found_act))
        if candidates:
            if collect_latest:
                best_iso, best_act = max(candidates, key=lambda item: item[0])
            else:
                best_iso, best_act = candidates[0]
            return best_iso, label, best_act or amending_act

    return None, "", amending_act


def _extract_eur_lex_date(
    clean_text: str,
    meta_records: list[dict[str, str]],
) -> tuple[str | None, str, str]:
    """Parse ELI/Dublin Core metadata and text markers from eur-lex.europa.eu pages."""
    norm_text = _strip_diacritics(clean_text)
    amending_act = ""
    amend_re = re.compile(r"amended\s+by\s*[:\-–]?\s*([^\n;|]{1,160})", re.IGNORECASE)
    for m_am in amend_re.finditer(norm_text):
        act_m = _AMENDING_ACT_RE.search(m_am.group(1))
        if act_m:
            amending_act = act_m.group(0).strip()
            break

    meta_priority = (
        ("eli:version_date", "eli:version_date"),
        ("dcterms.modified", "DCTERMS.modified"),
        ("eli:date_document", "eli:date_document"),
        ("dc.date", "DC.date"),
        ("version_date", "version_date"),
        ("date_document", "date_document"),
    )

    for key_lower, display_label in meta_priority:
        for attrs in meta_records:
            attr_name = (attrs.get("name") or attrs.get("property") or "").lower()
            if attr_name == key_lower or attr_name.endswith(f":{key_lower}"):
                iso = _normalize_date_candidate(attrs.get("content", ""))
                if iso:
                    return iso, display_label, amending_act

    text_markers: list[tuple[str, re.Pattern[str], bool]] = [
        (
            "Latest consolidated version",
            re.compile(
                r"(?:latest\s+consolidated\s+version|date\s+of\s+latest\s+consolidation)\s*[:\-–]?\s*([^\n;|]{1,120})",
                re.IGNORECASE,
            ),
            True,
        ),
        (
            "Amended by",
            re.compile(r"amended\s+by\s*[:\-–]?\s*([^\n;|]{1,160})", re.IGNORECASE),
            True,
        ),
        (
            "Date of document",
            re.compile(r"date\s+of\s+document\s*[:\-–]?\s*([^\n;|]{1,120})", re.IGNORECASE),
            False,
        ),
        (
            "In force",
            re.compile(r"in\s+force\s*[:\-–]?\s*(?:since\s*)?([^\n;|]{1,120})", re.IGNORECASE),
            False,
        ),
    ]

    for label, pattern, collect_latest in text_markers:
        candidates: list[tuple[str, str]] = []
        for m in pattern.finditer(norm_text):
            snippet = m.group(1)
            iso = _normalize_date_candidate(snippet)
            act_m = _AMENDING_ACT_RE.search(snippet)
            act_str = act_m.group(0).strip() if act_m else ""
            if act_str and not amending_act:
                amending_act = act_str
            if iso:
                candidates.append((iso, act_str))
        if candidates:
            if collect_latest:
                best_iso, best_act = max(candidates, key=lambda item: item[0])
            else:
                best_iso, best_act = candidates[0]
            return best_iso, label, best_act or amending_act

    return None, "", amending_act


def _extract_other_official_portal_date(
    clean_text: str,
    meta_records: list[dict[str, str]],
    time_values: list[str],
) -> tuple[str | None, str, str]:
    """Extract publication/decision/update dates from CURIA, ANSPDCP, EDPB, ICCJ, CCR, portal.just.ro."""
    for key_lower in ("article:modified_time", "dcterms.modified", "dc.date", "last-modified", "date"):
        for attrs in meta_records:
            attr_name = (attrs.get("name") or attrs.get("property") or "").lower()
            if attr_name == key_lower:
                iso = _normalize_date_candidate(attrs.get("content", ""))
                if iso:
                    return iso, f"meta:{key_lower}", ""

    norm_text = _strip_diacritics(clean_text)
    label_patterns: list[tuple[str, re.Pattern[str]]] = [
        (
            "Updated / Actualizat",
            re.compile(r"(?:actualizat\s+la|last\s+updated|updated\s+on)\s*[:\-–]?\s*([^\n;|]{1,80})", re.IGNORECASE),
        ),
        (
            "Date of judgment / Data deciziei",
            re.compile(r"(?:date\s+of\s+judgment|data\s+deciziei|pronuntat[aă]\s+la)\s*[:\-–]?\s*([^\n;|]{1,80})", re.IGNORECASE),
        ),
        (
            "Published / Publicat",
            re.compile(r"(?:publicat\s+la|published\s+on|publication\s+date)\s*[:\-–]?\s*([^\n;|]{1,80})", re.IGNORECASE),
        ),
    ]
    for label, pattern in label_patterns:
        for m in pattern.finditer(norm_text):
            iso = _normalize_date_candidate(m.group(1))
            if iso:
                return iso, label, ""

    for tv in time_values:
        iso = _normalize_date_candidate(tv)
        if iso:
            return iso, "<time>", ""

    return None, "", ""


def _extract_modification_date_for_host(
    hostname: str,
    clean_text: str,
    meta_records: list[dict[str, str]],
    time_values: list[str],
) -> tuple[str | None, str, str]:
    host = hostname.lower().rstrip(".")
    if host == "legislatie.just.ro" or host.endswith(".legislatie.just.ro"):
        return _extract_legislatie_just_ro_date(clean_text)
    if host == "eur-lex.europa.eu" or host.endswith(".eur-lex.europa.eu"):
        return _extract_eur_lex_date(clean_text, meta_records)
    return _extract_other_official_portal_date(clean_text, meta_records, time_values)


def _build_registry_keys(citation: str, statute_id: str, url: str) -> list[str]:
    """Generate canonical and normalized alias keys for verified_law_registry lookups."""
    keys: list[str] = []
    cit = citation.strip()
    if cit:
        keys.append(cit)
        keys.append(cit.lower())
    if statute_id.strip():
        keys.append(statute_id.strip())
        keys.append(statute_id.strip().lower())
    if url.strip() and not _is_portal_root_url(url):
        keys.append(url.strip())

    cit_low = cit.lower()
    # Add short statute numbers like 287/2009 or 2016/679
    for num_tok in re.findall(r"\b(?:\d{4}/\d+|\d+/\d{4})\b", cit_low):
        keys.append(num_tok)
    # Add Romanian law phrases like "legea nr. 287/2009", "oug nr. 25/2019", "o.u.g. nr. 25/2019"
    for law_m in re.finditer(
        r"(?<!\w)(legea|o\.?u\.?g\.?|h\.?g\.?)\s*(?:nr\.?\s*)?(\d+/\d{4})\b",
        cit_low,
    ):
        raw_kind, num = law_m.group(1), law_m.group(2)
        norm_kind = raw_kind.replace(".", "")
        keys.append(f"{norm_kind} nr. {num}")
        keys.append(f"{norm_kind} {num}")
        if norm_kind == "oug":
            keys.append(f"o.u.g. nr. {num}")
            keys.append(f"o.u.g. {num}")
        elif norm_kind == "hg":
            keys.append(f"h.g. nr. {num}")
            keys.append(f"h.g. {num}")

    cit_nodiac = _strip_diacritics(cit_low)
    alias_triggers: dict[str, tuple[str, ...]] = {
        "codul civil": ("codul civil", "codului civil", "cod civil"),
        "codul muncii": ("codul muncii", "codului muncii", "cod muncii"),
        "codul de procedura civila": (
            "codul de procedură civilă",
            "codul de procedura civila",
            "codului de procedura civila",
            "cod de procedura civila",
            "cod procedura civila",
        ),
        "gdpr": ("gdpr",),
        "eu ai act": ("eu ai act",),
        "nis2": ("nis2",),
        "dora": ("dora",),
        "eu sccs 2021/914": ("eu sccs 2021/914",),
    }
    for trigger, aliases in alias_triggers.items():
        if trigger in cit_nodiac:
            keys.extend(aliases)

    return list(dict.fromkeys(k for k in keys if k))


def _update_verified_law_registry(
    state: MutableMapping[str, Any],
    entry: dict[str, Any],
) -> None:
    """Record or upgrade a statute verification entry in state['verified_law_registry']."""
    registry = dict(state.get("verified_law_registry", {}))
    keys = _build_registry_keys(
        citation=str(entry.get("citation", "")),
        statute_id=str(entry.get("statute_id", "")),
        url=str(entry.get("url", "")),
    )
    new_verified = str(entry.get("modification_date_status", "")).upper() == "VERIFIED"

    for key in keys:
        existing = registry.get(key)
        if existing and str(existing.get("modification_date_status", "")).upper() == "VERIFIED":
            if not new_verified and existing.get("url") == entry.get("url"):
                continue
        registry[key] = dict(entry)

    state["verified_law_registry"] = registry


def _append_grounded_source_entry(state: MutableMapping[str, Any], entry: str) -> None:
    sources = list(state.get("grounded_sources", []))
    if entry not in sources:
        sources.append(entry)
    state["grounded_sources"] = sources


def _match_statutes(
    query: str,
    profile: JurisdictionProfile,
    scope: str = "all",
) -> list[StatuteRef]:
    """Match a statute ID, citation, or legal topic against JurisdictionProfile.core_statutes."""
    q_norm = _strip_diacritics(query.strip().lower())
    if not q_norm:
        return []

    normalized_scope = scope.strip().lower()
    if normalized_scope in {"ro", "romania"}:
        candidates = list(profile.core_statutes.get("romania", []))
    elif normalized_scope == "eu":
        candidates = list(profile.core_statutes.get("eu", []))
    else:
        candidates = [
            s for group in profile.core_statutes.values() for s in group
        ]

    # 1. Exact statute_id match
    for statute in candidates:
        if statute.statute_id and statute.statute_id.lower() == q_norm:
            return [statute]

    # 2. Exact number token match (e.g., 287/2009, 2016/679, 2021/914)
    q_nums = re.findall(r"\b(?:\d{4}/\d+|\d+/\d{4})\b", q_norm)
    scored: list[tuple[int, StatuteRef]] = []
    q_tokens = [tok for tok in re.findall(r"[a-z0-9/]+", q_norm) if len(tok) >= 3]

    for statute in candidates:
        name_norm = _strip_diacritics(statute.name.lower())
        scope_norm = _strip_diacritics(statute.scope.lower())
        sid_norm = statute.statute_id.lower()
        score = 0

        if q_norm in name_norm or name_norm in q_norm:
            score += 100
        if q_norm in sid_norm:
            score += 90

        for num in q_nums:
            if re.search(rf"(?<!\d){re.escape(num)}(?!\d)", name_norm):
                score += 80

        for tok in q_tokens:
            if tok in name_norm:
                score += 15
            elif tok in scope_norm:
                score += 5

        if score > 0:
            scored.append((score, statute))

    scored.sort(key=lambda item: item[0], reverse=True)
    return [item[1] for item in scored]


def build_authoritative_search_query(
    topic: str,
    jurisdiction_id: str = "ro_eu",
    scope: str = "all",
) -> dict[str, Any]:
    """Deterministically construct a site-scoped search query for official RO/EU legal portals.

    Args:
        topic: Legal question or statute keywords.
        jurisdiction_id: Jurisdiction profile ID (default `ro_eu`).
        scope: `all`, `romania`, or `eu`.

    Returns:
        Dict with the scoped search query string and allowed domains.
    """
    profile = load_jurisdiction_profile(jurisdiction_id)
    normalized_scope = scope.strip().lower()

    if normalized_scope in {"ro", "romania"}:
        domains = profile.authoritative_domains.get("romania", [])
    elif normalized_scope == "eu":
        domains = profile.authoritative_domains.get("eu", [])
    else:
        domains = profile.all_domains()

    site_clause = " OR ".join(f"site:{d}" for d in domains)
    scoped_query = f"({site_clause}) {topic.strip()}" if site_clause else topic.strip()

    return {
        "status": "ok",
        "scope": normalized_scope,
        "domains": domains,
        "scoped_query": scoped_query,
    }


def record_grounded_source(
    source_title: str,
    source_url: str,
    excerpt: str,
    tool_context: ToolContext | None = None,
) -> dict[str, Any]:
    """Record a retrieved statutory or case-law source in session state for citation verification.

    Args:
        source_title: Official title (e.g., `Art. 1355 Codul Civil`).
        source_url: Authoritative URL (e.g., `https://legislatie.just.ro/...`).
        excerpt: Verified snippet or summary retrieved from the source.

    Returns:
        Confirmation with total grounded source count.
    """
    entry = f"{source_title} ({source_url}): {excerpt}"
    count = 1
    if tool_context is not None:
        sources = list(tool_context.state.get("grounded_sources", []))
        sources.append(entry)
        tool_context.state["grounded_sources"] = sources
        count = len(sources)
    return {"status": "ok", "recorded": source_title, "total_grounded_sources": count}


def fetch_official_legal_source(
    url_or_statute: str,
    jurisdiction_id: str = "ro_eu",
    tool_context: ToolContext | None = None,
) -> dict[str, Any]:
    """Fetch and parse an official EU/RO legal portal document and extract its latest modification date.

    Enforces strict SSRF domain allowlisting, manual redirect validation (max 3 hops), and a
    portal-root guard so homepage URLs without a statute document path return `UNVERIFIED`.

    Args:
        url_or_statute: Allowlisted official `https://` URL, statute ID, or statute name (e.g. `Codul Civil`).
        jurisdiction_id: Jurisdiction profile ID (default `ro_eu`).

    Returns:
        Structured dictionary with `status`, `url`, `citation`, `latest_modification_date`,
        `modification_date_status` (`VERIFIED` or `UNVERIFIED`), `modification_date_reason`,
        `amending_act`, `excerpt`, and `error`.
    """
    profile = load_jurisdiction_profile(jurisdiction_id)
    settings = get_settings()
    raw_input = url_or_statute.strip()

    canonical_name = raw_input
    statute_id = ""
    resolved_url = ""

    if raw_input.lower().startswith(("http://", "https://")):
        resolved_url = raw_input
        # Match against known statutes if non-root URL matches
        for group in profile.core_statutes.values():
            for st in group:
                if st.url.rstrip("/") == resolved_url.rstrip("/") and not _is_portal_root_url(st.url):
                    canonical_name = st.name
                    statute_id = st.statute_id
                    break
    else:
        matched = _match_statutes(raw_input, profile, scope="all")
        if not matched:
            reason = (
                f"No matching official statute URL found in jurisdiction '{jurisdiction_id}' "
                f"for '{raw_input}'."
            )
            return {
                "status": "unavailable",
                "url": "",
                "citation": raw_input,
                "statute_id": "",
                "latest_modification_date": None,
                "modification_date_status": "UNVERIFIED",
                "modification_date_reason": reason,
                "amending_act": "",
                "excerpt": "",
                "error": reason,
            }
        st = matched[0]
        resolved_url = st.url
        canonical_name = st.name
        statute_id = st.statute_id

    allowed, ssrf_reason = _is_allowed_official_url(resolved_url, profile)
    if not allowed:
        return {
            "status": "unavailable",
            "url": resolved_url,
            "citation": canonical_name,
            "statute_id": statute_id,
            "latest_modification_date": None,
            "modification_date_status": "UNVERIFIED",
            "modification_date_reason": f"Blocked by SSRF domain allowlist: {ssrf_reason}",
            "amending_act": "",
            "excerpt": "",
            "error": ssrf_reason,
        }

    if _is_portal_root_url(resolved_url):
        reason = (
            "Portal root URL lacks a specific statute document path/ID; "
            "cannot confirm statute modification date."
        )
        result = {
            "status": "ok",
            "url": resolved_url,
            "citation": canonical_name,
            "statute_id": statute_id,
            "latest_modification_date": None,
            "modification_date_status": "UNVERIFIED",
            "modification_date_reason": reason,
            "amending_act": "",
            "excerpt": "",
            "error": "",
        }
        if tool_context is not None:
            _update_verified_law_registry(
                tool_context.state,
                {
                    "citation": canonical_name,
                    "statute_id": statute_id,
                    "url": resolved_url,
                    "latest_modification_date": None,
                    "modification_date_status": "UNVERIFIED",
                    "modification_date_reason": reason,
                    "amending_act": "",
                    "retrieved_at": datetime.now(UTC).isoformat(),
                },
            )
        return result

    if not settings.legal_lookup.enabled or not settings.legal_lookup.allow_live_fetch:
        reason = (
            "Live official-portal HTTP fetching is disabled in runtime configuration "
            "(legal_lookup.enabled / allow_live_fetch)."
        )
        if tool_context is not None:
            _update_verified_law_registry(
                tool_context.state,
                {
                    "citation": canonical_name,
                    "statute_id": statute_id,
                    "url": resolved_url,
                    "latest_modification_date": None,
                    "modification_date_status": "UNVERIFIED",
                    "modification_date_reason": reason,
                    "amending_act": "",
                    "retrieved_at": datetime.now(UTC).isoformat(),
                },
            )
        return {
            "status": "unavailable",
            "url": resolved_url,
            "citation": canonical_name,
            "statute_id": statute_id,
            "latest_modification_date": None,
            "modification_date_status": "UNVERIFIED",
            "modification_date_reason": reason,
            "amending_act": "",
            "excerpt": "",
            "error": reason,
        }

    current_url = resolved_url
    response: httpx.Response | None = None
    try:
        with _create_http_client(settings.legal_lookup.timeout_seconds) as client:
            for _hop in range(_MAX_REDIRECT_HOPS + 1):
                resp = client.get(current_url)
                if resp.status_code in {301, 302, 303, 307, 308}:
                    location = resp.headers.get("location", "").strip()
                    if not location:
                        err = f"Redirect response HTTP {resp.status_code} missing Location header."
                        if tool_context is not None:
                            _update_verified_law_registry(
                                tool_context.state,
                                {
                                    "citation": canonical_name,
                                    "statute_id": statute_id,
                                    "url": current_url,
                                    "latest_modification_date": None,
                                    "modification_date_status": "UNVERIFIED",
                                    "modification_date_reason": err,
                                    "amending_act": "",
                                    "retrieved_at": datetime.now(UTC).isoformat(),
                                },
                            )
                        return {
                            "status": "unavailable",
                            "url": current_url,
                            "citation": canonical_name,
                            "statute_id": statute_id,
                            "latest_modification_date": None,
                            "modification_date_status": "UNVERIFIED",
                            "modification_date_reason": err,
                            "amending_act": "",
                            "excerpt": "",
                            "error": err,
                        }
                    next_url = urljoin(current_url, location)
                    redir_ok, redir_reason = _is_allowed_official_url(next_url, profile)
                    if not redir_ok:
                        reason = f"Redirect blocked by SSRF allowlist: {redir_reason}"
                        if tool_context is not None:
                            _update_verified_law_registry(
                                tool_context.state,
                                {
                                    "citation": canonical_name,
                                    "statute_id": statute_id,
                                    "url": next_url,
                                    "latest_modification_date": None,
                                    "modification_date_status": "UNVERIFIED",
                                    "modification_date_reason": reason,
                                    "amending_act": "",
                                    "retrieved_at": datetime.now(UTC).isoformat(),
                                },
                            )
                        return {
                            "status": "unavailable",
                            "url": next_url,
                            "citation": canonical_name,
                            "statute_id": statute_id,
                            "latest_modification_date": None,
                            "modification_date_status": "UNVERIFIED",
                            "modification_date_reason": reason,
                            "amending_act": "",
                            "excerpt": "",
                            "error": reason,
                        }
                    if _is_portal_root_url(next_url):
                        reason = (
                            "Portal root URL lacks a specific statute document path/ID; "
                            "cannot confirm statute modification date."
                        )
                        if tool_context is not None:
                            _update_verified_law_registry(
                                tool_context.state,
                                {
                                    "citation": canonical_name,
                                    "statute_id": statute_id,
                                    "url": next_url,
                                    "latest_modification_date": None,
                                    "modification_date_status": "UNVERIFIED",
                                    "modification_date_reason": reason,
                                    "amending_act": "",
                                    "retrieved_at": datetime.now(UTC).isoformat(),
                                },
                            )
                        return {
                            "status": "ok",
                            "url": next_url,
                            "citation": canonical_name,
                            "statute_id": statute_id,
                            "latest_modification_date": None,
                            "modification_date_status": "UNVERIFIED",
                            "modification_date_reason": reason,
                            "amending_act": "",
                            "excerpt": "",
                            "error": "",
                        }
                    current_url = next_url
                    continue
                response = resp
                break
            else:
                err = f"Exceeded maximum redirect limit ({_MAX_REDIRECT_HOPS} hops)."
                if tool_context is not None:
                    _update_verified_law_registry(
                        tool_context.state,
                        {
                            "citation": canonical_name,
                            "statute_id": statute_id,
                            "url": current_url,
                            "latest_modification_date": None,
                            "modification_date_status": "UNVERIFIED",
                            "modification_date_reason": err,
                            "amending_act": "",
                            "retrieved_at": datetime.now(UTC).isoformat(),
                        },
                    )
                return {
                    "status": "unavailable",
                    "url": current_url,
                    "citation": canonical_name,
                    "statute_id": statute_id,
                    "latest_modification_date": None,
                    "modification_date_status": "UNVERIFIED",
                    "modification_date_reason": err,
                    "amending_act": "",
                    "excerpt": "",
                    "error": err,
                }
    except (httpx.HTTPError, httpx.InvalidURL, OSError, ValueError) as exc:
        err = f"Official portal fetch failed ({type(exc).__name__}): {exc}"
        if tool_context is not None:
            _update_verified_law_registry(
                tool_context.state,
                {
                    "citation": canonical_name,
                    "statute_id": statute_id,
                    "url": current_url,
                    "latest_modification_date": None,
                    "modification_date_status": "UNVERIFIED",
                    "modification_date_reason": err,
                    "amending_act": "",
                    "retrieved_at": datetime.now(UTC).isoformat(),
                },
            )
        return {
            "status": "unavailable",
            "url": current_url,
            "citation": canonical_name,
            "statute_id": statute_id,
            "latest_modification_date": None,
            "modification_date_status": "UNVERIFIED",
            "modification_date_reason": err,
            "amending_act": "",
            "excerpt": "",
            "error": err,
        }

    if response is None or response.status_code >= 400:
        status_code = response.status_code if response is not None else "unknown"
        err = f"Official portal returned HTTP {status_code}."
        if tool_context is not None:
            _update_verified_law_registry(
                tool_context.state,
                {
                    "citation": canonical_name,
                    "statute_id": statute_id,
                    "url": current_url,
                    "latest_modification_date": None,
                    "modification_date_status": "UNVERIFIED",
                    "modification_date_reason": err,
                    "amending_act": "",
                    "retrieved_at": datetime.now(UTC).isoformat(),
                },
            )
        return {
            "status": "unavailable",
            "url": current_url,
            "citation": canonical_name,
            "statute_id": statute_id,
            "latest_modification_date": None,
            "modification_date_status": "UNVERIFIED",
            "modification_date_reason": err,
            "amending_act": "",
            "excerpt": "",
            "error": err,
        }

    clean_text, meta_records, time_values = _html_to_clean_text_and_meta(response.text)
    excerpt = clean_text[:_MAX_EXCERPT_CHARS]
    host = (urlparse(current_url).hostname or "").lower()
    mod_date, marker_label, amending_act = _extract_modification_date_for_host(
        host,
        clean_text,
        meta_records,
        time_values,
    )

    if mod_date:
        mod_status = "VERIFIED"
        mod_reason = f"Confirmed from {host} via '{marker_label}'."
    else:
        mod_status = "UNVERIFIED"
        mod_reason = (
            f"Retrieved official page from {host}, but no explicit consolidation or "
            "modification date marker could be confirmed."
        )

    if tool_context is not None:
        if excerpt:
            _append_grounded_source_entry(
                tool_context.state,
                f"{canonical_name} ({current_url}) [Latest Modification Date: {mod_date or 'UNVERIFIED'}]: {excerpt[:600]}",
            )
        _update_verified_law_registry(
            tool_context.state,
            {
                "citation": canonical_name,
                "statute_id": statute_id,
                "url": current_url,
                "latest_modification_date": mod_date,
                "modification_date_status": mod_status,
                "modification_date_reason": mod_reason,
                "amending_act": amending_act,
                "retrieved_at": datetime.now(UTC).isoformat(),
            },
        )

    return {
        "status": "ok",
        "url": current_url,
        "citation": canonical_name,
        "statute_id": statute_id,
        "latest_modification_date": mod_date,
        "modification_date_status": mod_status,
        "modification_date_reason": mod_reason,
        "amending_act": amending_act,
        "excerpt": excerpt,
        "error": "",
    }


def lookup_current_law(
    statute_or_topic: str,
    jurisdiction_id: str = "ro_eu",
    scope: str = "all",
    tool_context: ToolContext | None = None,
) -> dict[str, Any]:
    """Match a statute or legal topic against official RO/EU portals, fetch current metadata, and build a scoped search query.

    Args:
        statute_or_topic: Statute name/ID (e.g., `Codul Civil`, `GDPR`, `Legea 190/2018`) or legal topic.
        jurisdiction_id: Jurisdiction profile ID (default `ro_eu`).
        scope: `all`, `romania`, or `eu`.

    Returns:
        Structured dictionary with matched statute fetch results, modification dates, and `scoped_search_query`.
    """
    profile = load_jurisdiction_profile(jurisdiction_id)
    settings = get_settings()
    search_info = build_authoritative_search_query(
        statute_or_topic,
        jurisdiction_id=jurisdiction_id,
        scope=scope,
    )

    raw_query = statute_or_topic.strip()
    matched_results: list[dict[str, Any]] = []

    if raw_query.lower().startswith(("http://", "https://")):
        matched_results.append(
            fetch_official_legal_source(
                raw_query,
                jurisdiction_id=jurisdiction_id,
                tool_context=tool_context,
            )
        )
    else:
        matched_statutes = _match_statutes(raw_query, profile, scope=scope)
        limit = settings.legal_lookup.max_results_per_source
        for statute in matched_statutes[:limit]:
            target = statute.statute_id or statute.name
            matched_results.append(
                fetch_official_legal_source(
                    target,
                    jurisdiction_id=jurisdiction_id,
                    tool_context=tool_context,
                )
            )

    verified_count = sum(
        1 for item in matched_results if item.get("modification_date_status") == "VERIFIED"
    )
    unverified_count = len(matched_results) - verified_count

    return {
        "status": "ok" if matched_results else "no_direct_statute_match",
        "query": raw_input_safe(raw_query),
        "jurisdiction_id": jurisdiction_id,
        "scope": search_info["scope"],
        "domains": search_info["domains"],
        "scoped_search_query": search_info["scoped_query"],
        "matched_statutes": matched_results,
        "verified_count": verified_count,
        "unverified_count": unverified_count,
    }


def raw_input_safe(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def create_live_legal_search_tool(model: str | BaseLlm) -> BaseTool:
    """Wrap ADK's built-in Google Search grounding sub-agent as an AgentTool usable alongside FunctionTools."""
    search_agent = create_google_search_agent(model)
    return GoogleSearchAgentTool(agent=search_agent)
