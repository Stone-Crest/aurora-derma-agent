"""Clinic facts from the JSON knowledge base, plus small helpers used everywhere. No network, no LLM."""

import json
import re
from contextvars import ContextVar
from datetime import date, datetime, timedelta, timezone
from typing import Literal

from . import config

# India has no daylight saving, so a fixed +05:30 offset is exact (and needs no tzdata).
IST = timezone(timedelta(hours=5, minutes=30), "IST")


def _load_clinic():
    path = config.KNOWLEDGE_BASE_DIR / config.CLINIC_JSON_FILE
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        raise RuntimeError(
            f"Couldn't find {path}. Put {config.CLINIC_JSON_FILE} in the knowledge_base folder "
            f"or set KNOWLEDGE_BASE_DIR."
        )
    except json.JSONDecodeError as e:
        raise RuntimeError(f"{path} isn't valid JSON ({e}). Check for a missing comma, quote or bracket.")


def all_holidays(rules):
    """Every holiday list in the JSON ("holidays", "holidays_2026", "holidays_2027", ...)."""
    return {date.fromisoformat(d) for key, days in rules.items() if key.startswith("holidays") for d in days}


CLINIC = _load_clinic()
CLINIC_NAME = CLINIC["clinic"]["name"]
CLINIC_CITY = CLINIC["clinic"].get("city", "")
CLINIC_PHONE = CLINIC["clinic"]["phone"]
CLINIC_ADDRESS = CLINIC["clinic"]["address"]

WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
DOCTORS = {d["id"]: d for d in CLINIC["doctors"]}
RULES = CLINIC["appointment_rules"]
SLOT_MINUTES = RULES["slot_length_minutes"]
VISIT_TYPES = tuple(SLOT_MINUTES)
HOLIDAYS = all_holidays(RULES)
MAX_DAYS_AHEAD = RULES["max_days_ahead"]
MIN_NOTICE = timedelta(hours=RULES["min_notice_hours"])
FREE_CANCEL_WINDOW = timedelta(hours=RULES["cancel_free_until_hours_before"])
FEES = CLINIC["consultation_fees_inr"]
SLOT_STEP_MINUTES = 15  # appointments can start every 15 minutes

VisitType = Literal[VISIT_TYPES]
DoctorId = Literal[tuple(DOCTORS)]

# --- One clock for the whole agent: tests (and run_agent(now=...)) can fake "now" ----------------
_clock_override = ContextVar("clock_override", default=None)


def now_ist():
    return _clock_override.get() or datetime.now(IST)


def set_clock(now):
    return _clock_override.set(now)


def reset_clock(token):
    _clock_override.reset(token)


# --- Formatting and parsing --------------------------------------------------------------------
def fmt_12h(hhmm):
    """'17:30' -> '5:30 PM'"""
    h, m = map(int, hhmm.split(":"))
    return f"{(h % 12) or 12}:{m:02d} {'AM' if h < 12 else 'PM'}"


def describe_hours(working_hours):
    parts = []
    for day, sessions in working_hours.items():
        if sessions:
            times = " and ".join(f"{fmt_12h(a)} to {fmt_12h(b)}" for a, b in sessions)
            parts.append(f"{day.capitalize()}: {times}")
        else:
            parts.append(f"{day.capitalize()}: not available")
    return "\n".join(parts)


def parse_date(value):
    try:
        return date.fromisoformat(str(value).strip())
    except ValueError:
        raise ValueError(f"'{value}' is not a valid date. Use the YYYY-MM-DD format.")


TIME_RE = re.compile(r"^\s*(\d{1,2})(?:[:.](\d{2}))?\s*(?:([ap])\.?\s*m?\.?)?\s*$", re.IGNORECASE)


def parse_time(value):
    """Accepts '17:00', '5 PM', '5:30pm', '17.30'. Returns 'HH:MM' (24-hour)."""
    m = TIME_RE.match(str(value))
    if not m:
        raise ValueError(f"'{value}' is not a valid time. Use HH:MM, for example 17:30.")
    hour, minute, ampm = int(m.group(1)), int(m.group(2) or 0), (m.group(3) or "").lower()
    if ampm:
        if not 1 <= hour <= 12:
            raise ValueError(f"'{value}' is not a valid time.")
        hour = hour % 12 + (12 if ampm == "p" else 0)
    if hour > 23 or minute > 59:
        raise ValueError(f"'{value}' is not a valid time.")
    return f"{hour:02d}:{minute:02d}"


def to_minutes(hhmm):
    h, m = map(int, hhmm.split(":"))
    return h * 60 + m


def fmt_hhmm(minutes):
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def resolve_doctor(value):
    """'verma', 'Dr. Ananya Verma', 'rohit', 'lady doctor' -> doctor id. Empty / 'any' -> None."""
    if value is None:
        return None
    words = set(re.findall(r"[a-z]+", str(value).lower())) - {"dr", "doctor"}
    if not words or words & {"any", "anyone", "either", "none", "no", "preference"}:
        return None
    for doc_id, doc in DOCTORS.items():
        name_words = set(re.findall(r"[a-z]+", doc["name"].lower())) - {"dr"}
        if doc_id in words or words & name_words:
            return doc_id
    if words & {"female", "lady", "woman", "ladies", "mahila"}:
        return next(d for d, doc in DOCTORS.items() if doc["gender"] == "female")
    if words & {"male", "man", "gents"}:
        return next(d for d, doc in DOCTORS.items() if doc["gender"] == "male")
    raise ValueError(f"Unknown doctor '{value}'. Choose from: " + ", ".join(DOCTORS))


def working_days(doctor_id):
    return [day.capitalize() for day in WEEKDAYS if DOCTORS[doctor_id]["working_hours"][day]]


PHONE_RE = re.compile(r"^(?:\+?91|0)?([6-9]\d{9})$")


def normalize_phone(raw):
    """Indian mobile numbers: 10 digits starting 6-9, optional +91 / 0 prefix. Returns the 10 digits or None."""
    digits = re.sub(r"[\s\-().]", "", str(raw or ""))
    m = PHONE_RE.match(digits)
    return m.group(1) if m else None


def mask_phone(phone):
    return "XXXXXX" + phone[-4:]
