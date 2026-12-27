"""The model may read public data and start a guided request. No mutation tools."""

from typing import Annotated, Optional

from langchain_core.tools import tool

from .bookings import get_fee_core
from .clinic import DoctorId, VisitType
from .knowledge import INDEX
from .schedule import check_availability_core


@tool
def search_knowledge(
    query: Annotated[
        str, "What to look up, e.g. 'Saturday timings', 'laser hair reduction price', 'do you treat children'"
    ],
) -> dict:
    """Search the clinic's information: timings, doctors, services, treatment prices, policies, preparation, aftercare and FAQs."""
    results = INDEX.search(query)
    return {"results": results} if results else {"results": [], "message": "Nothing relevant found."}


@tool
def check_availability(
    date: Annotated[str, "Appointment date as YYYY-MM-DD"],
    visit_type: Annotated[VisitType, "first_visit, follow_up, procedure or online"],
    doctor: Annotated[
        Optional[DoctorId], "Doctor id if the patient has a preference; leave empty for any doctor"
    ] = None,
) -> dict:
    """Get free appointment start times (24-hour HH:MM) for a date. If none are free, returns the reason and the next available day."""
    return check_availability_core(date, visit_type, doctor)


@tool
def get_fee(
    visit_type: Annotated[VisitType, "first_visit, follow_up, procedure or online"],
    days_since_last_visit: Annotated[
        Optional[int], "For follow-ups: days since the previous visit, if known"
    ] = None,
) -> dict:
    """Get the consultation fee in rupees."""
    return get_fee_core(visit_type, days_since_last_visit)


TOOLS = [search_knowledge, check_availability, get_fee]
TOOLS_BY_NAME = {t.name: t for t in TOOLS}
