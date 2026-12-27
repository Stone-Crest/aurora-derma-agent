"""Local clinic web service. Run from the extracted folder with python run.py."""

import asyncio
import hmac
import logging
import time
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from . import config, demo, otp
from .chat_service import RateLimited, _lock_for, decide, handle_chat
from .clinic import CLINIC_NAME, now_ist, parse_date
from .db import init_db
from .export import fetch_appointments
from .sessions import cleanup_old, delete_session

INDEX = None
ROOT = config.PROJECT_ROOT


async def sweep():
    while True:
        await asyncio.sleep(600)
        await asyncio.to_thread(cleanup_old)


def run_agent(question, history, session, now):
    if config.ASSISTANT_MODE == "preview":
        return demo.respond(question, history, session, now)
    if INDEX is None or not INDEX.ready.is_set():
        if INDEX is not None:
            INDEX.ensure_started()
        from .runtime import AgentResult

        return AgentResult("Clinic search is warming up. Use the appointment buttons or try again shortly.")
    from .agent import run_agent as run

    return run(question, history, session, now)


log = logging.getLogger("aurora")


@asynccontextmanager
async def lifespan(app):
    config.validate_for_startup()
    init_db()
    global INDEX
    cleanup_old()
    if config.OTP_MODE == "sms":
        otp.configure_sms()
    if config.ASSISTANT_MODE == "openai":
        from .knowledge import INDEX as index

        INDEX = index
        INDEX.start_background()
    task = asyncio.create_task(sweep())
    try:
        yield
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


app = FastAPI(title=f"{CLINIC_NAME} assistant", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=config.ALLOWED_ORIGINS,
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    session_id: str | None = Field(default=None, max_length=64)


class ChatResponse(BaseModel):
    answer: str
    session_id: str
    verified: bool
    phone_masked: str | None = None
    step: str
    choices: list[str] = Field(default_factory=list)
    token: str | None = None
    demo_code: str | None = None


class ResetRequest(BaseModel):
    session_id: str = Field(max_length=64)


def _same(a, b):
    return hmac.compare_digest(str(a or "").encode(), str(b or "").encode())


def _client_ip(request):
    return request.client.host if request.client else None


@app.exception_handler(RequestValidationError)
async def invalid(request, exc):
    return JSONResponse(status_code=422, content={"detail": "Invalid input. Check the format and try again."})


@app.middleware("http")
async def privacy(request, call_next):
    if request.url.path.startswith("/admin/"):
        origin = request.headers.get("origin")
        if origin and origin != str(request.base_url).rstrip("/"):
            return JSONResponse(status_code=403, content={"detail":"Use the staff page on this server."})
    start = time.monotonic()
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Server-Timing"] = f"app;dur={(time.monotonic() - start) * 1000:.1f}"
    return response


@app.get("/")
def home():
    return FileResponse(ROOT / "docs/index.html")


@app.get("/widget.js")
def widget():
    return FileResponse(ROOT / "docs/widget.js", media_type="text/javascript")


@app.get("/test-chat")
def test_chat_page():
    return FileResponse(ROOT / "tools/test_chat.html")


@app.get("/staff")
def staff():
    return FileResponse(ROOT / "tools/admin.html")


@app.get("/health")
def health():
    return {
        "status": "ok",
        "mode": config.ASSISTANT_MODE,
        "knowledge_ready": bool(INDEX and INDEX.ready.is_set()),
        "otp_mode": config.OTP_MODE,
    }


class Confirm(BaseModel):
    session_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{20,64}$")
    token: str = Field(pattern=r"^[a-zA-Z0-9_-]{20,64}$")
    model_config = {"extra": "forbid"}


class Verify(Confirm):
    code: str = Field(pattern=r"^[0-9]{6}$")


def process_decision(req, request, key):
    if config.CHATBOT_API_KEY and not _same(key, config.CHATBOT_API_KEY):
        raise HTTPException(401, "Invalid API key.")
    try:
        return decide(req.session_id, req.token, getattr(req, "code", None), _client_ip(request))
    except RateLimited:
        raise HTTPException(429, "Please wait a moment.")
    except ValueError:
        raise HTTPException(409, "Request expired or changed. Restart the chat.")


@app.post("/confirm", response_model=ChatResponse)
def confirm(req: Confirm, request: Request, x_api_key: str | None = Header(default=None)):
    return process_decision(req, request, x_api_key)


@app.post("/verify", response_model=ChatResponse)
def verify(req: Verify, request: Request, x_api_key: str | None = Header(default=None)):
    return process_decision(req, request, x_api_key)


@app.post("/chat", response_model=ChatResponse)
def chat(req: ChatRequest, request: Request, x_api_key: str | None = Header(default=None)):
    # A normal (non-async) function: FastAPI runs it in a worker thread, so the model call never blocks the server.
    if config.CHATBOT_API_KEY and not _same(x_api_key, config.CHATBOT_API_KEY):
        raise HTTPException(status_code=401, detail="Invalid API key.")
    try:
        return handle_chat(req.message, req.session_id, _client_ip(request), run_agent)
    except RateLimited:
        raise HTTPException(
            status_code=429, detail="You are sending messages too quickly. Please wait a moment."
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/reset")
def reset(req: ResetRequest, x_api_key: str | None = Header(default=None)):
    if config.CHATBOT_API_KEY and not _same(x_api_key, config.CHATBOT_API_KEY):
        raise HTTPException(status_code=401, detail="Invalid API key.")
    with _lock_for(req.session_id):
        delete_session(req.session_id)
    return {"ok": True}


@app.get("/admin/appointments")
def admin_appointments(
    date: str | None = None,
    to: str | None = None,
    include_cancelled: bool = True,
    x_admin_key: str | None = Header(default=None),
):
    """Appointments from `date` to `to` (inclusive; default today, one day), for the receptionist.
    Switched off unless ADMIN_KEY is set. Used by /staff."""
    if not config.ADMIN_KEY or not _same(x_admin_key, config.ADMIN_KEY):
        raise HTTPException(status_code=403, detail="Not allowed.")
    try:
        start = parse_date(date) if date else now_ist().date()
        end = parse_date(to) if to else start
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if end < start or (end - start).days > 366:
        raise HTTPException(
            status_code=400, detail="'to' must be on or after 'date', and at most a year later."
        )
    rows = fetch_appointments(start, end, include_cancelled)
    return {"date": start.isoformat(), "from": start.isoformat(), "to": end.isoformat(), "appointments": rows}
