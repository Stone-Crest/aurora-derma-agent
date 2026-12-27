"""Server-owned appointment drafts. Only the confirmation and OTP endpoints write bookings."""

import secrets
from datetime import timedelta

from . import actions, bookings, clinic, config, schedule
from .db import transaction
from .sessions import save_session

VISITS = {
    "First visit": "first_visit",
    "Follow-up": "follow_up",
    "Procedure": "procedure",
    "Online": "online",
}
START = {"Book an appointment": "book", "Reschedule": "move", "Cancel appointment": "cancel"}
STOP = "Discard request"


def begin(session, op, now):
    session.pending_phone = None
    session.flow = {"op": op, "expires": int(now.timestamp()) + 900}
    if op == "book":
        return ask(session, "visit", "Which type of visit do you need?", list(VISITS))
    return ask(session, "id", "Enter the appointment ID from your receipt, starting with AUR-.")


def ask(s, step, prompt, choices=None):
    s.flow.update(step=step, prompt=prompt, choices=choices or [])
    return prompt


def discard(s):
    s.flow = {}
    s.pending_phone = None


def expired(s, now):
    return s.flow and s.flow["expires"] <= int(now.timestamp())


def describe(f):
    if f["op"] == "cancel":
        return "Cancel appointment " + f["id"]
    when = clinic.parse_date(f["date"]).strftime("%a, %d %b %Y") + " at " + clinic.fmt_12h(f["time"]) + " IST"
    if f["op"] == "move":
        return f"Move {f['id']} to {when} with the same doctor"
    doctor = clinic.DOCTORS[f["doctor"]]["name"]
    return f"Book {f['visit'].replace('_', ' ')} for {f['name']} with {doctor}\n{when}\nReason: {f['reason']}"


def advance(s, msg, now, path):
    f = s.flow
    step = f["step"]
    key = msg.lower()
    if step in ("review", "otp", "second"):
        return f["prompt"]
    if step == "id":
        if not bookings.BOOKING_ID_RE.fullmatch(msg):
            return "Please check your booking ID, for example AUR-1A2B3C4D."
        f["id"] = msg.upper()
        if f["op"] == "cancel":
            return ask(s, "phone", "Enter the Indian mobile number used for this booking.")
        return ask_date(s, now)
    if step == "visit":
        v = VISITS.get(msg, key.replace(" ", "_").replace("-", "_"))
        if v not in clinic.VISIT_TYPES:
            return f["prompt"]
        f["visit"] = v
        return ask(
            s,
            "doctor",
            "Which doctor would you prefer?",
            [d["name"] for d in clinic.DOCTORS.values()] + ["Any"],
        )
    if step == "doctor":
        try:
            doc = clinic.resolve_doctor(msg)
        except ValueError:
            return f["prompt"]
        f["doctor"] = doc
        return ask_date(s, now)
    if step == "date":
        try:
            day = (
                (now.date() + timedelta(days=int(key == "tomorrow")))
                if key in ("today", "tomorrow")
                else clinic.parse_date(msg)
            )
        except ValueError:
            return "Please enter a date as YYYY-MM-DD or select an option."
        problem = schedule.date_problem(day, now.date())
        if problem:
            return problem[1] + " Please choose another day."
        f["date"] = day.isoformat()
        if f["op"] == "move":
            return ask(
                s,
                "time",
                "What new time would you like? Use 5:30 PM or 17:30. Availability is checked after verification.",
            )
        result = schedule.check_availability_core(f["date"], f["visit"], f["doctor"], now, path)
        if not result["available"]:
            alt = result.get("next_available")
            return ask(s, "date", result["message"] + " Choose another date.", [alt["date"]] if alt else [])
        times = {}
        for doc in result["doctors"]:
            for t in doc["slots"]:
                times.setdefault(t, doc["doctor_id"])
        f["slots"] = times
        return ask(
            s,
            "time",
            "Choose a start time or type another time on this date (IST).",
            [clinic.fmt_12h(t) for t in sorted(times)[:5]],
        )
    if step == "time":
        try:
            t = clinic.parse_time(msg)
        except ValueError:
            return f["prompt"]
        if f["op"] == "move":
            f["time"] = t
            return ask(s, "phone", "Enter the Indian mobile number used for this booking.")
        if t not in f["slots"]:
            return "That time isn't free. Choose an available time."
        f.update(time=t, doctor=f.pop("slots")[t])
        return ask(s, "name", "Please enter the patient's full name.")
    if step == "name":
        if len(msg) > 80 or actions.missing_booking_details(msg, "visit"):
            return f["prompt"]
        f["name"] = msg
        return ask(
            s, "reason", "Brief reason for the visit? Use a few words, without private medical details."
        )
    if step == "reason":
        if len(msg) > 200 or actions.missing_booking_details(f["name"], msg):
            return f["prompt"]
        f["reason"] = msg
        return ask(s, "phone", "Enter a 10-digit Indian mobile number for verification.")
    if step == "phone":
        phone = clinic.normalize_phone(msg)
        if not phone:
            return f["prompt"]
        f.update(phone=phone, token=secrets.token_urlsafe(24))
        return ask(
            s, "review", f"Please review before confirming.\n{describe(f)}\nMobile ending in {phone[-4:]}."
        )
    raise ValueError("Please start a new request.")


def ask_date(s, now):
    days = [now.date() + timedelta(days=i) for i in range(1, clinic.MAX_DAYS_AHEAD + 1)]
    return ask(
        s,
        "date",
        "Choose a date or type YYYY-MM-DD.",
        [d.isoformat() for d in days if not schedule.date_problem(d, now.date())][:3],
    )


def commit(s, now, conn, second=False):
    f = s.flow
    if not s.is_verified(now) or s.verified_phone != f["phone"]:
        raise ValueError("Please restart verification.")
    opts = dict(now=now, db_path=conn)
    if f["op"] == "book":
        r = actions.book_action(
            s,
            f["name"],
            f["date"],
            f["time"],
            f["visit"],
            f["doctor"],
            f["reason"],
            confirm_same_day=second,
            **opts,
        )
    elif f["op"] == "move":
        r = actions.reschedule_action(s, f["id"], f["date"], f["time"], confirm_same_day=second, **opts)
    else:
        r = actions.cancel_action(s, f["id"], **opts)
    if r.get("reason") == "already_booked_same_day":
        f.update(token=secrets.token_urlsafe(24), expires=int(now.timestamp()) + 300)
        return ask(
            s,
            "second",
            "Another appointment already exists that day. Confirm a second visit?\n" + describe(f),
        )
    if r.get("booked") or r.get("rescheduled"):
        row = r if r.get("booked") else r["new"]
        verb = "Booking confirmed" if r.get("booked") else "Appointment rescheduled"
        answer = (
            f"{verb} · {row['booking_id']}\n{row['doctor_name']} · {clinic.parse_date(row['date']):%d %b %Y} at "
            f"{clinic.fmt_12h(row['start_time'])} IST"
        )
        if row["visit_type"] != "online":
            answer += "\n" + clinic.CLINIC_ADDRESS
        if r.get("fee", {}).get("fee_inr"):
            answer += f"\nConsultation fee ₹{r['fee']['fee_inr']}"
    elif r.get("cancelled"):
        answer = "Appointment cancelled · " + r["booking"]["booking_id"]
    else:
        answer = "No change made. " + r.get("message", "Check the details with reception.")
        if r.get("alternatives_same_day"):
            answer += " Please start again to select another time."
    # The same database transaction holds the receipt and the appointment change.
    s.flow = dict(step="receipt", token=f["token"], prompt=answer, expires=int(now.timestamp()) + 900)
    s.history.clear()
    return answer


def authorize(s, token, code, now, path):
    f = s.flow
    if expired(s, now):
        discard(s)
        save_session(s, now, path)
        raise ValueError("Expired request.")
    if not f.get("token") or not secrets.compare_digest(f["token"], token):
        raise ValueError("This request has expired or changed. Start again.")
    step = f["step"]
    if step == "receipt":
        return f["prompt"]
    if code is None and step == "review":
        result = actions.send_otp_action(s, f["phone"], now, path)
        if not result.get("sent"):
            return result["message"]
        f["expires"] = int(now.timestamp()) + config.OTP_TTL_SECONDS
        prompt = (
            "Demo only. Enter the sample code below."
            if config.OTP_MODE == "demo"
            else "Enter the code sent by SMS within five minutes."
        )
        ask(s, "otp", prompt)
        save_session(s, now, path)
        return prompt
    if step == "otp" and code is None:
        return f["prompt"]
    with transaction(path) as conn:
        if step == "otp" and code is not None:
            result = actions.verify_code_action(s, code, now, conn)
            if result.get("verified"):
                answer = commit(s, now, conn)
            elif result.get("reason") == "wrong_code":
                answer = f"That code isn't correct. You have {result['attempts_left']} attempts left."
            else:
                discard(s)
                answer = "That code is no longer valid. Please start again."
        elif step == "second" and code is None:
            answer = commit(s, now, conn, second=True)
        else:
            raise ValueError("Please review the request first.")
        save_session(s, now, conn)
    return answer
