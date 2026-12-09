"""The web API. Run locally:  uv run uvicorn aurora_derma.api:app --reload
Endpoints: GET /health, POST /chat, POST /reset, GET /admin/appointments (needs ADMIN_KEY)."""
import hmac
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from . import config
from .agent import run_agent
from .chat_service import RateLimited, handle_chat
from .clinic import CLINIC_NAME, now_ist, parse_date
from .db import init_db
from .export import fetch_appointments
from .knowledge import INDEX
from .sessions import delete_session

log = logging.getLogger("aurora")


@asynccontextmanager
async def lifespan(app):
    config.validate_for_startup()
    init_db()
    INDEX.start_background()          # builds the search index without blocking the port from opening
    if config.OTP_MODE == "demo":
        print("OTP_MODE=demo: no SMS is sent and the code is fixed. Use this for demos only.")
    yield


app = FastAPI(title=f"{CLINIC_NAME} assistant", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=config.ALLOWED_ORIGINS,
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    session_id: str | None = None


class ChatResponse(BaseModel):
    answer: str
    session_id: str
    verified: bool
    phone_masked: str | None = None


class ResetRequest(BaseModel):
    session_id: str


def _same(a, b):
    return hmac.compare_digest(str(a or "").encode(), str(b or "").encode())


def _client_ip(request):
    # Behind Render's proxy the real address is in x-forwarded-for. Good enough for rate limiting a demo.
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else None


@app.get("/health")
def health():
    return {"status": "ok", "knowledge_ready": INDEX.ready.is_set(), "knowledge_error": INDEX.error,
            "otp_mode": config.OTP_MODE}


@app.post("/chat", response_model=ChatResponse)
def chat(req: ChatRequest, request: Request, x_api_key: str | None = Header(default=None)):
    # A normal (non-async) function: FastAPI runs it in a worker thread, so the model call never blocks the server.
    if config.CHATBOT_API_KEY and not _same(x_api_key, config.CHATBOT_API_KEY):
        raise HTTPException(status_code=401, detail="Invalid API key.")
    if not INDEX.ready.is_set():
        detail = "The assistant could not start. Please call the clinic." if INDEX.error else \
                 "The assistant is waking up. Please try again in a few seconds."
        raise HTTPException(status_code=503, detail=detail)
    try:
        return handle_chat(req.message, req.session_id, _client_ip(request), run_agent)
    except RateLimited:
        raise HTTPException(status_code=429, detail="You are sending messages too quickly. Please wait a moment.")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/reset")
def reset(req: ResetRequest, x_api_key: str | None = Header(default=None)):
    if config.CHATBOT_API_KEY and not _same(x_api_key, config.CHATBOT_API_KEY):
        raise HTTPException(status_code=401, detail="Invalid API key.")
    delete_session(req.session_id)
    return {"ok": True}


@app.get("/admin/appointments")
def admin_appointments(date: str | None = None, to: str | None = None, include_cancelled: bool = True,
                       x_admin_key: str | None = Header(default=None)):
    """Appointments from `date` to `to` (inclusive; default today, one day), for the receptionist.
    Switched off unless ADMIN_KEY is set. Used by docs/admin.html."""
    if not config.ADMIN_KEY or not _same(x_admin_key, config.ADMIN_KEY):
        raise HTTPException(status_code=403, detail="Not allowed.")
    try:
        start = parse_date(date) if date else now_ist().date()
        end = parse_date(to) if to else start
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if end < start or (end - start).days > 366:
        raise HTTPException(status_code=400, detail="'to' must be on or after 'date', and at most a year later.")
    rows = fetch_appointments(start, end, include_cancelled)
    return {"date": start.isoformat(), "from": start.isoformat(), "to": end.isoformat(), "appointments": rows}