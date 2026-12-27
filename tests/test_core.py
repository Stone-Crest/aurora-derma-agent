"""Schedule, booking, cancel, reschedule and fee tests. No API key needed.  Run: uv run pytest"""

import os
import tempfile
import threading
from datetime import date, datetime

from aurora_derma.bookings import (
    book_slot_core,
    cancel_booking_core,
    get_fee_core,
    reschedule_booking_core,
)
from aurora_derma.clinic import IST, normalize_phone, parse_time, resolve_doctor
from aurora_derma.db import init_db
from aurora_derma.schedule import check_availability_core, date_problem

NOW = datetime(2026, 11, 2, 9, 0, tzinfo=IST)  # Monday 2 November 2026, 9:00 AM
PHONE = "9876543210"


def fresh_db():
    path = os.path.join(tempfile.mkdtemp(), "t.db")
    init_db(path)
    return path


def book(db, day="2026-11-04", t="17:30", doctor="verma", phone=PHONE, visit="first_visit", **kw):
    return book_slot_core("Rahul Sharma", phone, day, t, visit, doctor, "acne", now=NOW, db_path=db, **kw)


def raises(exc, fn):
    try:
        fn()
    except exc:
        return True
    return False


def test_parsing_helpers():
    assert (
        parse_time("5 PM") == "17:00" and parse_time("5:30pm") == "17:30" and parse_time("17.30") == "17:30"
    )
    assert raises(ValueError, lambda: parse_time("25:00"))
    assert normalize_phone("+91 98765-43210") == PHONE and normalize_phone("12345") is None
    assert resolve_doctor("Dr. Ananya Verma") == "verma" and resolve_doctor("lady doctor") == "verma"
    assert resolve_doctor("any") is None and raises(ValueError, lambda: resolve_doctor("zzz"))


def test_date_rules():
    assert (
        date_problem(date(2026, 11, 15), NOW.date())[0] == "clinic_closed"
    )  # a Sunday that is not a holiday
    assert date_problem(date(2026, 11, 9), NOW.date())[0] == "holiday"
    assert date_problem(date(2026, 11, 1), date(2026, 11, 2))[0] == "past_date"
    assert date_problem(date(2026, 12, 20), NOW.date())[0] == "too_far_ahead"
    assert date_problem(date(2026, 11, 4), NOW.date()) is None


def test_saturday_is_morning_only():
    r = check_availability_core("2026-11-07", "first_visit", None, NOW, fresh_db())
    assert r["available"]
    times = [s for d in r["doctors"] for s in d["slots"]]
    assert min(times) == "10:00" and max(times) == "13:30"  # a 30-minute visit must end by 2:00 PM


def test_doctor_not_working_gives_alternative():
    r = check_availability_core("2026-11-03", "first_visit", "mehra", NOW, fresh_db())  # Tuesday
    assert not r["available"] and r["reason"] == "doctor_not_working" and r["next_available"]


def test_booking_and_double_booking():
    db = fresh_db()
    first = book(db)
    assert first["booked"] and first["booking_id"].startswith("AUR-") and len(first["booking_id"]) == 12
    second = book(db, phone="9123456780")
    assert not second["booked"] and second["reason"] == "slot_not_available"
    overlap = book(db, t="17:45", phone="9123456781")  # overlaps the 30-minute visit at 17:30
    assert not overlap["booked"]
    again = book(db, t="19:00")  # same phone, same day
    assert not again["booked"] and again["reason"] == "already_booked_same_day"
    assert book(db, t="19:00", confirm_same_day=True)["booked"]


def test_booking_validation():
    db = fresh_db()
    assert raises(
        ValueError,
        lambda: book_slot_core(
            "R", PHONE, "2026-11-04", "17:30", "first_visit", "verma", "acne", now=NOW, db_path=db
        ),
    )
    assert raises(ValueError, lambda: book(db, phone="12345"))
    assert not book(db, day="2026-11-01")["booked"]  # Sunday
    assert not book(db, t="09:00")["booked"]  # before opening
    assert not book(db, day="2026-11-02", t="09:30")["booked"]  # less than 2 hours' notice


def test_cancel_needs_id_and_phone():
    db = fresh_db()
    bid = book(db)["booking_id"]
    assert not cancel_booking_core(bid, "9123456780", now=NOW, db_path=db)["cancelled"]  # wrong phone
    assert raises(ValueError, lambda: cancel_booking_core("AUR-123", PHONE, now=NOW, db_path=db))
    assert not cancel_booking_core("AUR-00000000", PHONE, now=NOW, db_path=db)["cancelled"]
    assert cancel_booking_core(bid.lower(), PHONE, now=NOW, db_path=db)["cancelled"]
    assert not cancel_booking_core(bid, PHONE, now=NOW, db_path=db)["cancelled"]  # already cancelled
    assert book(db, phone="9123456780")["booked"]  # slot is free again


def test_cancel_too_late():
    db = fresh_db()
    soon = book_slot_core(
        "Rahul Sharma", PHONE, "2026-11-03", "17:00", "follow_up", "verma", "acne", now=NOW, db_path=db
    )
    assert soon["booked"]
    late = datetime(2026, 11, 3, 15, 0, tzinfo=IST)  # 2 hours before: free changes close 4 hours before
    assert (
        cancel_booking_core(soon["booking_id"], PHONE, now=late, db_path=db)["reason"]
        == "too_late_to_change_online"
    )
    early = datetime(2026, 11, 3, 12, 0, tzinfo=IST)
    assert cancel_booking_core(soon["booking_id"], PHONE, now=early, db_path=db)["cancelled"]


def test_reschedule():
    db = fresh_db()
    bid = book(db)["booking_id"]
    book(db, t="18:30", phone="9123456780")
    assert not reschedule_booking_core(bid, PHONE, "2026-11-04", "18:30", now=NOW, db_path=db)["rescheduled"]
    ok = reschedule_booking_core(bid, PHONE, "2026-11-05", "17:00", now=NOW, db_path=db)
    assert ok["rescheduled"] and ok["new"]["start_time"] == "17:00"
    assert not reschedule_booking_core(bid, PHONE, "2026-11-08", "17:00", now=NOW, db_path=db)[
        "rescheduled"
    ]  # Sunday
    assert not reschedule_booking_core(bid, "9123456780", "2026-11-05", "17:30", now=NOW, db_path=db)[
        "rescheduled"
    ]


def test_fees():
    assert get_fee_core("first_visit")["fee_inr"] == 700 and get_fee_core("online")["fee_inr"] == 500
    assert get_fee_core("follow_up", 10)["fee_inr"] == 400 and get_fee_core("follow_up", 45)["fee_inr"] == 600
    assert get_fee_core("follow_up")["fee_inr"] is None and get_fee_core("procedure")["fee_inr"] is None
    assert raises(ValueError, lambda: get_fee_core("follow_up", -1))


def test_same_slot_booked_by_20_threads_has_one_winner():
    db = fresh_db()
    results = []

    def worker(i):
        results.append(book(db, phone=f"98765432{i:02d}")["booked"])

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(20)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sum(results) == 1, results
