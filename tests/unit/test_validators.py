"""Unit tests for deterministic Romanian/EU validators, PII masking, and citations."""

from legalr.tools.validators import (
    _CNP_WEIGHTS,
    _CUI_WEIGHTS,
    extract_and_verify_citations,
    mask_pii,
    scan_pii,
    validate_cnp,
    validate_cui,
    validate_iban,
)


def _make_valid_cnp(prefix12: str = "190010140001") -> str:
    total = sum(int(d) * w for d, w in zip(prefix12, _CNP_WEIGHTS, strict=True))
    rem = total % 11
    check = 1 if rem == 10 else rem
    return f"{prefix12}{check}"


def _make_valid_cui(prefix: str = "1234567") -> str:
    padded = prefix.zfill(9)
    total = sum(int(d) * w for d, w in zip(padded, _CUI_WEIGHTS, strict=True)) * 10
    check = (total % 11) % 10
    return f"RO{prefix}{check}"


def test_validate_cnp_valid_and_invalid() -> None:
    valid_cnp = _make_valid_cnp()
    assert validate_cnp(valid_cnp)["valid"] is True

    bad_check = valid_cnp[:-1] + str((int(valid_cnp[-1]) + 1) % 10)
    assert validate_cnp(bad_check)["valid"] is False
    assert validate_cnp("12345")["valid"] is False


def test_validate_cui_valid_and_invalid() -> None:
    valid_cui = _make_valid_cui()
    res = validate_cui(valid_cui)
    assert res["valid"] is True
    assert res["vat_registered_prefix"] is True

    bad_cui = valid_cui[:-1] + str((int(valid_cui[-1]) + 1) % 10)
    assert validate_cui(bad_cui)["valid"] is False


def test_validate_iban_romanian() -> None:
    # Standard valid Romanian test IBAN
    assert validate_iban("RO49 AAAA 1B31 0075 9384 0000")["valid"] is True
    assert validate_iban("RO00AAAA1B31007593840000")["valid"] is False
    assert validate_iban("RO49AAAA1234")["valid"] is False


def test_scan_and_mask_pii() -> None:
    cnp = _make_valid_cnp()
    iban = "RO49AAAA1B31007593840000"
    text = f"Client CNP {cnp}, IBAN {iban}, email ion@example.ro"

    scanned = scan_pii(text)
    assert scanned["has_pii"] is True
    assert scanned["findings"]["cnp"] == [cnp]
    assert scanned["findings"]["iban"] == [iban]
    assert scanned["findings"]["email"] == ["ion@example.ro"]

    masked, counts = mask_pii(text)
    assert counts == {"cnp": 1, "iban": 1}
    assert cnp not in masked
    assert iban not in masked
    assert "[CNP_REDACTED_1]" in masked
    assert "[IBAN_REDACTED_1]" in masked


def test_extract_and_verify_citations() -> None:
    memo = (
        "Under Art. 1355 Codul Civil and Art. 28 GDPR, plus Art. 999 Codul Civil, "
        "liability exclusions are restricted."
    )
    grounded = ["Art. 1355 Codul Civil (Codul Civil Legea 287/2009)", "Regulation (EU) 2016/679 GDPR"]
    res = extract_and_verify_citations(memo, grounded_sources=grounded)
    assert "Art. 1355 Codul Civil" in res["verified"]
    assert "Art. 28 GDPR" in res["verified"]
    # Codul Civil matches statute token; test completely ungrounded statute:
    memo2 = "Conform OUG 999/2099 și Case C-999/99."
    res2 = extract_and_verify_citations(memo2, grounded_sources=grounded)
    assert res2["all_verified"] is False
    assert len(res2["unverified"]) == 2
