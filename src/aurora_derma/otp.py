"""Mobile number verification by one-time code.

Rules: 6 digits from `secrets`, stored only as an HMAC hash, valid 5 minutes, one use, 5 wrong tries,
a cooldown between sends and a per-phone hourly limit.
In demo mode no SMS is sent and the code is fixed (config.DEMO_OTP_CODE)."""

import hashlib
import hmac
import re
import secrets

from . import config
from .clinic import CLINIC_NAME, mask_phone, normalize_phone, now_ist
from .db import transaction

_sms_sender = None


def register_sms_sender(fn):
    """fn(phone_10_digits, text) must send the SMS and raise an exception if it fails.
    Add your provider here (MSG91, Fast2SMS, Twilio...) when you leave demo mode."""
    global _sms_sender
    _sms_sender = fn


def _hash(phone, code):
    return hmac.new(config.OTP_SECRET.encode(), f"{phone}:{code}".encode(), hashlib.sha256).hexdigest()


def _deliver(phone, code):
    if config.OTP_MODE == "demo":
        return
    if _sms_sender is None:
        raise RuntimeError("OTP_MODE is 'sms' but no SMS sender is registered.")
    _sms_sender(
        phone, f"Your {CLINIC_NAME} verification code is {code}. It is valid for 5 minutes. Do not share it."
    )


def send_otp(phone, session_id=None, ip=None, now=None, db_path=None):
    now = now or now_ist()
    phone_n = normalize_phone(phone)
    if not phone_n:
        return {
            "sent": False,
            "reason": "invalid_phone",
            "message": "That does not look like a valid 10-digit Indian mobile number.",
        }
    ts = int(now.timestamp())

    with transaction(db_path) as conn:
        recent = conn.execute(
            "SELECT created_at FROM otp_codes WHERE phone = ? AND created_at > ? ORDER BY created_at DESC",
            (phone_n, ts - 3600),
        ).fetchall()
        if recent and ts - recent[0]["created_at"] < config.OTP_COOLDOWN_SECONDS:
            wait = config.OTP_COOLDOWN_SECONDS - (ts - recent[0]["created_at"])
            return {
                "sent": False,
                "reason": "cooldown",
                "retry_after_seconds": wait,
                "message": f"A code was sent a moment ago. Please wait {wait} seconds before asking for another.",
            }
        if len(recent) >= config.OTP_MAX_SENDS_PER_HOUR:
            return {
                "sent": False,
                "reason": "too_many_requests",
                "message": "Too many codes have been requested for this number. Please try again in an hour "
                "or call the clinic.",
            }

        code = config.DEMO_OTP_CODE if config.OTP_MODE == "demo" else f"{secrets.randbelow(1_000_000):06d}"
        conn.execute("UPDATE otp_codes SET used = 1 WHERE phone = ? AND used = 0", (phone_n,))
        cur = conn.execute(
            "INSERT INTO otp_codes (phone, code_hash, expires_at, created_at, ip, session_id) VALUES (?, ?, ?, ?, ?, ?)",
            (phone_n, _hash(phone_n, code), ts + config.OTP_TTL_SECONDS, ts, ip, session_id),
        )
        row_id = cur.lastrowid

    try:
        _deliver(phone_n, code)
    except Exception as e:
        print("OTP delivery failed:", type(e).__name__)
        with transaction(db_path) as conn:
            conn.execute("UPDATE otp_codes SET used = 1 WHERE id = ?", (row_id,))
        return {
            "sent": False,
            "reason": "delivery_failed",
            "message": "The code could not be sent right now. Please try again or call the clinic.",
        }

    result = {"sent": True, "phone": mask_phone(phone_n), "expires_in_minutes": config.OTP_TTL_SECONDS // 60}
    if config.OTP_MODE == "demo":
        result.update({"demo_mode": True, "demo_code": config.DEMO_OTP_CODE})
    return result


def verify_otp(phone, code, now=None, db_path=None, *, session_id):
    now = now or now_ist()
    phone_n = normalize_phone(phone)
    code = re.sub(r"\D", "", str(code or ""))
    ts = int(now.timestamp())
    if not phone_n:
        return {"verified": False, "reason": "invalid_phone"}

    with transaction(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM otp_codes WHERE phone = ? AND session_id = ? AND used = 0 ORDER BY id DESC LIMIT 1",
            (phone_n, session_id),
        ).fetchone()
        if row is None:
            return {"verified": False, "reason": "no_code"}
        if ts >= row["expires_at"]:
            conn.execute("UPDATE otp_codes SET used = 1 WHERE id = ?", (row["id"],))
            return {"verified": False, "reason": "expired"}
        if row["attempts"] >= config.OTP_MAX_ATTEMPTS:
            conn.execute("UPDATE otp_codes SET used = 1 WHERE id = ?", (row["id"],))
            return {"verified": False, "reason": "too_many_attempts"}

        conn.execute("UPDATE otp_codes SET attempts = attempts + 1 WHERE id = ?", (row["id"],))
        if hmac.compare_digest(row["code_hash"], _hash(phone_n, code)):
            conn.execute("UPDATE otp_codes SET used = 1 WHERE id = ?", (row["id"],))
            return {"verified": True, "phone": phone_n}

        left = config.OTP_MAX_ATTEMPTS - (row["attempts"] + 1)
        if left <= 0:
            conn.execute("UPDATE otp_codes SET used = 1 WHERE id = ?", (row["id"],))
            return {"verified": False, "reason": "too_many_attempts"}
        return {"verified": False, "reason": "wrong_code", "attempts_left": left}


def configure_sms():
    """Register the optional Twilio REST transport. No network request until confirmation."""
    import os

    import httpx

    sid = os.getenv("TWILIO_ACCOUNT_SID", "")
    token = os.getenv("TWILIO_AUTH_TOKEN", "")
    sender = os.getenv("TWILIO_FROM", "")
    if not re.fullmatch(r"AC[0-9a-fA-F]{32}", sid) or not token or not sender:
        raise RuntimeError("Configure TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN and TWILIO_FROM first.")

    def send(phone, text):
        r = httpx.post(
            f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json",
            auth=(sid, token),
            data={"From": sender, "To": "+91" + phone, "Body": text},
            timeout=10,
        )
        r.raise_for_status()
        result = r.json()
        if not result.get("sid") or result.get("status") in ("failed", "undelivered"):
            raise RuntimeError("SMS rejected")

    register_sms_sender(send)
