"""The tools the model may call. The model only asks; Python runs them.
Booking, cancelling and rescheduling have no phone argument: they use the session's OTP-verified number."""
from typing import Annotated, Optional

from langchain_core.tools import tool

from .actions import book_action, cancel_action, reschedule_action, send_otp_action
from .bookings import get_fee_core
from .clinic import DoctorId, VisitType
from .knowledge import INDEX
from .runtime import current_session
from .schedule import check_availability_core


def _session():
    session = current_session.get()
    if session is None:
        raise RuntimeError("No session is active for this tool call.")
    return session


@tool
def search_knowledge(
    query: Annotated[str, "What to look up, e.g. 'Saturday timings', 'laser hair reduction price', 'do you treat children'"],
) -> dict:
    """Search the clinic's information: timings, doctors, services, treatment prices, policies, preparation, aftercare and FAQs."""
    results = INDEX.search(query)
    return {"results": results} if results else {"results": [], "message": "Nothing relevant found."}


@tool
def check_availability(
    date: Annotated[str, "Appointment date as YYYY-MM-DD"],
    visit_type: Annotated[VisitType, "first_visit, follow_up, procedure or online"],
    doctor: Annotated[Optional[DoctorId], "Doctor id if the patient has a preference; leave empty for any doctor"] = None,
) -> dict:
    """Get free appointment start times (24-hour HH:MM) for a date. If none are free, returns the reason and the next available day."""
    return check_availability_core(date, visit_type, doctor)


@tool
def send_otp(
    phone: Annotated[str, "The patient's 10-digit Indian mobile number"],
) -> dict:
    """Send a 6-digit verification code to the patient's mobile number. Needed before booking, cancelling or rescheduling. The patient types the code into the chat."""
    return send_otp_action(_session(), phone)


@tool
def book_slot(
    full_name: Annotated[str, "Patient's full name"],
    date: Annotated[str, "Appointment date as YYYY-MM-DD"],
    time: Annotated[str, "Start time as HH:MM (24-hour), exactly as returned by check_availability"],
    visit_type: Annotated[VisitType, "first_visit, follow_up, procedure or online"],
    doctor: Annotated[DoctorId, "Doctor id of the chosen slot"],
    reason_brief: Annotated[str, "A few words on the reason for the visit"],
    confirm_same_day: Annotated[bool, "Set true only after the patient confirms they want a second booking on the same day"] = False,
) -> dict:
    """Book an appointment for the verified mobile number. Call only after the patient has said a clear yes to the details read back to them and their number is verified."""
    return book_action(_session(), full_name, date, time, visit_type, doctor, reason_brief, confirm_same_day)


@tool
def cancel_booking(
    booking_id: Annotated[str, "Booking ID like AUR-1A2B3C4D"],
) -> dict:
    """Cancel an upcoming appointment of the verified mobile number. Needs the booking ID."""
    return cancel_action(_session(), booking_id)


@tool
def reschedule_booking(
    booking_id: Annotated[str, "Booking ID like AUR-1A2B3C4D"],
    new_date: Annotated[str, "New date as YYYY-MM-DD"],
    new_time: Annotated[str, "New start time as HH:MM (24-hour), from check_availability"],
) -> dict:
    """Move an existing appointment of the verified mobile number to a new date and time with the same doctor."""
    return reschedule_action(_session(), booking_id, new_date, new_time)


@tool
def get_fee(
    visit_type: Annotated[VisitType, "first_visit, follow_up, procedure or online"],
    days_since_last_visit: Annotated[Optional[int], "For follow-ups: days since the previous visit, if known"] = None,
) -> dict:
    """Get the consultation fee in rupees."""
    return get_fee_core(visit_type, days_since_last_visit)


TOOLS = [search_knowledge, check_availability, send_otp, book_slot, cancel_booking, reschedule_booking, get_fee]
TOOLS_BY_NAME = {t.name: t for t in TOOLS}
