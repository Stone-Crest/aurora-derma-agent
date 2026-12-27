"""Create, cancel and reschedule appointments, and work out fees.
These functions take the phone number as an argument. They do NOT check who is asking:
that is done in actions.py, which only passes in a phone number verified by OTP."""

import re
import sqlite3
import uuid
from datetime import date, datetime, time

from .clinic import (
    CLINIC_ADDRESS,
    CLINIC_PHONE,
    DOCTORS,
    FEES,
    FREE_CANCEL_WINDOW,
    IST,
    RULES,
    SLOT_MINUTES,
    VISIT_TYPES,
    fmt_hhmm,
    mask_phone,
    normalize_phone,
    now_ist,
    parse_date,
    parse_time,
    resolve_doctor,
    to_minutes,
    working_days,
)
from .db import transaction
from .schedule import date_problem, free_slots

BOOKING_ID_RE = re.compile(r"\bAUR-[0-9A-F]{8}\b", re.IGNORECASE)


def make_booking_id():
    return "AUR-" + uuid.uuid4().hex[:8].upper()


def booking_summary(row, **overrides):
    info = {
        "booking_id": row["id"],
        "patient_name": row["patient_name"],
        "phone": mask_phone(row["phone"]),
        "doctor_id": row["doctor_id"],
        "doctor_name": DOCTORS[row["doctor_id"]]["name"],
        "date": row["date"],
        "weekday": date.fromisoformat(row["date"]).strftime("%A"),
        "start_time": row["start_time"],
        "end_time": row["end_time"],
        "visit_type": row["visit_type"],
        "status": row["status"],
    }
    info.update(overrides)
    return info


def appointment_start(row):
    return datetime.combine(
        date.fromisoformat(row["date"]), time.fromisoformat(row["start_time"]), tzinfo=IST
    )


def get_fee_core(visit_type, days_since_last_visit=None):
    note = "Fees are for the consultation only. Medicines, tests and procedures are charged separately."
    if visit_type == "first_visit":
        return {"visit_type": visit_type, "fee_inr": FEES["first_visit"], "note": note}
    if visit_type == "online":
        return {"visit_type": visit_type, "fee_inr": FEES["online"], "note": note}
    if visit_type == "follow_up":
        if days_since_last_visit is None:
            return {
                "visit_type": visit_type,
                "fee_inr": None,
                "options": {
                    "within 30 days of the last visit": FEES["follow_up_within_30_days"],
                    "more than 30 days after the last visit": FEES["follow_up_after_30_days"],
                },
                "note": note,
            }
        days = int(days_since_last_visit)
        if days < 0:
            raise ValueError("days_since_last_visit cannot be negative.")
        fee = FEES["follow_up_within_30_days"] if days <= 30 else FEES["follow_up_after_30_days"]
        return {"visit_type": visit_type, "days_since_last_visit": days, "fee_inr": fee, "note": note}
    if visit_type == "procedure":
        return {
            "visit_type": visit_type,
            "fee_inr": None,
            "note": "Procedure prices depend on the treatment (see the treatment price list). "
            "The doctor confirms the final plan and cost at the clinic.",
        }
    raise ValueError(f"visit_type must be one of {', '.join(VISIT_TYPES)}")


def book_slot_core(
    full_name,
    phone,
    date_str,
    time_str,
    visit_type,
    doctor,
    reason_brief,
    confirm_same_day=False,
    now=None,
    db_path=None,
):
    now = now or now_ist()

    name = " ".join(str(full_name or "").split())
    if not (2 <= len(name) <= 80) or not re.search(r"[A-Za-z\u0900-\u097F]", name):
        raise ValueError("Please give the patient's full name.")
    phone_n = normalize_phone(phone)
    if not phone_n:
        raise ValueError("Please give a valid 10-digit Indian mobile number.")
    reason = " ".join(str(reason_brief or "").split())[:200]
    if not reason:
        raise ValueError("Please give a brief reason for the visit.")
    if visit_type not in VISIT_TYPES:
        raise ValueError(f"visit_type must be one of {', '.join(VISIT_TYPES)}")
    day = parse_date(date_str)
    start = parse_time(time_str)
    doctor_id = resolve_doctor(doctor)
    candidates = [doctor_id] if doctor_id else list(DOCTORS)

    problem = date_problem(day, now.date())
    if problem:
        return {"booked": False, "reason": problem[0], "message": problem[1]}

    try:
        with transaction(db_path) as conn:
            if not confirm_same_day:
                existing = conn.execute(
                    "SELECT id FROM appointments WHERE phone = ? AND date = ? AND status = 'booked'",
                    (phone_n, day.isoformat()),
                ).fetchall()
                if existing:
                    return {
                        "booked": False,
                        "reason": "already_booked_same_day",
                        "message": "This phone number already has a booking on that day. "
                        "Ask the patient whether they really want a second appointment.",
                    }

            chosen = next((d for d in candidates if start in free_slots(conn, d, day, visit_type, now)), None)
            if chosen is None:
                alternatives = {
                    DOCTORS[d]["name"]: free_slots(conn, d, day, visit_type, now)[:5] for d in candidates
                }
                return {
                    "booked": False,
                    "reason": "slot_not_available",
                    "message": "That time is not free. It may have just been taken, or it is outside the doctor's hours.",
                    "alternatives_same_day": {k: v for k, v in alternatives.items() if v},
                }

            end = fmt_hhmm(to_minutes(start) + SLOT_MINUTES[visit_type])
            booking_id = make_booking_id()
            conn.execute(
                "INSERT INTO appointments (id, doctor_id, date, start_time, end_time, patient_name, phone, "
                "visit_type, reason_brief, status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'booked', ?)",
                (
                    booking_id,
                    chosen,
                    day.isoformat(),
                    start,
                    end,
                    name,
                    phone_n,
                    visit_type,
                    reason,
                    now.isoformat(timespec="seconds"),
                ),
            )
    except sqlite3.IntegrityError:
        return {
            "booked": False,
            "reason": "slot_not_available",
            "message": "That time was just taken by someone else.",
        }

    return {
        "booked": True,
        "booking_id": booking_id,
        "patient_name": name,
        "phone": mask_phone(phone_n),
        "doctor_name": DOCTORS[chosen]["name"],
        "date": day.isoformat(),
        "weekday": day.strftime("%A"),
        "start_time": start,
        "end_time": end,
        "visit_type": visit_type,
        "fee": get_fee_core(visit_type),
        "clinic_address": CLINIC_ADDRESS,
        "clinic_phone": CLINIC_PHONE,
        "cancellation": f"Free cancellation or rescheduling up to {RULES['cancel_free_until_hours_before']} hours before the appointment.",
    }


def find_patient_booking(conn, booking_id, phone, today):
    """Booking ID AND phone must both match. The phone comes from the OTP-verified session."""
    return conn.execute(
        "SELECT * FROM appointments WHERE id = ? AND phone = ? AND status = 'booked' AND date >= ?",
        (str(booking_id or "").strip().upper(), phone, today.isoformat()),
    ).fetchone()


NOT_FOUND = {
    "reason": "not_found",
    "message": "No upcoming booking matches that booking ID for the verified mobile number. "
    f"If the patient has lost the booking ID, they can call the clinic on {CLINIC_PHONE}.",
}


def check_identity(booking_id, phone):
    phone_n = normalize_phone(phone)
    if not phone_n:
        raise ValueError("Please give the 10-digit mobile number used for the booking.")
    if not BOOKING_ID_RE.fullmatch(str(booking_id or "").strip()):
        raise ValueError("Please give the booking ID, which looks like AUR-1A2B3C4D.")
    return phone_n


def change_window_problem(row, now):
    start = appointment_start(row)
    if start <= now:
        return {"reason": "already_past", "message": "That appointment time has already passed."}
    if start - now < FREE_CANCEL_WINDOW:
        return {
            "reason": "too_late_to_change_online",
            "message": f"Changes are free only up to {RULES['cancel_free_until_hours_before']} hours before "
            f"the appointment. Please call the clinic on {CLINIC_PHONE}.",
        }
    return None


def cancel_booking_core(booking_id, phone, now=None, db_path=None):
    now = now or now_ist()
    phone_n = check_identity(booking_id, phone)

    with transaction(db_path) as conn:
        row = find_patient_booking(conn, booking_id, phone_n, now.date())
        if row is None:
            return {"cancelled": False, **NOT_FOUND}
        problem = change_window_problem(row, now)
        if problem:
            return {"cancelled": False, **problem}
        conn.execute("UPDATE appointments SET status = 'cancelled' WHERE id = ?", (row["id"],))

    return {"cancelled": True, "booking": booking_summary(row, status="cancelled")}


def reschedule_booking_core(
    booking_id, phone, new_date, new_time, now=None, db_path=None, confirm_same_day=False
):
    now = now or now_ist()
    phone_n = check_identity(booking_id, phone)
    new_day = parse_date(new_date)
    new_start = parse_time(new_time)

    with transaction(db_path) as conn:
        row = find_patient_booking(conn, booking_id, phone_n, now.date())
        if row is None:
            return {"rescheduled": False, **NOT_FOUND}
        problem = change_window_problem(row, now)
        if problem is None and date_problem(new_day, now.date()):
            reason, message = date_problem(new_day, now.date())
            problem = {"reason": reason, "message": message}
        if problem:
            return {"rescheduled": False, **problem}

        if (
            not confirm_same_day
            and conn.execute(
                "SELECT 1 FROM appointments WHERE phone=? AND date=? AND status='booked' AND id<>?",
                (phone_n, new_day.isoformat(), row["id"]),
            ).fetchone()
        ):
            return {
                "rescheduled": False,
                "reason": "already_booked_same_day",
                "message": "Please confirm a second appointment on this day.",
            }
        slots = free_slots(conn, row["doctor_id"], new_day, row["visit_type"], now, exclude_id=row["id"])
        if new_start not in slots:
            return {
                "rescheduled": False,
                "reason": "slot_not_available",
                "message": f"That time is not free with {DOCTORS[row['doctor_id']]['name']}.",
                "alternatives_same_day": slots[:5],
                "doctor_working_days": working_days(row["doctor_id"]),
            }

        new_end = fmt_hhmm(to_minutes(new_start) + SLOT_MINUTES[row["visit_type"]])
        conn.execute(
            "UPDATE appointments SET date = ?, start_time = ?, end_time = ? WHERE id = ?",
            (new_day.isoformat(), new_start, new_end, row["id"]),
        )

    return {
        "rescheduled": True,
        "old": booking_summary(row),
        "new": booking_summary(
            row,
            date=new_day.isoformat(),
            weekday=new_day.strftime("%A"),
            start_time=new_start,
            end_time=new_end,
        ),
    }
