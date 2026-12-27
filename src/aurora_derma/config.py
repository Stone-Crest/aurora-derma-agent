"""Settings read from environment variables (and a .env file). No secret is ever written in code."""

import os
import secrets
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[2]

load_dotenv(PROJECT_ROOT / ".env")  # .env in the project root

# A key pasted into Render with a trailing space, a line break or quotation marks makes OpenAI calls fail with
# a vague "Connection error". Clean those ends up (the key itself is never printed or logged).
_raw_key = os.getenv("OPENAI_API_KEY", "")
_clean_key = _raw_key.strip().strip("\"'").strip()
KEY_WAS_CLEANED = bool(_raw_key) and _clean_key != _raw_key
if _clean_key:
    os.environ["OPENAI_API_KEY"] = _clean_key


def _int(name, default):
    try:
        return int(os.getenv(name, default))
    except ValueError:
        return int(default)


def _list(name, default):
    return [item.strip() for item in os.getenv(name, default).split(",") if item.strip()]


# --- Models -----------------------------------------------------------------
CHAT_MODEL = os.getenv("CHAT_MODEL", "gpt-5-nano")
EMBED_MODEL = os.getenv("EMBED_MODEL", "text-embedding-3-small")

# --- Files ------------------------------------------------------------------
KNOWLEDGE_BASE_DIR = Path(os.getenv("KNOWLEDGE_BASE_DIR", PROJECT_ROOT / "knowledge_base"))
CLINIC_JSON_FILE = "aurora_clinic_structured_data.json"
DATA_DIR = Path(os.getenv("DATA_DIR", PROJECT_ROOT / "data"))
ASSISTANT_MODE = os.getenv("ASSISTANT_MODE", "preview").lower()
DB_PATH = str(
    DATA_DIR / ("appointments.db" if os.getenv("OTP_MODE", "demo").strip().lower() == "sms" else "aurora.db")
)  # appointments, sessions and OTP codes
VECTOR_DIR = str(DATA_DIR / "vector_db")  # cached by content hash

# --- Security ---------------------------------------------------------------
CHATBOT_API_KEY = os.getenv("CHATBOT_API_KEY", "")  # if set, /chat needs the x-api-key header
ADMIN_KEY = os.getenv("ADMIN_KEY", "")  # if empty, the /admin endpoints are switched off
ALLOWED_ORIGINS = _list("ALLOWED_ORIGINS", "https://stone-crest.github.io")  # restrict to the clinic's domain for a real client

# --- OTP (mobile number verification) ---------------------------------------
# "demo": no SMS is sent; the code is DEMO_OTP_CODE and the bot shows it. Fine for a portfolio demo only.
# "sms":  a real code is sent through a sender you register (see otp.register_sms_sender).
OTP_MODE = os.getenv("OTP_MODE", "demo").strip().lower()
DEMO_OTP_CODE = "123456"
_DEV_SECRET = secrets.token_urlsafe(32)
OTP_SECRET = os.getenv("OTP_SECRET") or _DEV_SECRET
OTP_TTL_SECONDS = 300
OTP_MAX_ATTEMPTS = 5
OTP_COOLDOWN_SECONDS = 45
OTP_MAX_SENDS_PER_HOUR = 3  # per phone number
OTP_MAX_PER_SESSION_PER_HOUR = 5
OTP_MAX_PER_IP_PER_HOUR = 10
VERIFIED_SESSION_MINUTES = 30

# --- Chat limits ------------------------------------------------------------
MAX_MESSAGE_CHARS = 1000
MAX_HISTORY_MESSAGES = 30  # messages sent to the model (a booking needs about 18)
STORED_HISTORY_MESSAGES = 60
SESSION_TTL_HOURS = 24  # old sessions and OTP rows are deleted after this
CHAT_PER_SESSION_PER_MINUTE = 20
CHAT_PER_IP_PER_MINUTE = 60

# --- Retrieval --------------------------------------------------------------
SEARCH_TOP_K = 6
DOC_INCLUSION_MAX_DISTANCE = 0.8  # cosine distance; chunks farther than this are dropped
MAX_CONTEXT_CHARS = 6000


def validate_for_startup():
    """Called once when the server starts. Fails early with a clear message."""
    problems = []
    key = os.getenv("OPENAI_API_KEY", "")
    if ASSISTANT_MODE not in ("preview", "openai"):
        problems.append("Choose preview or openai.")
    if ASSISTANT_MODE == "preview":
        if OTP_MODE != "demo":
            problems.append("Local preview requires demo verification.")
    elif not key:
        problems.append("OPENAI_API_KEY is missing (set it in .env or in Render's environment settings).")
    elif any(ch.isspace() for ch in key):
        problems.append(
            "OPENAI_API_KEY contains a space or line break inside it. Paste only the key, on one line."
        )
    else:
        if KEY_WAS_CLEANED:
            print(
                "Warning: OPENAI_API_KEY had spaces, a line break or quotation marks around it. "
                "They were removed, but please fix the value in your environment settings."
            )
        if not key.startswith("sk-"):
            print("Warning: OPENAI_API_KEY does not start with 'sk-'. Check that you pasted the whole key.")
    if OTP_MODE not in ("demo", "sms"):
        problems.append("OTP_MODE must be 'demo' or 'sms'.")
    if OTP_MODE == "sms" and (
        not os.getenv("OTP_SECRET")
        or len(OTP_SECRET.strip()) < 32
        or "*" in ALLOWED_ORIGINS
        or not os.getenv("DATA_DIR")
    ):
        problems.append(
            "OTP_MODE=sms needs a persistent DATA_DIR, restricted origins and 32+ character OTP_SECRET."
        )
    if OTP_MODE == "sms" and (not DATA_DIR.is_absolute() or (ADMIN_KEY and len(ADMIN_KEY) < 32)):
        problems.append("Use an absolute data path and disable admin or choose a strong ADMIN_KEY.")
    if problems:
        raise RuntimeError(" ".join(problems))
