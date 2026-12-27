"""The actions the agent may take for a patient. This is where verification is enforced, in code.

- The phone number used for booking, cancelling and rescheduling is the session's OTP-verified number.
  The model cannot supply a different one.
- Without a verified number these actions return an error and change nothing."""

import re

from . import config, otp, ratelimit
from .bookings import book_slot_core, cancel_booking_core, reschedule_booking_core
from .clinic import normalize_phone, now_ist


def _reset_verification(session):
    session.verified_phone = None
    session.verified_until = 0


def send_otp_action(session, phone, now=None, db_path=None):
    now = now or now_ist()
    phone_n = normalize_phone(phone)
    if not phone_n:
        return {
            "sent": False,
            "reason": "invalid_phone",
            "message": "That does not look like a valid 10-digit Indian mobile number.",
        }
    if not ratelimit.otp_limiter.allow(
        f"otp-session:{session.id}", config.OTP_MAX_PER_SESSION_PER_HOUR, 3600
    ):
        return {
            "sent": False,
            "reason": "too_many_requests",
            "message": "Too many verification codes were requested in this chat. Please try again later or call the clinic.",
        }
    if session.ip and not ratelimit.otp_limiter.allow(
        f"otp-ip:{session.ip}", config.OTP_MAX_PER_IP_PER_HOUR, 3600
    ):
        return {
            "sent": False,
            "reason": "too_many_requests",
            "message": "Too many verification codes were requested. Please try again later or call the clinic.",
        }

    result = otp.send_otp(phone_n, session.id, session.ip, now, db_path)
    if result.get("sent"):
        session.pending_phone = phone_n
        if session.verified_phone and session.verified_phone != phone_n:
            _reset_verification(session)  # a new number must be verified again
    return result


def verify_code_action(session, code, now=None, db_path=None):
    now = now or now_ist()
    if not session.pending_phone:
        return {"verified": False, "reason": "no_code"}
    result = otp.verify_otp(session.pending_phone, code, now, db_path, session_id=session.id)
    if result.get("verified"):
        session.verified_phone = session.pending_phone
        session.verified_until = int(now.timestamp()) + config.VERIFIED_SESSION_MINUTES * 60
        session.pending_phone = None
    elif result.get("reason") in ("expired", "no_code", "too_many_attempts", "invalid_phone"):
        session.pending_phone = None  # that code is dead; a new one must be requested
    return result


def not_verified():
    return {
        "error": "phone_not_verified",
        "message": "The patient's mobile number is not verified yet. Ask for their 10-digit mobile number, "
        "call send_otp, and wait for them to enter the code. Then try again.",
    }


PLACEHOLDERS = {
    "",
    "-",
    "--",
    "?",
    "na",
    "n/a",
    "none",
    "null",
    "nil",
    "unknown",
    "not specified",
    "unspecified",
    "not provided",
    "not given",
    "tbd",
    "patient",
    "name",
    "reason",
}


def missing_booking_details(full_name, reason_brief):
    """What the patient has not really told us yet (placeholders the model might make up count as missing)."""
    missing = []
    name = " ".join(str(full_name or "").split())
    if name.lower() in PLACEHOLDERS or len(name) < 2 or not re.search(r"[A-Za-z\u0900-\u097F]", name):
        missing.append("the patient's full name")
    if " ".join(str(reason_brief or "").split()).lower() in PLACEHOLDERS:
        missing.append("a brief reason for the visit")
    return missing


def book_action(
    session,
    full_name,
    date_str,
    time_str,
    visit_type,
    doctor,
    reason_brief,
    confirm_same_day=False,
    now=None,
    db_path=None,
):
    if not session.is_verified(now):
        return not_verified()
    missing = missing_booking_details(full_name, reason_brief)
    if missing:
        return {
            "booked": False,
            "reason": "missing_details",
            "missing": missing,
            "message": "Ask the patient only for "
            + " and ".join(missing)
            + ", and do not guess or invent it. "
            "When they answer, call book_slot again. Their mobile number is still verified, "
            "so do not send another code.",
        }
    return book_slot_core(
        full_name,
        session.verified_phone,
        date_str,
        time_str,
        visit_type,
        doctor,
        reason_brief,
        confirm_same_day,
        now=now,
        db_path=db_path,
    )


def cancel_action(session, booking_id, now=None, db_path=None):
    if not session.is_verified(now):
        return not_verified()
    return cancel_booking_core(booking_id, session.verified_phone, now=now, db_path=db_path)


def reschedule_action(
    session, booking_id, new_date, new_time, now=None, db_path=None, confirm_same_day=False
):
    if not session.is_verified(now):
        return not_verified()
    return reschedule_booking_core(
        booking_id,
        session.verified_phone,
        new_date,
        new_time,
        now=now,
        db_path=db_path,
        confirm_same_day=confirm_same_day,
    )
