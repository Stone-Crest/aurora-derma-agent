"""One whole chat turn with a fake agent: code interception, emergency bypass, output checks, rate limits."""
import os
import tempfile
from datetime import datetime, timedelta

from aurora_derma import config, ratelimit
from aurora_derma.actions import book_action, send_otp_action
from aurora_derma.chat_service import (CODE_ENTERED_NOTE, FALLBACK_MESSAGE, VERIFIED_NOTE, RateLimited,
                                       handle_chat)
from aurora_derma.clinic import IST
from aurora_derma.db import get_conn, init_db
from aurora_derma.guardrails import NO_PRESCRIBING_MESSAGE, UNVERIFIED_ACTION_MESSAGE
from aurora_derma.runtime import AgentResult
from aurora_derma.sessions import load_session, save_session

NOW = datetime(2026, 11, 2, 9, 0, tzinfo=IST)
PHONE = "9876543210"


def fresh_db():
    path = os.path.join(tempfile.mkdtemp(), "t.db")
    init_db(path)
    ratelimit.otp_limiter.clear()
    ratelimit.chat_limiter.clear()
    config.OTP_MODE = "demo"
    return path


class FakeAgent:
    """Stands in for the model. `script(question, history, session)` returns an AgentResult."""
    def __init__(self, script):
        self.script, self.questions = script, []

    def __call__(self, question, history, session, now):
        self.questions.append(question)
        return self.script(question, history, session, now)


def raises(exc, fn):
    try:
        fn()
    except exc:
        return True
    return False


def test_unknown_session_id_gets_a_fresh_server_issued_id():
    db = fresh_db()
    agent = FakeAgent(lambda q, h, s, n: AgentResult("Hello"))
    first = handle_chat("hi", None, "1.1.1.1", agent, NOW, db)
    forged = handle_chat("hi", "attacker-chosen-session-id-123456", "1.1.1.1", agent, NOW, db)
    assert forged["session_id"] != "attacker-chosen-session-id-123456" and forged["session_id"] != first["session_id"]
    again = handle_chat("hi again", first["session_id"], "1.1.1.1", agent, NOW, db)
    assert again["session_id"] == first["session_id"]
    assert [m["content"] for m in load_session(first["session_id"], db).history] == ["hi", "Hello", "hi again", "Hello"]


def test_booking_flow_with_otp_through_the_chat():
    db = fresh_db()

    def script(question, history, session, now):
        if question == "yes, book it":                         # patient said yes: the model asks for a code
            r = send_otp_action(session, PHONE, now, db)
            return AgentResult(f"I sent a code. Demo code: {r['demo_code']}")
        if question == VERIFIED_NOTE:                          # number verified: the model books
            r = book_action(session, "Rahul Sharma", "2026-11-04", "17:30", "first_visit", "verma", "acne", now=now, db_path=db)
            return AgentResult(f"Booked! ID {r['booking_id']}.", {"booked"} if r.get("booked") else set())
        return AgentResult("Which date?")

    agent = FakeAgent(script)
    r1 = handle_chat("yes, book it", None, "1.1.1.1", agent, NOW, db)
    sid = r1["session_id"]
    assert not r1["verified"]

    wrong = handle_chat("000000", sid, "1.1.1.1", agent, NOW, db)
    assert "isn't correct" in wrong["answer"] and "4 attempts" in wrong["answer"] and not wrong["verified"]
    assert agent.questions == ["yes, book it"]                  # the code never reached the model

    ok = handle_chat("123456", sid, "1.1.1.1", agent, NOW, db)
    assert ok["verified"] and ok["phone_masked"] == "XXXXXX3210" and "Booked! ID AUR-" in ok["answer"]
    assert agent.questions == ["yes, book it", VERIFIED_NOTE]

    history = load_session(sid, db).history
    assert not any("123456" in m["content"] and m["role"] == "user" for m in history)     # raw code is not stored
    assert CODE_ENTERED_NOTE in [m["content"] for m in history]
    with get_conn(db) as conn:
        row = conn.execute("SELECT phone, status FROM appointments").fetchone()
    assert (row["phone"], row["status"]) == (PHONE, "booked")


def test_six_digits_without_a_pending_code_go_to_the_model():
    db = fresh_db()
    agent = FakeAgent(lambda q, h, s, n: AgentResult("Got it"))
    handle_chat("123456", None, "1.1.1.1", agent, NOW, db)
    assert agent.questions == ["123456"]


def test_code_phrases_are_accepted():
    agent = FakeAgent(lambda q, h, s, n: AgentResult("ok"))
    for phrase in ("123456", "my code is 123456", "otp: 123456", "Code 123456"):
        db = fresh_db()
        sid = handle_chat("hello", None, "1.1.1.1", agent, NOW, db)["session_id"]
        session = load_session(sid, db)
        send_otp_action(session, PHONE, NOW, db)
        save_session(session, NOW, db)
        assert handle_chat(phrase, sid, "1.1.1.1", agent, NOW, db)["verified"], phrase


def test_expired_code_clears_pending_state():
    db = fresh_db()
    agent = FakeAgent(lambda q, h, s, n: AgentResult("ok"))
    sid = handle_chat("hello", None, "1.1.1.1", agent, NOW, db)["session_id"]
    s = load_session(sid, db)
    send_otp_action(s, PHONE, NOW, db)
    save_session(s, NOW, db)
    late = NOW + timedelta(minutes=10)
    r = handle_chat("123456", sid, "1.1.1.1", agent, late, db)
    assert "no longer valid" in r["answer"] and load_session(sid, db).pending_phone is None


def test_emergency_message_skips_the_model():
    db = fresh_db()
    agent = FakeAgent(lambda q, h, s, n: AgentResult("should not be called"))
    for text in ("I have swelling on my lips and can't breathe", "mujhe saans nahi aa rahi",
                 "my face is swollen after the new tablet", "chemical burn on my arm"):
        r = handle_chat(text, None, "1.1.1.1", agent, NOW, db)
        assert "call 112" in r["answer"], text
    mole = handle_chat("my mole is bleeding", None, "1.1.1.1", agent, NOW, db)
    assert "priority visit" in mole["answer"]
    normal = handle_chat("I have a painful pimple", None, "1.1.1.1", FakeAgent(lambda q, h, s, n: AgentResult("ok")), NOW, db)
    assert normal["answer"] == "ok"
    assert agent.questions == []


def test_output_checks_are_applied_to_the_model_answer():
    db = fresh_db()
    r = handle_chat("book me", None, "1.1.1.1", FakeAgent(lambda q, h, s, n: AgentResult("Your appointment is confirmed for 5 PM!")), NOW, db)
    assert r["answer"] == UNVERIFIED_ACTION_MESSAGE
    r = handle_chat("book me", None, "1.1.1.1",
                    FakeAgent(lambda q, h, s, n: AgentResult("Your appointment is confirmed for 5 PM!", {"booked"})), NOW, db)
    assert "confirmed" in r["answer"]
    r = handle_chat("rash", None, "1.1.1.1", FakeAgent(lambda q, h, s, n: AgentResult("Use clobetasol cream twice a day")), NOW, db)
    assert r["answer"] == NO_PRESCRIBING_MESSAGE
    r = handle_chat("rash", None, "1.1.1.1", FakeAgent(lambda q, h, s, n: AgentResult("Apply 0.05 mg daily")), NOW, db)
    assert r["answer"] == NO_PRESCRIBING_MESSAGE


def test_agent_crash_gives_a_polite_fallback_and_keeps_the_session():
    db = fresh_db()

    def boom(q, h, s, n):
        raise RuntimeError("model exploded")

    r = handle_chat("hello", None, "1.1.1.1", FakeAgent(boom), NOW, db)
    assert r["answer"] == FALLBACK_MESSAGE and load_session(r["session_id"], db) is not None


def test_rate_limits():
    db = fresh_db()
    agent = FakeAgent(lambda q, h, s, n: AgentResult("ok"))
    sid = handle_chat("hi", None, "2.2.2.2", agent, NOW, db)["session_id"]
    for _ in range(config.CHAT_PER_SESSION_PER_MINUTE - 1):
        handle_chat("hi", sid, "2.2.2.2", agent, NOW, db)
    assert raises(RateLimited, lambda: handle_chat("hi", sid, "2.2.2.2", agent, NOW, db))
    ratelimit.chat_limiter.clear()
    for i in range(config.CHAT_PER_IP_PER_MINUTE):
        handle_chat("hi", None, "3.3.3.3", agent, NOW, db)
    assert raises(RateLimited, lambda: handle_chat("hi", None, "3.3.3.3", agent, NOW, db))


def test_message_handling():
    db = fresh_db()
    seen = []
    agent = FakeAgent(lambda q, h, s, n: (seen.append(q), AgentResult("ok"))[1])
    assert raises(ValueError, lambda: handle_chat("   ", None, "1.1.1.1", agent, NOW, db))
    handle_chat("x" * 5000, None, "1.1.1.1", agent, NOW, db)
    assert len(seen[0]) == config.MAX_MESSAGE_CHARS


def test_only_recent_history_is_sent_to_the_model():
    db = fresh_db()
    lengths = []
    agent = FakeAgent(lambda q, h, s, n: (lengths.append(len(h)), AgentResult("ok"))[1])
    sid = handle_chat("m0", None, "1.1.1.1", agent, NOW, db)["session_id"]
    for i in range(1, 40):
        ratelimit.chat_limiter.clear()
        handle_chat(f"m{i}", sid, "1.1.1.1", agent, NOW, db)
    assert max(lengths) <= config.MAX_HISTORY_MESSAGES
    assert len(load_session(sid, db).history) <= config.STORED_HISTORY_MESSAGES
