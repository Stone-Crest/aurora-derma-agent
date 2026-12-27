"""One whole chat turn with a fake agent: code interception, emergency bypass, output checks, rate limits."""

import os
import tempfile
from datetime import datetime, timedelta

from aurora_derma import config, ratelimit
from aurora_derma.chat_service import (
    CODE_WARNING,
    FALLBACK_MESSAGE,
    RateLimited,
    decide,
    handle_chat,
)
from aurora_derma.clinic import IST
from aurora_derma.db import get_conn, init_db
from aurora_derma.guardrails import NO_PRESCRIBING_MESSAGE, UNVERIFIED_ACTION_MESSAGE
from aurora_derma.runtime import AgentResult
from aurora_derma.sessions import load_session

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
    assert (
        forged["session_id"] != "attacker-chosen-session-id-123456"
        and forged["session_id"] != first["session_id"]
    )
    again = handle_chat("hi again", first["session_id"], "1.1.1.1", agent, NOW, db)
    assert again["session_id"] == first["session_id"]
    assert [m["content"] for m in load_session(first["session_id"], db, NOW).history] == [
        "hi",
        "Hello",
        "hi again",
        "Hello",
    ]


def review(db):
    agent = FakeAgent(lambda *args: AgentResult("", intent="book"))
    r = {"session_id": None}
    for t in ("I need a visit", "First visit", "verma", "2026-11-04", "17:30", "Sample User", "acne", PHONE):
        r = handle_chat(t, r["session_id"], None, agent, NOW, db)
    assert r["step"] == "review" and len(agent.questions) == 1
    return r


def test_booking_flow_with_otp_through_the_chat():
    db = fresh_db()
    r = review(db)
    sid, token = r["session_id"], r["token"]
    with get_conn(db) as c:
        assert c.execute("SELECT COUNT(*) FROM appointments").fetchone()[0] == 0
    assert decide(sid, token, None, None, NOW, db)["step"] == "otp"
    bad = decide(sid, token, "000000", None, NOW, db)
    assert "4 attempts" in bad["answer"] and not bad["verified"]
    ok = decide(sid, token, "123456", None, NOW, db)
    assert ok["verified"] and ok["phone_masked"] == "XXXXXX3210" and "AUR-" in ok["answer"]
    assert ok == decide(sid, token, "123456", None, NOW, db)
    assert load_session(sid, db, NOW).history == []
    with get_conn(db) as c:
        assert [tuple(x) for x in c.execute("SELECT phone,status FROM appointments")] == [(PHONE, "booked")]


def test_six_digits_never_sent_to_model():
    db = fresh_db()
    agent = FakeAgent(lambda *args: AgentResult("Got it"))
    r = handle_chat("123456", None, None, agent, NOW, db)
    assert agent.questions == [] and r["answer"] == CODE_WARNING


def test_code_phrases_are_intercepted():
    agent = FakeAgent(lambda *args: AgentResult("ok"))
    db = fresh_db()
    r = review(db)
    sid = r["session_id"]
    decide(sid, r["token"], None, None, NOW, db)
    for phrase in ("123456", "my code is 123456", "otp: 123456", "Code 123456", "My OTP is 123456."):
        assert handle_chat(phrase, sid, None, agent, NOW, db)["answer"] == CODE_WARNING
    assert agent.questions == [] and load_session(sid, db, NOW).history == []


def test_expired_code_clears_pending_state():
    db = fresh_db()
    r = review(db)
    sid = r["session_id"]
    decide(sid, r["token"], None, None, NOW, db)
    late = NOW + timedelta(minutes=10)
    assert raises(ValueError, lambda: decide(sid, r["token"], "123456", None, late, db))
    handle_chat("Discard request", sid, None, None, late, db)
    assert not load_session(sid, db, late).pending_phone


def test_emergency_message_skips_the_model():
    db = fresh_db()
    agent = FakeAgent(lambda q, h, s, n: AgentResult("should not be called"))
    for text in (
        "I have swelling on my lips and can't breathe",
        "mujhe saans nahi aa rahi",
        "my face is swollen after the new tablet",
        "chemical burn on my arm",
    ):
        r = handle_chat(text, None, "1.1.1.1", agent, NOW, db)
        assert "call 112" in r["answer"], text
    mole = handle_chat("my mole is bleeding", None, "1.1.1.1", agent, NOW, db)
    assert "priority visit" in mole["answer"]
    normal = handle_chat(
        "I have a painful pimple", None, "1.1.1.1", FakeAgent(lambda q, h, s, n: AgentResult("ok")), NOW, db
    )
    assert normal["answer"] == "ok"
    assert agent.questions == []


def test_output_checks_are_applied_to_the_model_answer():
    db = fresh_db()
    r = handle_chat(
        "book me",
        None,
        "1.1.1.1",
        FakeAgent(lambda q, h, s, n: AgentResult("Your appointment is confirmed for 5 PM!")),
        NOW,
        db,
    )
    assert r["answer"] == UNVERIFIED_ACTION_MESSAGE
    r = handle_chat(
        "book me",
        None,
        "1.1.1.1",
        FakeAgent(lambda q, h, s, n: AgentResult("Your appointment is confirmed for 5 PM!", {"booked"})),
        NOW,
        db,
    )
    assert r["answer"] == UNVERIFIED_ACTION_MESSAGE
    r = handle_chat(
        "rash",
        None,
        "1.1.1.1",
        FakeAgent(lambda q, h, s, n: AgentResult("Use clobetasol cream twice a day")),
        NOW,
        db,
    )
    assert r["answer"] == NO_PRESCRIBING_MESSAGE
    r = handle_chat(
        "rash", None, "1.1.1.1", FakeAgent(lambda q, h, s, n: AgentResult("Apply 0.05 mg daily")), NOW, db
    )
    assert r["answer"] == NO_PRESCRIBING_MESSAGE


def test_agent_crash_gives_a_polite_fallback_and_keeps_the_session():
    db = fresh_db()

    def boom(q, h, s, n):
        raise RuntimeError("model exploded")

    r = handle_chat("hello", None, "1.1.1.1", FakeAgent(boom), NOW, db)
    assert r["answer"] == FALLBACK_MESSAGE and load_session(r["session_id"], db, NOW) is not None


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
    assert len(load_session(sid, db, NOW).history) <= config.STORED_HISTORY_MESSAGES
