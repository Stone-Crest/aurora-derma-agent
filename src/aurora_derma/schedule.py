"""Which times are free. Python decides this, never the model."""

from contextlib import closing
from datetime import datetime, time, timedelta

from .clinic import (
    DOCTORS,
    HOLIDAYS,
    IST,
    MAX_DAYS_AHEAD,
    MIN_NOTICE,
    SLOT_MINUTES,
    SLOT_STEP_MINUTES,
    VISIT_TYPES,
    WEEKDAYS,
    fmt_hhmm,
    now_ist,
    parse_date,
    resolve_doctor,
    to_minutes,
    working_days,
)
from .db import get_conn


def booked_intervals(conn, doctor_id, day_iso, exclude_id=None):
    rows = conn.execute(
        "SELECT id, start_time, end_time FROM appointments "
        "WHERE doctor_id = ? AND date = ? AND status = 'booked'",
        (doctor_id, day_iso),
    ).fetchall()
    return [(to_minutes(r["start_time"]), to_minutes(r["end_time"])) for r in rows if r["id"] != exclude_id]


def date_problem(day, today):
    """Returns (reason_code, message) if no one can be booked on this date, else None."""
    if day < today:
        return "past_date", "That date has already passed."
    if (day - today).days > MAX_DAYS_AHEAD:
        return "too_far_ahead", f"Appointments can only be booked up to {MAX_DAYS_AHEAD} days ahead."
    if day in HOLIDAYS:
        return "holiday", "The clinic is closed for a holiday on that day."
    if not any(DOCTORS[d]["working_hours"][WEEKDAYS[day.weekday()]] for d in DOCTORS):
        return "clinic_closed", f"The clinic is closed on {day:%A}s."
    return None


def free_slots(conn, doctor_id, day, visit_type, now, exclude_id=None):
    """Start times (HH:MM) where the whole visit fits inside a session and overlaps no booking."""
    length = SLOT_MINUTES[visit_type]
    taken = booked_intervals(conn, doctor_id, day.isoformat(), exclude_id)
    earliest = now + MIN_NOTICE
    slots = []
    for start_s, end_s in DOCTORS[doctor_id]["working_hours"][WEEKDAYS[day.weekday()]]:
        start, end = to_minutes(start_s), to_minutes(end_s)
        for t in range(start, end - length + 1, SLOT_STEP_MINUTES):  # last slot ends at session close
            if datetime.combine(day, time(t // 60, t % 60), tzinfo=IST) < earliest:
                continue
            if any(t < b_end and b_start < t + length for b_start, b_end in taken):
                continue
            slots.append(fmt_hhmm(t))
    return slots


def find_next_available(conn, start_day, visit_type, doctor_ids, now):
    today = now.date()
    day = max(start_day, today)
    while (day - today).days <= MAX_DAYS_AHEAD:
        if date_problem(day, today) is None:
            for d in doctor_ids:
                slots = free_slots(conn, d, day, visit_type, now)
                if slots:
                    return {
                        "date": day.isoformat(),
                        "weekday": day.strftime("%A"),
                        "doctor_id": d,
                        "doctor_name": DOCTORS[d]["name"],
                        "first_slots": slots[:5],
                    }
        day += timedelta(days=1)
    return None


def check_availability_core(date_str, visit_type, doctor=None, now=None, db_path=None):
    now = now or now_ist()
    if visit_type not in VISIT_TYPES:
        raise ValueError(f"visit_type must be one of {', '.join(VISIT_TYPES)}")
    day = parse_date(date_str)
    doctor_id = resolve_doctor(doctor)
    doctor_ids = [doctor_id] if doctor_id else list(DOCTORS)
    base = {"date": day.isoformat(), "weekday": day.strftime("%A"), "visit_type": visit_type}

    with closing(get_conn(db_path)) as conn:
        problem = date_problem(day, now.date())
        if problem is None and doctor_id and not DOCTORS[doctor_id]["working_hours"][WEEKDAYS[day.weekday()]]:
            problem = (
                "doctor_not_working",
                f"{DOCTORS[doctor_id]['name']} does not see patients on {day:%A}s. "
                f"Working days: {', '.join(working_days(doctor_id))}.",
            )
        if problem:
            reason, message = problem
            return {
                **base,
                "available": False,
                "reason": reason,
                "message": message,
                "next_available": find_next_available(
                    conn, day + timedelta(days=1), visit_type, doctor_ids, now
                ),
            }

        results = []
        for d in doctor_ids:
            slots = free_slots(conn, d, day, visit_type, now)
            if slots:
                results.append({"doctor_id": d, "doctor_name": DOCTORS[d]["name"], "slots": slots})

        if not results:
            reason = "no_slots_left_today" if day == now.date() else "fully_booked"
            return {
                **base,
                "available": False,
                "reason": reason,
                "message": "No free slots on that day.",
                "next_available": find_next_available(
                    conn, day + timedelta(days=1), visit_type, doctor_ids, now
                ),
            }

    return {**base, "available": True, "doctors": results}
