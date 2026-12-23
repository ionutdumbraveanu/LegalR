"""Unit tests for deterministic Romanian/EU legal deadline calculators."""

from datetime import date

from legalr.tools.dates import (
    calculate_gdpr_72h_deadline,
    calculate_legal_deadline,
    calculate_renewal_notice_date,
    is_ro_business_day,
)


def test_calendar_and_business_day_deadlines() -> None:
    # Dec 1 is Romanian National Day (public holiday)
    assert is_ro_business_day(date(2026, 12, 1)) is False
    assert is_ro_business_day(date(2026, 12, 2)) is True

    cal = calculate_legal_deadline("2026-11-30", 5, calendar_type="calendar")
    assert cal["status"] == "ok"
    assert cal["deadline_date"] == "2026-12-05"

    # Starting Nov 30 (holiday): 2 business days -> Dec 2 (1), Dec 3 (2)
    biz = calculate_legal_deadline("2026-11-30", 2, calendar_type="business_ro")
    assert biz["status"] == "ok"
    assert biz["deadline_date"] == "2026-12-03"


def test_procedural_cpc_zile_libere() -> None:
    # 2026-12-07 (Mon) + 3 free days -> +4 days = 2026-12-11 (Fri, working day)
    res = calculate_legal_deadline("2026-12-07", 3, calendar_type="procedural_cpc")
    assert res["deadline_date"] == "2026-12-11"

    # 2026-12-07 (Mon) + 4 free days -> +5 days = 2026-12-12 (Sat) -> extends to Mon 2026-12-14
    res_weekend = calculate_legal_deadline("2026-12-07", 4, calendar_type="procedural_cpc")
    assert res_weekend["deadline_date"] == "2026-12-14"


def test_gdpr_72h_and_renewal_notice() -> None:
    gdpr = calculate_gdpr_72h_deadline("2026-12-06T10:00:00+02:00")
    assert gdpr["status"] == "ok"
    assert gdpr["anspdcp_deadline_72h"] == "2026-12-09T10:00:00+02:00"

    notice = calculate_renewal_notice_date("2027-01-15", 90)
    assert notice["status"] == "ok"
    assert notice["latest_notice_date"] == "2026-10-17"
    assert notice["recommended_internal_reminder"] == "2026-10-03"
