"""Chat is separated from consent and verification. Model calls have no write tools."""

import re
import threading
import unicodedata

from . import config, ratelimit
from . import workflow as wf
from .clinic import CLINIC_PHONE, mask_phone, now_ist
from .guardrails import apply_output_checks, emergency_check
from .sessions import create_session, load_session, save_session

FALLBACK_MESSAGE = (
    "I'm having trouble responding right now. Please try again in a moment, or call the clinic on "
    + CLINIC_PHONE
    + "."
)
CODE_WARNING = "For privacy, enter codes only in the verification field. Do not send codes in chat."
_LOCKS = [threading.Lock() for _ in range(64)]


class RateLimited(Exception):
    pass


def _lock_for(sid):
    return _LOCKS[hash(sid) % len(_LOCKS)]


def sensitive(text):
    text = unicodedata.normalize("NFKC", text)
    text = re.sub(r"\b\d{4}-\d\d-\d\d\b", "", text)
    return bool(re.search(r"\d(?:[ .\-]?\d){5,}|(?:otp|code|ओटीपी)\D{0,12}\d", text, re.I))


def response(s, answer, now):
    verified = s.is_verified(now)
    f = s.flow
    step = f.get("step", "chat")
    return dict(
        answer=answer,
        session_id=s.id,
        verified=verified,
        phone_masked=mask_phone(s.verified_phone) if verified else None,
        step=step,
        choices=f.get("choices", []),
        token=f.get("token") if step in ("review", "otp", "second") else None,
        demo_code=config.DEMO_OTP_CODE if step == "otp" and config.OTP_MODE == "demo" else None,
    )


def _limit(ip, sid):
    if ip and not ratelimit.chat_limiter.allow("chat-ip:" + ip, config.CHAT_PER_IP_PER_MINUTE, 60):
        raise RateLimited
    if sid and not ratelimit.chat_limiter.allow(
        "chat-session:" + sid, config.CHAT_PER_SESSION_PER_MINUTE, 60
    ):
        raise RateLimited


def _process(s, message, agent_fn, now, path):
    if wf.expired(s, now):
        wf.discard(s)
    if message == wf.STOP:
        wf.discard(s)
        return "Request cleared. Existing appointments are unchanged."
    if s.flow.get("step") == "receipt":
        wf.discard(s)
    is_reference = s.flow.get("step") == "id" and re.fullmatch(r"AUR-[0-9a-fA-F]{8}", message, re.I)
    if sensitive(message) and s.flow.get("step") != "phone" and not is_reference:
        return CODE_WARNING
    if s.flow:
        return wf.advance(s, message, now, path)
    op = wf.START.get(message)
    if op:
        return wf.begin(s, op, now)
    try:
        result = agent_fn(message, list(s.history[-config.MAX_HISTORY_MESSAGES :]), s, now)
        if result.intent in ("book", "move", "cancel"):
            return wf.begin(s, result.intent, now)
        answer = apply_output_checks(result.answer, message, set(), path)
    except Exception as exc:
        print("Assistant unavailable:", type(exc).__name__)
        answer = FALLBACK_MESSAGE
    s.history += [{"role": "user", "content": message}, {"role": "assistant", "content": answer}]
    return answer


def handle_chat(message, session_id, ip, agent_fn, now=None, db_path=None):
    now = now or now_ist()
    raw = " ".join(str(message or "").split())
    if not raw:
        raise ValueError("Message is empty.")
    alert = emergency_check(raw)
    if alert:
        # No dependency on the model, retrieval, database or rate limiter.
        return dict(
            answer=alert, session_id=session_id or "", verified=False, phone_masked=None, step="alert"
        )
    _limit(ip, None)
    s = load_session(session_id, db_path, now) if session_id else None
    if s is None:
        s = create_session(now, db_path)
    _limit(None, s.id)
    with _lock_for(s.id):
        s = load_session(s.id, db_path, now)
        if not s:
            raise ValueError("Session expired.")
        s.ip = ip
        msg = raw[: config.MAX_MESSAGE_CHARS]
        answer = _process(s, msg, agent_fn, now, db_path)
        save_session(s, now, db_path)
        return response(s, answer, now)


def decide(sid, token, code, ip, now=None, db_path=None):
    _limit(ip, sid)
    with _lock_for(sid):
        now = now or now_ist()
        s = load_session(sid, db_path, now)
        if not s:
            raise ValueError("Session expired. Start a new chat.")
        s.ip = ip
        answer = wf.authorize(s, token, code, now, db_path)
        return response(s, answer, now)
