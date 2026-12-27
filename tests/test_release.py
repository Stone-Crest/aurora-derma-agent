"""Regression tests for privacy, consent, failure handling and deployment."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from aurora_derma import (
    api,
    bookings,
    chat_service,
    clinic,
    config,
    guardrails,
    otp,
    ratelimit,
    sessions,
    workflow,
)
from aurora_derma.db import get_conn, init_db
from aurora_derma.runtime import AgentResult

NOW = datetime(2026, 11, 2, 9, tzinfo=clinic.IST)
PHONE = "9876543210"


@pytest.fixture
def db(tmp_path, monkeypatch):
    path = str(tmp_path / "release.db")
    for k, v in dict(
        DB_PATH=path, OTP_MODE="demo", ASSISTANT_MODE="preview", CHATBOT_API_KEY="", ADMIN_KEY=""
    ).items():
        monkeypatch.setattr(config, k, v)
    monkeypatch.setattr(otp, "_sms_sender", None)
    ratelimit.chat_limiter.clear()
    ratelimit.otp_limiter.clear()
    init_db(path)
    return path


def draft(db, phone=PHONE):
    sid = None
    for text in [
        "Book an appointment",
        "First visit",
        "verma",
        "2026-11-04",
        "17:30",
        "Demo User",
        "skin",
        phone,
    ]:
        result = chat_service.handle_chat(text, sid, None, None, NOW, db)
        sid = result["session_id"]
    assert result["step"] == "review"
    return sid, result["token"]


@pytest.mark.parametrize(
    "text",
    [
        "I can’t breathe",
        "I can't breathe",
        "मुझे सांस नहीं आ रही है",
        "मुझे साँस लेने में दिक्कत है",
        "I am gasping for air",
        "mujhe saans nahi aa rahi",
        "I have no difficulty breathing but my face is swollen",
    ],
)
def test_escalation_even_on_cold_start(db, text, monkeypatch):
    monkeypatch.setattr(config, "ASSISTANT_MODE", "openai")
    monkeypatch.setattr(api, "INDEX", None)
    r = TestClient(api.app).post("/chat", json={"message": text})
    assert r.status_code == 200 and "112" in r.json()["answer"]


def test_explicit_negation():
    assert not guardrails.emergency_check("I have no difficulty breathing")


@pytest.mark.parametrize(
    "claim",
    [
        "Aapki appointment confirm ho gayi hai.",
        "You're all set for 5 PM. See you then!",
        "बुकिंग कन्फर्म हो गई है",
        "Cancelled!",
        "Booked",
        "Appointment AUR-12345678",
    ],
)
def test_model_cannot_certify(claim, db):
    r = chat_service.handle_chat("hey", None, None, lambda *args: AgentResult(claim, {"booked"}), NOW, db)
    assert r["answer"] == guardrails.UNVERIFIED_ACTION_MESSAGE


def test_expiry_without_other_traffic(db):
    s = sessions.create_session(NOW, db)
    assert sessions.load_session(s.id, db, NOW + timedelta(hours=23))
    assert not sessions.load_session(s.id, db, NOW + timedelta(hours=24))


def test_session_bound_otp(db):
    otp.send_otp(PHONE, "session1", None, NOW, db)
    assert not otp.verify_otp(PHONE, "123456", NOW, db, session_id="session2")["verified"]
    assert otp.verify_otp(PHONE, "123456", NOW, db, session_id="session1")["verified"]


def test_http_demo_with_otp_and_retries(db, monkeypatch):
    monkeypatch.setattr(api, "now_ist", lambda: NOW)
    monkeypatch.setattr(chat_service, "now_ist", lambda: NOW)
    monkeypatch.setattr(api, "cleanup_old", lambda: None)
    with TestClient(api.app) as client:
        assert client.get("/").status_code == 200
        assert client.get("/admin/appointments").status_code == 403
        sid, token = draft(db)
        payload = {"session_id": sid, "token": token}
        assert client.post("/confirm", json={**payload, "phone": "9999999999"}).status_code == 422
        assert client.post("/verify", json={**payload, "code": "123456"}).status_code == 409
        assert client.post("/confirm", json=payload).json()["step"] == "otp"
        assert (
            client.post("/chat", json={"message": "My OTP is 123456.", "session_id": sid}).json()["step"]
            == "otp"
        )

        def fail(*a):
            raise TimeoutError("model unavailable")

        monkeypatch.setattr(api, "run_agent", fail)
        payload["code"] = "123456"
        receipt = client.post("/verify", json=payload).json()
        assert receipt["step"] == "receipt" and "AUR-" in receipt["answer"]
        assert client.post("/verify", json=payload).json() == receipt
        with closing(get_conn(db)) as c:
            assert c.execute("SELECT count(*) FROM appointments").fetchone()[0] == 1
            assert c.execute("SELECT history_json FROM sessions").fetchone()[0] == "[]"
        monkeypatch.setattr(config, "ADMIN_KEY", "unit-test-only")
        r = client.get("/admin/appointments?date=2026-11-04", headers={"x-admin-key": config.ADMIN_KEY})
        assert len(r.json()["appointments"]) == 1 and r.headers["cache-control"] == "no-store"


def test_abandoned_request_and_unapproved_changes(db):
    sid, token = draft(db)
    chat_service.handle_chat("Discard request", sid, None, None, NOW, db)
    with pytest.raises(ValueError):
        chat_service.decide(sid, token, None, None, NOW, db)
    with closing(get_conn(db)) as c:
        assert c.execute("SELECT count(*) FROM appointments").fetchone()[0] == 0


def test_receipt_rollback(db, monkeypatch):
    sid, token = draft(db)
    chat_service.decide(sid, token, None, None, NOW, db)

    def boom(*a):
        raise RuntimeError("simulated receipt write failure")

    with monkeypatch.context() as m:
        m.setattr(workflow, "save_session", boom)
        with pytest.raises(RuntimeError):
            chat_service.decide(sid, token, "123456", None, NOW, db)
    with closing(get_conn(db)) as c:
        assert c.execute("SELECT COUNT(*) FROM appointments").fetchone()[0] == 0
    assert "confirmed" in chat_service.decide(sid, token, "123456", None, NOW, db)["answer"]


def test_race_for_slot_after_review(db):
    drafts = [draft(db, "990000000" + str(i)) for i in range(3)]
    for s, t in drafts:
        chat_service.decide(s, t, None, None, NOW, db)
    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(lambda st: chat_service.decide(*st, "123456", None, NOW, db), drafts))
    assert sum("Booking confirmed" in r["answer"] for r in results) == 1


def test_move_second_confirm_cancel(db):
    ids = []
    for day in ["2026-11-04", "2026-11-05"]:
        ids.append(
            bookings.book_slot_core(
                "Demo User", PHONE, day, "17:00", "first_visit", "verma", "demo", now=NOW, db_path=db
            )["booking_id"]
        )
    assert (
        bookings.reschedule_booking_core(ids[1], PHONE, "2026-11-04", "18:00", NOW, db)["reason"]
        == "already_booked_same_day"
    )
    for i, seq in enumerate(
        [["Reschedule", ids[1], "2026-11-04", "18:00", PHONE], ["Cancel appointment", ids[1], PHONE]]
    ):
        n = NOW + timedelta(minutes=2 * i)
        sid = None
        for msg in seq:
            r = chat_service.handle_chat(msg, sid, None, None, n, db)
            sid = r["session_id"]
        token = r["token"]
        assert chat_service.decide(sid, token, None, None, n, db)["step"] == "otp"
        r = chat_service.decide(sid, token, "123456", None, n, db)
        if i == 0:
            assert r["step"] == "second"
            assert "rescheduled" in chat_service.decide(sid, r["token"], None, None, n, db)["answer"]
        else:
            assert "cancelled" in r["answer"]


def test_sms_transport(db, monkeypatch):
    import httpx

    monkeypatch.setattr(config, "OTP_MODE", "sms")
    for key, v in {
        "TWILIO_ACCOUNT_SID": "AC" + "0" * 32,
        "TWILIO_AUTH_TOKEN": "mock",
        "TWILIO_FROM": "mock",
    }.items():
        monkeypatch.setenv(key, v)
    calls = []

    def send(url, **kw):
        calls.append(kw)
        return httpx.Response(
            201, json={"sid": "mock", "status": "queued"}, request=httpx.Request("POST", url)
        )

    monkeypatch.setattr(httpx, "post", send)
    otp.configure_sms()
    sid, t = draft(db)
    r = chat_service.decide(sid, t, None, None, NOW, db)
    assert not r["demo_code"] and calls[0]["data"]["To"] == "+91" + PHONE


def test_model_tool_boundary_and_cached_index(db, monkeypatch, tmp_path):
    pytest.importorskip("langchain_openai")
    from langchain_core.embeddings import DeterministicFakeEmbedding
    from langchain_core.messages import AIMessage

    from aurora_derma import agent, knowledge

    assert set(agent.TOOLS_BY_NAME) == {"get_fee", "check_availability", "search_knowledge"}

    class Fake:
        def invoke(self, messages):
            return AIMessage(
                content="", tool_calls=[{"id": "one", "name": "start_request", "args": {"operation": "book"}}]
            )

    monkeypatch.setattr(agent, "_llm", Fake())
    r = chat_service.handle_chat("Can I visit?", None, None, agent.run_agent, NOW, db)
    assert r["step"] == "visit"
    monkeypatch.setattr(config, "VECTOR_DIR", str(tmp_path / "index"))

    class Local(DeterministicFakeEmbedding):
        def embed_documents(self, texts):
            calls.append(len(texts))
            return super().embed_documents(texts)

    calls = []
    monkeypatch.setattr(knowledge, "OpenAIEmbeddings", lambda **kw: Local(size=32))
    a, b = knowledge.KnowledgeIndex(), knowledge.KnowledgeIndex()
    a.build()
    b.build()
    assert a.count == b.count > 0 and len(calls) == 1
    assert a.search(a._store.get(limit=1)["documents"][0])[0]["distance"] < 0.001


def test_snapshot(db, tmp_path):
    from aurora_derma.backup import snapshot

    target = tmp_path / "copy.db"
    s, t = draft(db)
    chat_service.decide(s, t, None, None, NOW, db)
    chat_service.decide(s, t, "123456", None, NOW, db)
    snapshot(db, target)
    with closing(get_conn(target)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM appointments").fetchone()[0] == 1
    with pytest.raises(FileExistsError):
        snapshot(db, target)


def test_fresh_approval_even_if_verified(db):
    sid, token = draft(db)
    chat_service.decide(sid, token, None, None, NOW, db)
    chat_service.decide(sid, token, "123456", None, NOW, db)
    with closing(get_conn(db)) as c:
        bid = c.execute("SELECT id FROM appointments").fetchone()[0]
    for text in ("Cancel appointment", bid, PHONE, "yes"):
        r = chat_service.handle_chat(text, sid, None, None, NOW, db)
    assert r["step"] == "review"
    with closing(get_conn(db)) as c:
        assert c.execute("SELECT status FROM appointments").fetchone()[0] == "booked"


def test_synthetic_questions():
    from aurora_derma.benchmark import cases

    assert len(set(cases())) >= 200


def test_no_demo_otp_for_live_transport(monkeypatch):
    monkeypatch.setattr(config, "OTP_MODE", "sms")
    monkeypatch.setattr(config, "ASSISTANT_MODE", "preview")
    with pytest.raises(RuntimeError):
        config.validate_for_startup()


def test_export_escapes_formulas():
    from aurora_derma.export import to_csv

    assert "'=test" in to_csv([{"patient_name": "=test"}])
