"""Emergency detection and output checks. No API key needed."""

import os
import tempfile

from aurora_derma.db import get_conn, init_db
from aurora_derma.guardrails import (
    EMERGENCY_MESSAGE,
    emergency_check,
    has_unverified_claim,
    mentions_prescribing,
)


def test_emergencies_are_caught():
    for text in [
        "I have swelling on my lips and can't breathe",
        "my face is swelling after the injection",
        "difficulty breathing after taking a tablet",
        "I have blisters in my mouth and fever with rash",
        "skin is peeling in sheets",
        "chemical burn on my hand",
        "mujhe saans nahi aa rahi",
        "honth sooj gaye hain",
    ]:
        assert emergency_check(text) == EMERGENCY_MESSAGE, text


def test_ordinary_questions_are_not_emergencies():
    for text in [
        "What are your timings on Saturday?",
        "I have a painful pimple",
        "my skin is dry and itchy",
        "Book me for tomorrow evening",
        "how long does PRP take",
        "will laser hurt",
    ]:
        assert emergency_check(text) is None, text


def test_moles_get_a_priority_visit_message():
    assert "priority visit" in emergency_check("my mole is bleeding")
    assert "priority visit" in emergency_check("this mole has changed in colour")
    assert emergency_check("can you remove a mole") is None


def test_prescribing_is_blocked():
    assert mentions_prescribing("Try clobetasol cream", "rash")
    assert mentions_prescribing("Take 500 mg twice daily", "pain")
    assert not mentions_prescribing("The doctor will decide the cream", "rash")
    assert not mentions_prescribing("You mentioned tretinoin; the doctor can discuss it", "I use tretinoin")


def test_unverified_claims():
    db = os.path.join(tempfile.mkdtemp(), "t.db")
    init_db(db)
    assert has_unverified_claim("Your appointment is confirmed for 5 PM", set(), db)
    assert has_unverified_claim("I've booked you in", set(), db)
    assert has_unverified_claim("Your booking has been cancelled", set(), db)
    assert not has_unverified_claim("Your appointment is confirmed", {"booked"}, db)
    assert not has_unverified_claim("Your booking has been cancelled", {"cancelled"}, db)
    assert not has_unverified_claim("Shall I confirm the booking for 5 PM?", set(), db)
    with get_conn(db) as conn:
        conn.execute(
            "INSERT INTO appointments VALUES ('AUR-AAAAAAAA','verma','2026-11-04','17:30','18:00','R S','9876543210','first_visit','acne','booked','x')"
        )
    assert has_unverified_claim("Your appointment AUR-AAAAAAAA is booked for Wednesday", set(), db)
