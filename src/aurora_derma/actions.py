"""The actions the agent may take for a patient. This is where verification is enforced, in code.

- The phone number used for booking, cancelling and rescheduling is the session's OTP-verified number.
  The model cannot supply a different one.
- Without a verified number these actions return an error and change nothing."""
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
        return {"sent": False, "reason": "invalid_phone",
                "message": "That does not look like a valid 10-digit Indian mobile number."}
    if not ratelimit.otp_limiter.allow(f"otp-session:{session.id}", config.OTP_MAX_PER_SESSION_PER_HOUR, 3600):
        return {"sent": False, "reason": "too_many_requests",
                "message": "Too many verification codes were requested in this chat. Please try again later or call the clinic."}
    if session.ip and not ratelimit.otp_limiter.allow(f"otp-ip:{session.ip}", config.OTP_MAX_PER_IP_PER_HOUR, 3600):
        return {"sent": False, "reason": "too_many_requests",
                "message": "Too many verification codes were requested. Please try again later or call the clinic."}

    result = otp.send_otp(phone_n, session.id, session.ip, now, db_path)
    if result.get("sent"):
        session.pending_phone = phone_n
        if session.verified_phone and session.verified_phone != phone_n:
            _reset_verification(session)          # a new number must be verified again
    return result


def verify_code_action(session, code, now=None, db_path=None):
    now = now or now_ist()
    if not session.pending_phone:
        return {"verified": False, "reason": "no_code"}
    result = otp.verify_otp(session.pending_phone, code, now, db_path)
    if result.get("verified"):
        session.verified_phone = session.pending_phone
        session.verified_until = int(now.timestamp()) + config.VERIFIED_SESSION_MINUTES * 60
        session.pending_phone = None
    elif result.get("reason") in ("expired", "no_code", "too_many_attempts", "invalid_phone"):
        session.pending_phone = None              # that code is dead; a new one must be requested
    return result


def not_verified():
    return {"error": "phone_not_verified",
            "message": "The patient's mobile number is not verified yet. Ask for their 10-digit mobile number, "
                       "call send_otp, and wait for them to enter the code. Then try again."}


def book_action(session, full_name, date_str, time_str, visit_type, doctor, reason_brief,
                confirm_same_day=False, now=None, db_path=None):
    if not session.is_verified(now):
        return not_verified()
    return book_slot_core(full_name, session.verified_phone, date_str, time_str, visit_type, doctor,
                          reason_brief, confirm_same_day, now=now, db_path=db_path)


def cancel_action(session, booking_id, now=None, db_path=None):
    if not session.is_verified(now):
        return not_verified()
    return cancel_booking_core(booking_id, session.verified_phone, now=now, db_path=db_path)


def reschedule_action(session, booking_id, new_date, new_time, now=None, db_path=None):
    if not session.is_verified(now):
        return not_verified()
    return reschedule_booking_core(booking_id, session.verified_phone, new_date, new_time,
                                   now=now, db_path=db_path)
