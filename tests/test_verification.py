"""OTP, sessions and the rule that nothing is booked without a verified phone. No API key needed."""

import os
import re
import tempfile
from datetime import datetime, timedelta

from aurora_derma import config, otp, ratelimit
from aurora_derma.actions import (
    book_action,
    cancel_action,
    reschedule_action,
    send_otp_action,
    verify_code_action,
)
from aurora_derma.clinic import IST
from aurora_derma.db import get_conn, init_db
from aurora_derma.sessions import create_session, load_session, save_session

NOW = datetime(2026, 11, 2, 9, 0, tzinfo=IST)
PHONE = "9876543210"


def fresh_db():
    path = os.path.join(tempfile.mkdtemp(), "t.db")
    init_db(path)
    ratelimit.otp_limiter.clear()
    ratelimit.chat_limiter.clear()
    return path


def sms_mode():
    """Real-looking OTPs: capture the 'SMS' so the test can read the code."""
    sent = []
    config.OTP_MODE = "sms"
    otp.register_sms_sender(lambda phone, text: sent.append((phone, text)))
    return sent


def demo_mode():
    config.OTP_MODE = "demo"


def code_from(sent):
    return re.search(r"\b(\d{6})\b", sent[-1][1]).group(1)


def test_code_is_hashed_single_use_and_checked():
    db = fresh_db()
    sent = sms_mode()
    try:
        assert otp.send_otp(PHONE, "s1", None, NOW, db)["sent"]
        code = code_from(sent)
        with get_conn(db) as conn:
            stored = conn.execute("SELECT code_hash FROM otp_codes").fetchone()[0]
        assert code not in stored and len(stored) == 64  # only a hash is stored
        assert (
            otp.verify_otp(PHONE, "000000" if code != "000000" else "111111", NOW, db, session_id="s1")[
                "reason"
            ]
            == "wrong_code"
        )
        assert otp.verify_otp(PHONE, code, NOW, db, session_id="s1")["verified"]
        assert otp.verify_otp(PHONE, code, NOW, db, session_id="s1")["reason"] == "no_code"  # one use only
    finally:
        demo_mode()


def test_code_expires_after_5_minutes():
    db = fresh_db()
    sent = sms_mode()
    try:
        otp.send_otp(PHONE, "s1", None, NOW, db)
        code = code_from(sent)
        assert (
            otp.verify_otp(PHONE, code, NOW + timedelta(seconds=301), db, session_id="s1")["reason"]
            == "expired"
        )
        assert (
            otp.verify_otp(PHONE, code, NOW + timedelta(seconds=10), db, session_id="s1")["reason"]
            == "no_code"
        )
    finally:
        demo_mode()


def test_five_wrong_tries_kill_the_code():
    db = fresh_db()
    sent = sms_mode()
    try:
        otp.send_otp(PHONE, "s1", None, NOW, db)
        code = code_from(sent)
        wrong = "000000" if code != "000000" else "111111"
        results = [otp.verify_otp(PHONE, wrong, NOW, db, session_id="s1") for _ in range(5)]
        assert [r.get("attempts_left") for r in results[:4]] == [4, 3, 2, 1]
        assert results[4]["reason"] == "too_many_attempts"
        assert not otp.verify_otp(PHONE, code, NOW, db, session_id="s1")[
            "verified"
        ]  # even the right code is now dead
    finally:
        demo_mode()


def test_new_code_replaces_old_one():
    db = fresh_db()
    sent = sms_mode()
    try:
        otp.send_otp(PHONE, "s1", None, NOW, db)
        first = code_from(sent)
        otp.send_otp(PHONE, "s1", None, NOW + timedelta(seconds=60), db)
        second = code_from(sent)
        if first != second:
            assert not otp.verify_otp(PHONE, first, NOW + timedelta(seconds=61), db, session_id="s1")[
                "verified"
            ]
        assert otp.verify_otp(PHONE, second, NOW + timedelta(seconds=62), db, session_id="s1")["verified"]
    finally:
        demo_mode()


def test_cooldown_and_hourly_limit():
    db = fresh_db()
    sent = sms_mode()
    try:
        assert otp.send_otp(PHONE, "s1", None, NOW, db)["sent"]
        assert otp.send_otp(PHONE, "s1", None, NOW + timedelta(seconds=10), db)["reason"] == "cooldown"
        assert otp.send_otp(PHONE, "s1", None, NOW + timedelta(seconds=50), db)["sent"]
        assert otp.send_otp(PHONE, "s1", None, NOW + timedelta(seconds=100), db)["sent"]
        assert (
            otp.send_otp(PHONE, "s1", None, NOW + timedelta(seconds=150), db)["reason"] == "too_many_requests"
        )
        assert otp.send_otp(PHONE, "s1", None, NOW + timedelta(hours=1, seconds=101), db)["sent"]
        assert len(sent) == 4
    finally:
        demo_mode()


def test_delivery_failure_is_reported_and_code_is_dead():
    db = fresh_db()
    config.OTP_MODE = "sms"
    otp.register_sms_sender(lambda phone, text: (_ for _ in ()).throw(RuntimeError("provider down")))
    try:
        assert otp.send_otp(PHONE, "s1", None, NOW, db)["reason"] == "delivery_failed"
        assert otp.verify_otp(PHONE, "123456", NOW, db, session_id="s1")["reason"] == "no_code"
    finally:
        demo_mode()


def test_demo_mode_uses_fixed_code_and_says_so():
    db = fresh_db()
    demo_mode()
    r = otp.send_otp(PHONE, "s1", None, NOW, db)
    assert r["sent"] and r["demo_mode"] and r["demo_code"] == config.DEMO_OTP_CODE
    assert otp.verify_otp(PHONE, config.DEMO_OTP_CODE, NOW, db, session_id="s1")["verified"]
    assert otp.send_otp("12345", "s1", None, NOW, db)["reason"] == "invalid_phone"


def test_sessions_are_server_issued_and_validated():
    db = fresh_db()
    s = create_session(NOW, db)
    assert len(s.id) >= 30 and load_session(s.id, db, NOW).id == s.id
    assert (
        load_session("short", db) is None
        and load_session("x" * 40, db) is None
        and load_session(None, db) is None
    )
    s.history.append({"role": "user", "content": "hi"})
    s.pending_phone = PHONE
    save_session(s, NOW, db)
    back = load_session(s.id, db, NOW)
    assert back.history == s.history and back.pending_phone == PHONE


def test_old_sessions_are_deleted():
    db = fresh_db()
    old = create_session(NOW, db)
    create_session(NOW + timedelta(hours=config.SESSION_TTL_HOURS + 1), db)  # triggers cleanup
    assert load_session(old.id, db) is None


def verified_session(db, phone=PHONE, now=NOW):
    demo_mode()
    s = create_session(now, db)
    assert send_otp_action(s, phone, now, db)["sent"]
    assert verify_code_action(s, config.DEMO_OTP_CODE, now, db)["verified"]
    return s


def test_nothing_changes_without_verification():
    db = fresh_db()
    s = create_session(NOW, db)
    for result in (
        book_action(
            s, "Rahul Sharma", "2026-11-04", "17:30", "first_visit", "verma", "acne", now=NOW, db_path=db
        ),
        cancel_action(s, "AUR-12345678", now=NOW, db_path=db),
        reschedule_action(s, "AUR-12345678", "2026-11-05", "17:00", now=NOW, db_path=db),
    ):
        assert result["error"] == "phone_not_verified"
    with get_conn(db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM appointments").fetchone()[0] == 0


def test_pending_code_alone_is_not_verification():
    db = fresh_db()
    demo_mode()
    s = create_session(NOW, db)
    send_otp_action(s, PHONE, NOW, db)
    assert not s.is_verified(NOW)
    assert book_action(
        s, "Rahul Sharma", "2026-11-04", "17:30", "first_visit", "verma", "acne", now=NOW, db_path=db
    )["error"]


def test_booking_uses_the_verified_phone_and_only_that_phone_can_cancel():
    db = fresh_db()
    me = verified_session(db)
    booked = book_action(
        me, "Rahul Sharma", "2026-11-04", "17:30", "first_visit", "verma", "acne", now=NOW, db_path=db
    )
    assert booked["booked"] and booked["phone"] == "XXXXXX3210"
    with get_conn(db) as conn:
        assert conn.execute("SELECT phone FROM appointments").fetchone()[0] == PHONE

    other = verified_session(db, phone="9123456780")
    assert not cancel_action(other, booked["booking_id"], now=NOW, db_path=db)[
        "cancelled"
    ]  # someone else's booking
    assert not reschedule_action(other, booked["booking_id"], "2026-11-05", "17:00", now=NOW, db_path=db)[
        "rescheduled"
    ]
    assert cancel_action(me, booked["booking_id"], now=NOW, db_path=db)["cancelled"]


def test_verification_expires_after_30_minutes():
    db = fresh_db()
    s = verified_session(db)
    later = NOW + timedelta(minutes=config.VERIFIED_SESSION_MINUTES + 1)
    assert s.is_verified(NOW + timedelta(minutes=29)) and not s.is_verified(later)
    assert book_action(
        s, "Rahul Sharma", "2026-11-04", "17:30", "first_visit", "verma", "acne", now=later, db_path=db
    )["error"]


def test_switching_to_another_number_requires_new_verification():
    db = fresh_db()
    s = verified_session(db)
    ratelimit.otp_limiter.clear()
    assert send_otp_action(s, "9123456780", NOW + timedelta(seconds=60), db)["sent"]
    assert not s.is_verified(NOW + timedelta(seconds=61))
    assert verify_code_action(s, config.DEMO_OTP_CODE, NOW + timedelta(seconds=62), db)["verified"]
    assert s.verified_phone == "9123456780"


def test_otp_send_limits_per_session():
    db = fresh_db()
    demo_mode()
    s = create_session(NOW, db)
    results = []
    for i in range(config.OTP_MAX_PER_SESSION_PER_HOUR + 1):
        phone = f"98765432{i:02d}"  # different numbers, so only the session limit applies
        results.append(send_otp_action(s, phone, NOW, db))
    assert all(r["sent"] for r in results[:-1]) and results[-1]["reason"] == "too_many_requests"


def test_missing_name_or_reason_is_asked_for_not_invented():
    db = fresh_db()
    s = verified_session(db)
    for name, reason, expected in [
        ("Rahul Sharma", "", "reason"),
        ("Rahul Sharma", "not specified", "reason"),
        ("Rahul Sharma", "N/A", "reason"),
        ("", "acne", "name"),
        ("unknown", "acne", "name"),
    ]:
        r = book_action(s, name, "2026-11-04", "17:30", "first_visit", "verma", reason, now=NOW, db_path=db)
        assert r["reason"] == "missing_details" and expected in " ".join(r["missing"]), (name, reason, r)
        assert "do not send another code" in r["message"]
    with get_conn(db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM appointments").fetchone()[0] == 0

    # the number is still verified, so answering the missing question completes the booking with no new code
    assert s.is_verified(NOW)
    done = book_action(
        s, "Rahul Sharma", "2026-11-04", "17:30", "first_visit", "verma", "hair fall", now=NOW, db_path=db
    )
    assert done["booked"]
