"""Deterministic validators for Romanian/EU identifiers, PII scanning, and R4 citations."""

from __future__ import annotations

import json
import re
import unicodedata
from typing import Any

from legalr.config import get_settings

_CNP_WEIGHTS = (2, 7, 9, 1, 4, 6, 3, 5, 8, 2, 7, 9)
_CUI_WEIGHTS = (7, 5, 3, 2, 1, 7, 5, 3, 2)

_EMAIL_RE = re.compile(r"\b[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}\b")
_IBAN_RE = re.compile(r"\b[A-Z]{2}\d{2}[A-Z0-9]{11,30}\b")
_CNP_CANDIDATE_RE = re.compile(r"\b[1-8]\d{12}\b")
_CUI_RE = re.compile(r"\b(?:RO\s*)?(\d{2,10})\b", re.IGNORECASE)
_PHONE_RO_RE = re.compile(r"\b(?:\+40|0040|07)\d{8}\b")

# Captures Romanian & EU statutory, regulatory, decision, and case-law references
_CITATION_RE = re.compile(
    r"(?:"
    r"Art\.?\s*\d+(?:\(\d+\))?(?:\s*(?:lit\.|alin\.|pct\.)\s*[a-z0-9]+)*\s*"
    r"(?:din\s+)?(?:"
    r"Cod(?:ul|ului)?\s+(?:Civil|Muncii|(?:de\s+)?Procedur[ăa]\s+Civil[ăa]|Penal)"
    r"|GDPR|EU\s+AI\s+Act|NIS2|DORA"
    r"|(?:Legea(?:\s+societăților)?|Legii|O\.?U\.?G\.?|H\.?G\.?)\s*(?:nr\.?\s*)?\d+/\d{4}"
    r"|(?:Regulation|Regulament(?:ul|ului)?|Directiv(?:e|a|ei))\s*(?:\((?:EU|UE)\)\s*)?(?:No\.?\s*)?\d{4}/\d+"
    r")"
    r"|(?:Commission\s+Implementing\s+Decision|Decizi(?:a|ei)\s+(?:CCR|ÎCCJ|ICCJ)|Decizi(?:a|ei)|Decision)\s*"
    r"(?:\((?:EU|UE)\)\s*)?(?:nr\.?\s*)?(?:\d{4}/\d+|\d+/\d{4})"
    r"|EU\s+SCCs\s+\d{4}/\d+"
    r"|(?:Legea(?:\s+societăților)?|Legii|O\.?U\.?G\.?|H\.?G\.?)\s*(?:nr\.?\s*)?\d+/\d{4}"
    r"|(?:Regulation|Regulament(?:ul|ului)?|Directiv(?:e|a|ei))\s*(?:\((?:EU|UE)\)\s*)?(?:No\.?\s*)?\d{4}/\d+"
    r"|Case\s+C-\d+/\d{2,4}"
    r"|Cod(?:ul|ului)?\s+(?:Civil|Muncii|(?:de\s+)?Procedur[ăa]\s+Civil[ăa]|Penal)"
    r"|\b(?:GDPR|EU\s+AI\s+Act|NIS2|DORA)\b"
    r")",
    re.IGNORECASE,
)

_ISO_DATE_RE = re.compile(r"\b((?:19|20)\d{2})-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])\b")
_UNVERIFIED_MARKER_RE = re.compile(
    r"\b(?:UNVERIFIED|NECONFIRMAT[ĂA]?|NEVERIFICAT[ĂA]?)\b",
    re.IGNORECASE,
)

_LAW_ALIASES: dict[str, tuple[str, ...]] = {
    "codul civil": ("codul civil", "codului civil", "cod civil", "287/2009"),
    "codul muncii": ("codul muncii", "codului muncii", "cod muncii", "53/2003"),
    "codul de procedura civila": (
        "codul de procedura civila",
        "codului de procedura civila",
        "cod de procedura civila",
        "cod procedura civila",
        "134/2010",
    ),
    "gdpr": ("gdpr", "2016/679"),
    "eu ai act": ("eu ai act", "2024/1689"),
    "nis2": ("nis2", "2022/2555"),
    "dora": ("dora", "2022/2554"),
    "eu sccs": ("eu sccs", "2021/914"),
}


def _strip_diacritics(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch))


def validate_cnp(cnp: str) -> dict[str, Any]:
    """Validate a Romanian CNP (Cod Numeric Personal) using the official Mod-11 checksum.

    Args:
        cnp: 13-digit CNP string.

    Returns:
        Dict with `valid` boolean and validation reason.
    """
    cleaned = re.sub(r"\s+", "", cnp)
    if not re.fullmatch(r"\d{13}", cleaned):
        return {"valid": False, "cnp": cnp, "reason": "CNP must be exactly 13 digits."}

    if cleaned[0] not in "12345678":
        return {"valid": False, "cnp": cleaned, "reason": "Invalid CNP sex/century digit (1-8)."}

    month = int(cleaned[3:5])
    day = int(cleaned[5:7])
    county = int(cleaned[7:9])
    if not (1 <= month <= 12 and 1 <= day <= 31):
        return {"valid": False, "cnp": cleaned, "reason": "Invalid birth month/day digits."}
    if not (1 <= county <= 52):
        return {"valid": False, "cnp": cleaned, "reason": "Invalid county code (01-52)."}

    total = sum(int(d) * w for d, w in zip(cleaned[:12], _CNP_WEIGHTS, strict=True))
    rem = total % 11
    expected = 1 if rem == 10 else rem
    actual = int(cleaned[12])
    return {
        "valid": actual == expected,
        "cnp": cleaned,
        "reason": "Valid CNP checksum." if actual == expected else "Checksum mismatch.",
    }


def validate_cui(cui: str) -> dict[str, Any]:
    """Validate a Romanian CUI / CIF company tax identifier.

    Args:
        cui: Company identifier with or without `RO` prefix.

    Returns:
        Dict with `valid` boolean, normalized CUI, and VAT prefix flag.
    """
    cleaned = re.sub(r"\s+", "", cui.upper())
    has_ro = cleaned.startswith("RO")
    digits = cleaned[2:] if has_ro else cleaned
    if not re.fullmatch(r"\d{2,10}", digits):
        return {"valid": False, "cui": cui, "reason": "CUI must have 2 to 10 digits."}

    padded = digits[:-1].zfill(9)
    total = sum(int(d) * w for d, w in zip(padded, _CUI_WEIGHTS, strict=True)) * 10
    expected = (total % 11) % 10
    actual = int(digits[-1])
    return {
        "valid": actual == expected,
        "normalized": f"RO{digits}" if has_ro else digits,
        "vat_registered_prefix": has_ro,
        "reason": "Valid CUI check digit." if actual == expected else "Checksum mismatch.",
    }


def validate_iban(iban: str) -> dict[str, Any]:
    """Validate an IBAN using ISO 13616 Mod-97 (supports Romanian RO24-char IBANs).

    Args:
        iban: IBAN string (spaces allowed).

    Returns:
        Dict with `valid` boolean and normalized IBAN.
    """
    cleaned = re.sub(r"\s+", "", iban.upper())
    if not re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]{11,30}", cleaned):
        return {"valid": False, "iban": iban, "reason": "Invalid IBAN format."}
    if cleaned.startswith("RO") and len(cleaned) != 24:
        return {"valid": False, "iban": cleaned, "reason": "Romanian IBAN must be 24 characters."}

    rearranged = cleaned[4:] + cleaned[:4]
    numeric = "".join(str(ord(ch) - 55) if ch.isalpha() else ch for ch in rearranged)
    valid = int(numeric) % 97 == 1
    return {
        "valid": valid,
        "normalized": cleaned,
        "country": cleaned[:2],
        "reason": "Valid ISO 13616 Mod-97 IBAN." if valid else "Mod-97 checksum failed.",
    }


def scan_pii(text: str) -> dict[str, Any]:
    """Deterministically detect Romanian/EU PII tokens (valid CNP, valid IBAN, email, RO phone).

    Args:
        text: Input text to inspect.

    Returns:
        Dict listing detected PII categories and counts.
    """
    cnps = [m.group(0) for m in _CNP_CANDIDATE_RE.finditer(text) if validate_cnp(m.group(0))["valid"]]
    ibans = [m.group(0) for m in _IBAN_RE.finditer(text) if validate_iban(m.group(0))["valid"]]
    emails = _EMAIL_RE.findall(text)
    phones = _PHONE_RO_RE.findall(text)

    findings = {
        "cnp": cnps,
        "iban": ibans,
        "email": emails,
        "phone_ro": phones,
    }
    total = sum(len(v) for v in findings.values())
    return {"has_pii": total > 0, "total_findings": total, "findings": findings}


def mask_pii(text: str) -> tuple[str, dict[str, int]]:
    """Mask high-risk Romanian/EU PII (valid CNPs and IBANs) prior to LLM dispatch."""
    counts = {"cnp": 0, "iban": 0}

    def _replace_cnp(match: re.Match[str]) -> str:
        val = match.group(0)
        if validate_cnp(val)["valid"]:
            counts["cnp"] += 1
            return f"[CNP_REDACTED_{counts['cnp']}]"
        return val

    def _replace_iban(match: re.Match[str]) -> str:
        val = match.group(0)
        if validate_iban(val)["valid"]:
            counts["iban"] += 1
            return f"[IBAN_REDACTED_{counts['iban']}]"
        return val

    masked = _CNP_CANDIDATE_RE.sub(_replace_cnp, text)
    masked = _IBAN_RE.sub(_replace_iban, masked)
    return masked, counts


def _normalize_abbreviations(text: str) -> str:
    """Normalize dotted Romanian abbreviations (O.U.G. -> oug, H.G. -> hg) and whitespace."""
    norm = _strip_diacritics(re.sub(r"\s+", " ", text).strip().lower())
    norm = re.sub(r"(?<!\w)o\.?\s*u\.?\s*g\.?(?!\w)", "oug", norm)
    norm = re.sub(r"(?<!\w)h\.?\s*g\.?(?!\w)", "hg", norm)
    return re.sub(r"\s+", " ", norm).strip()


def _citation_core_tokens(citation: str) -> list[str]:
    norm = _normalize_abbreviations(citation)
    tokens: list[str] = []

    for m in re.finditer(r"(?:\d{4}/\d+|\d+/\d{4}|c-\d+/\d{2,4})", norm):
        tokens.append(m.group(0))

    for canonical, alias_list in _LAW_ALIASES.items():
        if any(alias in norm for alias in alias_list):
            tokens.extend(alias_list)
            tokens.append(canonical)

    # Also strip leading "Art. X (alin. Y) (din)" for bare law matching
    stripped = re.sub(
        r"^art\.?\s*\d+(?:\(\d+\))?(?:\s*(?:lit\.|alin\.|pct\.)\s*[a-z0-9]+)*\s*(?:din\s+)?",
        "",
        norm,
    ).strip()
    if stripped:
        stripped = re.sub(r"^legii\b", "legea", stripped)
        tokens.append(stripped)

    tokens.append(norm)
    return list(dict.fromkeys(t for t in tokens if t))


def _lookup_registry_entry(
    citation: str,
    registry: dict[str, dict[str, Any]] | None,
) -> dict[str, Any] | None:
    if not registry:
        return None

    direct = registry.get(citation) or registry.get(citation.lower())
    if direct:
        return direct

    tokens = _citation_core_tokens(citation)
    for tok in tokens:
        if tok in registry:
            return registry[tok]

    matches: list[dict[str, Any]] = []
    seen_ids: set[int] = set()
    for key, entry in registry.items():
        if not isinstance(entry, dict):
            continue
        haystack = _normalize_abbreviations(
            f"{key} {entry.get('citation', '')} {entry.get('statute_id', '')}"
        )
        matched = False
        for tok in tokens:
            if re.fullmatch(r"(?:\d{4}/\d+|\d+/\d{4}|c-\d+/\d{2,4})", tok):
                if re.search(rf"(?<!\d){re.escape(tok)}(?!\d)", haystack):
                    matched = True
                    break
            elif len(tok) >= 4 and tok in haystack:
                matched = True
                break
        if matched and id(entry) not in seen_ids:
            seen_ids.add(id(entry))
            matches.append(entry)

    if not matches:
        return None
    for m in matches:
        if str(m.get("modification_date_status", "")).upper() == "VERIFIED":
            return m
    return matches[0]


def _citations_refer_to_same_law(cit_a: str, cit_b: str) -> bool:
    tokens_a = set(_citation_core_tokens(cit_a))
    tokens_b = set(_citation_core_tokens(cit_b))
    # Remove very generic tokens; check shared number or canonical code alias
    shared = {t for t in (tokens_a & tokens_b) if len(t) >= 4}
    return bool(shared)


def _extract_citation_contexts(
    text: str,
    matches: list[tuple[int, int, str]],
) -> dict[str, list[str]]:
    """Collect local text windows per unique citation without bleeding across distinct laws."""
    contexts: dict[str, list[str]] = {}
    for idx, (start, end, cit) in enumerate(matches):
        line_start = text.rfind("\n", 0, start) + 1
        line_end = text.find("\n", end)
        if line_end == -1:
            line_end = len(text)
        line = text[line_start:line_end]

        if line.lstrip().startswith("|"):
            window = line
        else:
            win_end = min(len(text), end + 200)
            # Stop at blank line or markdown table/bullet boundary after the match
            boundary_m = re.search(r"\n\s*(?:\n|\||[-*]\s+|#{1,6}\s+)", text[end:win_end])
            if boundary_m:
                win_end = end + boundary_m.start()

            # Stop before a subsequent match that refers to a different law
            for next_start, _next_end, next_cit in matches[idx + 1 :]:
                if next_start >= win_end:
                    break
                if not _citations_refer_to_same_law(cit, next_cit):
                    win_end = min(win_end, next_start)
                    break

            window = text[start:win_end]

        contexts.setdefault(cit, []).append(window)
    return contexts


def _flatten_grounded_corpus(grounded_sources: list[Any] | None) -> str:
    parts: list[str] = []
    for item in grounded_sources or []:
        if isinstance(item, str):
            parts.append(item)
        elif isinstance(item, dict):
            parts.append(json.dumps(item, ensure_ascii=False))
        else:
            parts.append(str(item))
    return _strip_diacritics("\n".join(parts).lower())


def extract_and_verify_citations(
    text: str,
    grounded_sources: list[Any] | None = None,
    verified_law_registry: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Extract legal citations from text and verify both grounding and R4 modification dates.

    Anti-hallucination rule: A cited law's modification date is `VERIFIED` ONLY when backed by
    `verified_law_registry` (`modification_date_status == "VERIFIED"` and matching any `YYYY-MM-DD`
    date stated in `text`). An unbacked `YYYY-MM-DD` date without registry confirmation never passes
    as `VERIFIED` and must either carry an explicit `UNVERIFIED` marker in text or be flagged.

    Args:
        text: Generated legal memo, review, or compliance report.
        grounded_sources: Text blobs or dicts collected from knowledge/search tools in the session.
        verified_law_registry: Session registry populated by `fetch_official_legal_source` / `lookup_current_law`.

    Returns:
        Dict with `citations_found`, `verified`, `unverified`, `all_verified`,
        `modification_dates`, `missing_modification_dates`, `unverified_modification_dates`,
        and `all_modification_dates_accounted`.
    """
    raw_matches: list[tuple[int, int, str]] = [
        (m.start(), m.end(), re.sub(r"\s+", " ", m.group(0)).strip())
        for m in _CITATION_RE.finditer(text)
    ]
    unique_citations = list(dict.fromkeys(cit for _, _, cit in raw_matches))

    corpus = _flatten_grounded_corpus(grounded_sources)
    registry_corpus_parts: list[str] = []
    if verified_law_registry:
        for entry in verified_law_registry.values():
            if isinstance(entry, dict):
                registry_corpus_parts.append(
                    f"{entry.get('citation', '')} {entry.get('statute_id', '')} {entry.get('url', '')}"
                )
    full_corpus = _normalize_abbreviations(
        f"{corpus}\n{' '.join(registry_corpus_parts)}"
    )

    unverified_label = get_settings().guardrails.unverified_date_label.strip()
    custom_unverified_re = (
        re.compile(re.escape(unverified_label), re.IGNORECASE)
        if unverified_label and unverified_label.upper() != "UNVERIFIED"
        else None
    )

    verified: list[str] = []
    unverified: list[str] = []
    modification_dates: dict[str, dict[str, Any]] = {}
    missing_modification_dates: list[str] = []
    unverified_modification_dates: list[str] = []

    contexts_by_cit = _extract_citation_contexts(text, raw_matches)

    for cit in unique_citations:
        normalized = _normalize_abbreviations(cit)
        tokens = _citation_core_tokens(cit)
        # Prefer explicit number or canonical statute alias when matching grounded corpus
        law_num_match = re.search(
            r"(?:\d{4}/\d+|\d+/\d{4}|c-\d+/\d{2,4}|gdpr|eu ai act|nis2|dora|"
            r"cod(?:ul|ului)? civil|cod(?:ul|ului)? muncii|cod(?:ul|ului)? (?:de )?procedura civila)",
            normalized,
        )
        core_token = law_num_match.group(0) if law_num_match else normalized

        alias_matched_in_corpus = any(
            alias in full_corpus
            for alias_list in _LAW_ALIASES.values()
            if any(a in normalized for a in alias_list)
            for alias in alias_list
        )

        is_grounded = bool(
            full_corpus
            and (
                normalized in full_corpus
                or core_token in full_corpus
                or alias_matched_in_corpus
                or any(
                    re.search(rf"(?<!\d){re.escape(tok)}(?!\d)", full_corpus)
                    for tok in tokens
                    if re.fullmatch(r"(?:\d{4}/\d+|\d+/\d{4}|c-\d+/\d{2,4})", tok)
                )
            )
        )
        if is_grounded:
            verified.append(cit)
        else:
            unverified.append(cit)

        # R4 anti-hallucination modification-date verification (evaluated per occurrence window)
        reg_entry = _lookup_registry_entry(cit, verified_law_registry)
        reg_status = str((reg_entry or {}).get("modification_date_status", "UNVERIFIED")).upper()
        reg_date = (reg_entry or {}).get("latest_modification_date")
        backed_by_registry = bool(reg_entry and reg_status == "VERIFIED" and reg_date)

        windows = contexts_by_cit.get(cit, [])
        stated_dates: list[str] = []
        has_unverified_flag = False
        has_any_conflicting_date = False
        has_any_unflagged_date = False
        has_any_verified_window = False
        has_any_explicit_unverified_window = False

        for win in windows:
            win_dates = [dm.group(0) for dm in _ISO_DATE_RE.finditer(win)]
            for d_str in win_dates:
                if d_str not in stated_dates:
                    stated_dates.append(d_str)
            win_unverified = bool(
                _UNVERIFIED_MARKER_RE.search(win)
                or (custom_unverified_re is not None and custom_unverified_re.search(win))
            )
            if win_unverified:
                has_unverified_flag = True

            if backed_by_registry:
                if win_dates:
                    if any(d != reg_date for d in win_dates):
                        has_any_conflicting_date = True
                    else:
                        has_any_verified_window = True
            else:
                if win_dates and not win_unverified:
                    has_any_unflagged_date = True
                elif win_unverified:
                    has_any_explicit_unverified_window = True

        stated_date_in_text = stated_dates[-1] if stated_dates else None

        if backed_by_registry:
            if has_any_conflicting_date:
                mod_status = "UNVERIFIED"
                mod_reason = (
                    f"Stated date(s) {stated_dates} do not match verified_law_registry date '{reg_date}'."
                )
                missing_modification_dates.append(cit)
                unverified_modification_dates.append(cit)
            elif has_any_verified_window:
                mod_status = "VERIFIED"
                mod_reason = (
                    f"Confirmed by verified_law_registry ({reg_date}) and stated accurately in text."
                )
            else:
                # Registry has verified date, but text omitted stating it (and did not flag UNVERIFIED)
                mod_status = "UNVERIFIED"
                mod_reason = (
                    f"Text omits the registry-verified modification date '{reg_date}'."
                )
                if not has_unverified_flag:
                    missing_modification_dates.append(cit)
                unverified_modification_dates.append(cit)
        else:
            mod_status = "UNVERIFIED"
            unverified_modification_dates.append(cit)
            if has_any_unflagged_date:
                mod_reason = (
                    f"Text states unbacked modification date(s) {stated_dates} without "
                    "verified_law_registry confirmation or explicit UNVERIFIED flag in that occurrence."
                )
                missing_modification_dates.append(cit)
            elif not has_any_explicit_unverified_window:
                mod_reason = (
                    "Cited law lacks both a registry-verified modification date and an "
                    "explicit UNVERIFIED flag in text."
                )
                missing_modification_dates.append(cit)
            else:
                mod_reason = (
                    (reg_entry or {}).get("modification_date_reason")
                    or "Modification date is explicitly flagged as UNVERIFIED in text."
                )

        modification_dates[cit] = {
            "latest_modification_date": reg_date if backed_by_registry else None,
            "status": mod_status,
            "backed_by_registry": backed_by_registry,
            "stated_date_in_text": stated_date_in_text,
            "has_unverified_flag_in_text": has_unverified_flag,
            "reason": mod_reason,
        }

    return {
        "citations_found": unique_citations,
        "verified": verified,
        "unverified": unverified,
        "all_verified": len(unverified) == 0,
        "modification_dates": modification_dates,
        "missing_modification_dates": missing_modification_dates,
        "unverified_modification_dates": unverified_modification_dates,
        "all_modification_dates_accounted": len(missing_modification_dates) == 0,
    }


def format_citation_ledger_markdown(
    verification_result: dict[str, Any],
    verified_law_registry: dict[str, dict[str, Any]] | None = None,
) -> str:
    """Format a deterministic R4 Markdown citation & modification-date ledger table."""
    citations = list(verification_result.get("citations_found", []))
    if not citations:
        return ""

    verified_set = set(verification_result.get("verified", []))
    mod_dates = verification_result.get("modification_dates", {})

    lines = [
        "### Legal Citations & Latest Modification Dates",
        "| Citation | Grounded | Source URL | Latest Modification Date |",
        "| :--- | :--- | :--- | :--- |",
    ]

    for cit in citations:
        grounded_label = "VERIFIED" if cit in verified_set else "UNVERIFIED"
        reg_entry = _lookup_registry_entry(cit, verified_law_registry)
        source_url = (reg_entry or {}).get("url") or "UNVERIFIED — no official URL retrieved"

        mod_info = mod_dates.get(cit, {})
        if mod_info.get("status") == "VERIFIED" and mod_info.get("latest_modification_date"):
            mod_cell = str(mod_info["latest_modification_date"])
        else:
            reason = (
                (reg_entry or {}).get("modification_date_reason")
                or mod_info.get("reason")
                or "Official modification date could not be confirmed"
            )
            mod_cell = f"[MODIFICATION DATE: UNVERIFIED — {reason}]"

        safe_cit = cit.replace("|", "\\|")
        safe_url = str(source_url).replace("|", "\\|")
        safe_mod = mod_cell.replace("|", "\\|")
        lines.append(f"| {safe_cit} | {grounded_label} | {safe_url} | {safe_mod} |")

    return "\n".join(lines)
