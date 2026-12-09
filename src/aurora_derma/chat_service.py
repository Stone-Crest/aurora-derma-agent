"""One chat turn, start to finish. The agent (the model with tools) is passed in, so this file has no LLM
dependency and can be tested with a fake agent.

Order of work for each message:
  1. rate limits and session lookup (the server creates the session id, never trusts one it did not issue)
  2. emergency check  -> fixed safety message, the model is not called
  3. a 6-digit code while a code is pending -> verified in Python, the code never reaches the model
  4. otherwise the agent answers, then the output guardrails check the answer
  5. the conversation is saved on the server"""
import re
import threading

from . import config, ratelimit
from .actions import verify_code_action
from .clinic import CLINIC_PHONE, mask_phone, now_ist
from .guardrails import apply_output_checks, emergency_check
from .sessions import create_session, load_session, save_session

VERIFIED_NOTE = "My mobile number has just been verified. Please continue with my request."
CODE_ENTERED_NOTE = "[Verification code entered]"
FALLBACK_MESSAGE = (
    "I'm having trouble responding right now. Please try again in a moment, "
    f"or call the clinic on {CLINIC_PHONE}."
)
CODE_RE = re.compile(r"(?:(?:my\s+)?(?:otp|code)\s*(?:is|:)?\s*)?(\d{6})", re.IGNORECASE)


class RateLimited(Exception):
    pass


_LOCKS = [threading.Lock() for _ in range(64)]


def _lock_for(session_id):
    return _LOCKS[hash(session_id) % len(_LOCKS)]


def _extract_code(message):
    m = CODE_RE.fullmatch(message.strip())
    return m.group(1) if m else None


def _code_failure_message(result):
    reason = result.get("reason")
    if reason == "wrong_code":
        left = result.get("attempts_left", 0)
        return f"That code isn't correct. You have {left} attempt{'s' if left != 1 else ''} left. Please check it and type it again."
    return "That code is no longer valid. Would you like me to send a new one?"


def _remember(session, user_text, answer):
    session.history += [{"role": "user", "content": user_text}, {"role": "assistant", "content": answer}]


def _ask_agent(session, question, agent_fn, now, db_path):
    try:
        result = agent_fn(question, list(session.history[-config.MAX_HISTORY_MESSAGES:]), session, now)
        answer = apply_output_checks(result.answer, question, result.actions, db_path)
    except Exception as e:
        print(f"Agent failed: {e!r}")
        answer = FALLBACK_MESSAGE
    _remember(session, question, answer)
    return answer


def _process(session, message, agent_fn, now, db_path):
    alert = emergency_check(message)
    if alert:
        _remember(session, message, alert)
        return alert

    code = _extract_code(message) if session.pending_phone else None
    if code:
        result = verify_code_action(session, code, now, db_path)
        if result.get("verified"):
            return _ask_agent(session, VERIFIED_NOTE, agent_fn, now, db_path)
        reply = _code_failure_message(result)
        _remember(session, CODE_ENTERED_NOTE, reply)          # the digits are never stored
        return reply

    return _ask_agent(session, message, agent_fn, now, db_path)


def handle_chat(message, session_id, ip, agent_fn, now=None, db_path=None):
    now = now or now_ist()
    message = " ".join(str(message or "").split())[:config.MAX_MESSAGE_CHARS]
    if not message:
        raise ValueError("Message is empty.")

    if ip and not ratelimit.chat_limiter.allow(f"chat-ip:{ip}", config.CHAT_PER_IP_PER_MINUTE, 60):
        raise RateLimited("Too many messages from this address.")

    session = load_session(session_id, db_path) if session_id else None
    if session is None:                                       # unknown or missing id: issue a fresh one
        session = create_session(now, db_path)
    if not ratelimit.chat_limiter.allow(f"chat-session:{session.id}", config.CHAT_PER_SESSION_PER_MINUTE, 60):
        raise RateLimited("Too many messages in this chat.")

    with _lock_for(session.id):
        session = load_session(session.id, db_path) or session   # re-read inside the lock
        session.ip = ip
        answer = _process(session, message, agent_fn, now, db_path)
        save_session(session, now, db_path)

    verified = session.is_verified(now)
    return {"answer": answer, "session_id": session.id, "verified": verified,
            "phone_masked": mask_phone(session.verified_phone) if verified else None}
