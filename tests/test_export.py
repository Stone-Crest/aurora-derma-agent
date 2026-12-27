"""The readable view of bookings. No API key needed."""

import contextlib
import csv
import io
import os
import tempfile
from datetime import date, datetime

from aurora_derma.bookings import book_slot_core, cancel_booking_core
from aurora_derma.clinic import IST
from aurora_derma.db import init_db
from aurora_derma.export import COLUMNS, fetch_appointments, main, to_csv, to_table

NOW = datetime(2026, 11, 2, 9, 0, tzinfo=IST)


def make_db():
    path = os.path.join(tempfile.mkdtemp(), "t.db")
    init_db(path)
    book_slot_core(
        "Rahul Sharma",
        "9876543210",
        "2026-11-04",
        "17:30",
        "first_visit",
        "verma",
        "acne",
        now=NOW,
        db_path=path,
    )
    second = book_slot_core(
        "राहुल शर्मा",
        "9123456780",
        "2026-11-05",
        "10:00",
        "follow_up",
        "verma",
        'hair, "thinning"',
        now=NOW,
        db_path=path,
    )
    book_slot_core(
        "Priya Patel", "9000000001", "2026-11-12", "17:00", "online", "verma", "rash", now=NOW, db_path=path
    )
    cancel_booking_core(second["booking_id"], "9123456780", now=NOW, db_path=path)
    return path


def run(argv):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = main(argv)
    return code, out.getvalue()


def test_fetch_filters_and_sorts():
    db = make_db()
    everything = fetch_appointments(db_path=db)
    assert [r["date"] for r in everything] == ["2026-11-04", "2026-11-05", "2026-11-12"]
    assert everything[0]["doctor"] == "Dr. Ananya Verma" and everything[0]["weekday"] == "Wed"
    assert len(fetch_appointments(date(2026, 11, 5), date(2026, 11, 12), db_path=db)) == 2
    assert len(fetch_appointments(date(2026, 11, 13), db_path=db)) == 0
    assert [r["status"] for r in fetch_appointments(include_cancelled=False, db_path=db)] == [
        "booked",
        "booked",
    ]


def test_table_is_readable():
    db = make_db()
    text = to_table(fetch_appointments(db_path=db))
    assert "PATIENT_NAME" in text and "Rahul Sharma" in text and "3 bookings (2 booked, 1 cancelled)" in text
    assert to_table([]) == "No bookings found."


def test_csv_round_trips_hindi_names_and_quotes():
    db = make_db()
    rows = list(csv.DictReader(io.StringIO(to_csv(fetch_appointments(db_path=db)))))
    assert list(rows[0].keys()) == COLUMNS and len(rows) == 3
    assert rows[1]["patient_name"] == "राहुल शर्मा" and rows[1]["reason_brief"] == 'hair, "thinning"'


def test_command_line():
    db = make_db()
    code, text = run(["--db", db, "--all"])
    assert code == 0 and "Rahul Sharma" in text
    code, text = run(["--db", db, "--date", "2026-11-04"])
    assert "Rahul Sharma" in text and "Priya Patel" not in text
    code, text = run(["--db", db, "--all", "--active"])
    assert "1 booked" not in text and "2 booked, 0 cancelled" in text
    target = os.path.join(tempfile.mkdtemp(), "out.csv")
    code, text = run(["--db", db, "--all", "--csv", target])
    assert code == 0 and "Saved 3 bookings" in text
    with open(target, encoding="utf-8-sig", newline="") as f:
        assert len(list(csv.DictReader(f))) == 3


def test_command_line_problems_are_explained():
    code, text = run(["--db", os.path.join(tempfile.mkdtemp(), "missing.db")])
    assert code == 1 and "No database found" in text
    code, text = run(["--db", make_db(), "--date", "04/11/2026"])
    assert code == 2 and "not a valid date" in text
