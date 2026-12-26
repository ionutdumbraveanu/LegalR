"""Deterministic legal deadline & date calculation tools (EU & Romania)."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

# Fixed Romanian statutory public holidays (Codul Muncii Art. 139)
_RO_FIXED_HOLIDAYS: set[tuple[int, int]] = {
    (1, 1),    # Anul Nou
    (1, 2),    # Anul Nou
    (1, 6),    # Boboteaza
    (1, 7),    # Sf. Ioan Botezătorul
    (1, 24),   # Ziua Unirii Principatelor Române
    (5, 1),    # Ziua Muncii
    (6, 1),    # Ziua Copilului
    (8, 15),   # Adormirea Maicii Domnului
    (11, 30),  # Sf. Andrei
    (12, 1),   # Ziua Națională a României
    (12, 25),  # Crăciunul
    (12, 26),  # Crăciunul
}


def _orthodox_easter_sunday(year: int) -> date:
    """Compute Orthodox Easter Sunday using Meeus's Julian algorithm converted to Gregorian."""
    a = year % 4
    b = year % 7
    c = year % 19
    d = (19 * c + 15) % 30
    e = (2 * a + 4 * b - d + 34) % 7
    month = (d + e + 114) // 31
    day = ((d + e + 114) % 31) + 1
    julian_easter = date(year, month, day)
    # Julian -> Gregorian offset for 1900..2099 is 13 days
    return julian_easter + timedelta(days=13)


def get_ro_holidays(year: int) -> set[date]:
    """Return Romanian statutory public holidays for a given year."""
    holidays = {date(year, m, d) for (m, d) in _RO_FIXED_HOLIDAYS}
    easter = _orthodox_easter_sunday(year)
    holidays.add(easter - timedelta(days=2))   # Vinerea Mare
    holidays.add(easter)                       # Paștele
    holidays.add(easter + timedelta(days=1))   # A doua zi de Paște
    holidays.add(easter + timedelta(days=49))  # Rusaliile
    holidays.add(easter + timedelta(days=50))  # A doua zi de Rusalii
    return holidays


def is_ro_business_day(d: date) -> bool:
    """Check whether a date is a Romanian working day (Mon-Fri and not a statutory holiday)."""
    if d.weekday() >= 5:
        return False
    return d not in get_ro_holidays(d.year)


def _next_ro_business_day(d: date) -> date:
    cur = d
    while not is_ro_business_day(cur):
        cur += timedelta(days=1)
    return cur


def calculate_legal_deadline(
    start_date: str,
    days: int,
    calendar_type: str = "calendar",
) -> dict[str, Any]:
    """Calculate a legal deadline deterministically under Romanian/EU rules.

    Args:
        start_date: Trigger/communication date in ISO format (`YYYY-MM-DD`).
        days: Number of days in the period.
        calendar_type:
            - `calendar`: Exact calendar days.
            - `business_ro`: Romanian working days (excludes weekends & RO public holidays).
            - `procedural_cpc`: Romanian Civil Procedure Code Art. 181(1) pt. 2 (*zile libere*):
              excludes both the start day and the expiry day (`days + 1` calendar days), and if
              the final day falls on a non-working day, extends to the next Romanian business day.

    Returns:
        Structured dict with computed deadline date and calculation trace.
    """
    try:
        start = date.fromisoformat(start_date.strip())
    except ValueError as exc:
        return {"status": "error", "error": f"Invalid ISO date '{start_date}': {exc}"}

    if days < 0:
        return {"status": "error", "error": "days must be non-negative"}

    mode = calendar_type.strip().lower()
    if mode == "calendar":
        due = start + timedelta(days=days)
        rule = "Exact calendar days from start_date."
    elif mode == "business_ro":
        remaining = days
        cur = start
        while remaining > 0:
            cur += timedelta(days=1)
            if is_ro_business_day(cur):
                remaining -= 1
        due = cur
        rule = "Romanian working days (excludes Sat/Sun and Codul Muncii Art. 139 holidays)."
    elif mode == "procedural_cpc":
        # Art. 181(1) pct. 2 CPC: free days ("zile libere") exclude start and end day
        raw_due = start + timedelta(days=days + 1)
        due = _next_ro_business_day(raw_due)
        rule = (
            "Art. 181(1)-(2) Cod de Procedură Civilă (zile libere: excludes start & expiry day, "
            "extended to next working day if landing on weekend/Romanian statutory holiday)."
        )
    else:
        return {
            "status": "error",
            "error": f"Unknown calendar_type '{calendar_type}'. Use calendar, business_ro, or procedural_cpc.",
        }

    return {
        "status": "ok",
        "start_date": start.isoformat(),
        "days": days,
        "calendar_type": mode,
        "deadline_date": due.isoformat(),
        "weekday": due.strftime("%A"),
        "rule_applied": rule,
    }


def calculate_gdpr_72h_deadline(awareness_timestamp_iso: str) -> dict[str, Any]:
    """Calculate the strict 72-hour GDPR Art. 33 breach notification deadline for ANSPDCP.

    Args:
        awareness_timestamp_iso: ISO-8601 timestamp when controller became aware of the breach
            (e.g., `2026-12-06T14:30:00+02:00` or `2026-12-06T14:30:00`).

    Returns:
        Dict with exact 72h deadline and intermediate 24h/48h triage milestones.
    """
    try:
        aware_dt = datetime.fromisoformat(awareness_timestamp_iso.strip())
    except ValueError as exc:
        return {"status": "error", "error": f"Invalid ISO timestamp: {exc}"}

    return {
        "status": "ok",
        "awareness_time": aware_dt.isoformat(),
        "processor_target_24h": (aware_dt + timedelta(hours=24)).isoformat(),
        "internal_escalation_48h": (aware_dt + timedelta(hours=48)).isoformat(),
        "anspdcp_deadline_72h": (aware_dt + timedelta(hours=72)).isoformat(),
        "legal_basis": "Art. 33(1) Regulation (EU) 2016/679 (GDPR)",
    }


def calculate_renewal_notice_date(
    expiration_date: str,
    notice_period_days: int,
) -> dict[str, Any]:
    """Compute the latest date to serve non-renewal notice before auto-renewal triggers.

    Args:
        expiration_date: Contract end date (`YYYY-MM-DD`).
        notice_period_days: Contractual prior-notice window in calendar days.

    Returns:
        Dict with last valid notice date and recommended 14-day internal buffer reminder date.
    """
    try:
        exp = date.fromisoformat(expiration_date.strip())
    except ValueError as exc:
        return {"status": "error", "error": f"Invalid ISO date '{expiration_date}': {exc}"}

    last_notice = exp - timedelta(days=notice_period_days)
    recommended_reminder = last_notice - timedelta(days=14)
    return {
        "status": "ok",
        "expiration_date": exp.isoformat(),
        "notice_period_days": notice_period_days,
        "latest_notice_date": last_notice.isoformat(),
        "recommended_internal_reminder": recommended_reminder.isoformat(),
    }
