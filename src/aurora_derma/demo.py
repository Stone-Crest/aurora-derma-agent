"""Local scripted preview, no external calls."""

from .clinic import CLINIC_ADDRESS, DOCTORS, FEES, describe_hours
from .runtime import AgentResult


def respond(question, history, session, now):
    q = question.lower()
    if "cancel" in q:
        return AgentResult("", intent="cancel")
    if any(w in q for w in ("reschedule", "move", "change")):
        return AgentResult("", intent="move")
    if any(w in q for w in ("fees", "fee", "cost", "price", "charge", "फीस", "पैसे")):
        return AgentResult(
            f"First visit ₹{FEES['first_visit']}, online ₹{FEES['online']}. Follow-up within 30 days ₹{FEES['follow_up_within_30_days']}, later ₹{FEES['follow_up_after_30_days']}."
        )
    if any(w in q for w in ("time", "timing", "hour", "open", "saturday", "sunday", "doctor", "समय")):
        return AgentResult(
            "\n".join(d["name"] + "\n" + describe_hours(d["working_hours"]) for d in DOCTORS.values())
        )
    if any(w in q for w in ("location", "located", "where", "address", "पता")):
        return AgentResult(CLINIC_ADDRESS)
    if any(w in q for w in ("book", "appointment", "slot", "अपॉइंटमेंट")):
        return AgentResult("", intent="book")
    return AgentResult(
        "This local preview handles fees, hours, location and appointments. Type Book, Reschedule or Cancel. Only a clinician can advise on care."
    )
