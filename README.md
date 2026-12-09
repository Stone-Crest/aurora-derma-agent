# Aurora derma agent: backend

FastAPI backend for the clinic assistant. Answers questions from the knowledge base, books, cancels and reschedules
appointments, and only does so for a mobile number verified by a one-time code.

## What is in this folder

```
src/aurora_derma/
  config.py        settings from .env
  clinic.py        clinic facts from the JSON, date/phone helpers, one clock
  db.py            SQLite tables: appointments, sessions, otp_codes
  schedule.py      free slots (Python decides, never the model)
  bookings.py      book, cancel, reschedule, fees
  otp.py           send and check one-time codes (demo mode and sms mode)
  sessions.py      server-side chat sessions (history and who is verified)
  actions.py       the verification gate: book/cancel/reschedule only for the verified number
  guardrails.py    emergency check, no-medicine check, no unconfirmed-booking claims
  prompts.py       system prompt
  knowledge.py     builds the search index from knowledge_base/
  tools.py         the tools the model can call
  agent.py         the model + tools loop
  chat_service.py  one chat turn (code interception, guardrails, saving)
  ratelimit.py     simple rate limits
  api.py           FastAPI: /health /chat /reset /admin/appointments
tests/             run with: uv run pytest   (no API key needed)
docs/test_chat.html  a plain test page for the API
```

## Set up (in your existing aurora-derma-agent project)

1. Copy `src\aurora_derma\*` into your project's `src\aurora_derma\` (replace what is there), `tests\*` into `tests\`,
   and `docs\test_chat.html` into `docs\`.
2. Put the latest `aurora_clinic_overview.md` and `aurora_clinic_structured_data.json` in `knowledge_base\`.
3. Add these lines to `.env` (see `.env.example`). Keep `CHATBOT_API_KEY` empty while testing locally:
   `OTP_MODE=demo`, `OTP_SECRET=...`, `ADMIN_KEY=...`
4. Add `data/` to `.gitignore` (the database and search index live there).
5. Optional clean-up: `uv remove langchain-community` (no longer used).

## Run the tests

```powershell
uv run pytest
```

They cover slots, double booking (20 threads, one winner), cancel/reschedule, OTP (hashing, expiry, 5 tries,
cooldown, hourly limit), the rule that nothing changes without verification, emergencies, and whole chat turns.

## Run the server

```powershell
uv run uvicorn aurora_derma.api:app --reload
```

Open http://127.0.0.1:8000/docs to try it, or open `docs/test_chat.html` in your browser. The first seconds after
start the search index is still building: `/health` shows `knowledge_ready: true` when it is done.

Try it from PowerShell:

```powershell
$base = "http://127.0.0.1:8000"
Invoke-RestMethod "$base/health"
$body = @{ message = "What are your timings on Saturday?" } | ConvertTo-Json
$r = Invoke-RestMethod -Uri "$base/chat" -Method Post -Body $body -ContentType "application/json"
$r.answer
$body = @{ message = "I want to book a first visit"; session_id = $r.session_id } | ConvertTo-Json
(Invoke-RestMethod -Uri "$base/chat" -Method Post -Body $body -ContentType "application/json").answer
```

## How verification works

- The server creates the session id. The browser only sends it back. An id the server did not issue is ignored.
- When the patient says yes to a booking, the model calls `send_otp`. In demo mode the code is `123456` and the bot says
  so. In sms mode the code goes by SMS and the model never sees it.
- The patient types the 6 digits. `chat_service.py` checks them in Python and the digits are never stored in the history.
- Only then can `book_slot`, `cancel_booking` and `reschedule_booking` run, and they always use the verified number.
  The model has no way to pass a different phone number.
- Verification lasts 30 minutes. A different number needs a new code.

## Going live with real SMS

1. Pick a provider and finish its registration (in India this usually involves DLT registration; start early).
2. Write a function `send(phone, text)` for the provider that raises an exception on failure.
3. Register it at startup: `from aurora_derma import otp; otp.register_sms_sender(send)`.
4. Set `OTP_MODE=sms` and a long random `OTP_SECRET`. The server refuses to start in sms mode with the default secret.

## Deploy on Render

| Field | Value |
| --- | --- |
| Build command | `pip install -r requirements.txt` |
| Start command | `uvicorn aurora_derma.api:app --host 0.0.0.0 --port $PORT` |
| Health check path | `/health` |
| Environment | `PYTHONPATH=src`, `OPENAI_API_KEY`, `CHATBOT_API_KEY`, `ADMIN_KEY`, `OTP_MODE`, `OTP_SECRET`, `ALLOWED_ORIGINS=https://stone-crest.github.io` |

Create requirements first: `uv export --no-hashes --no-dev --no-emit-project -o requirements.txt`
Using `PYTHONPATH=src` means Render does not need to install the package itself.

## Known limits (demo level)

- SQLite lives on the server's disk. Render's free tier wipes it on restart, so bookings and sessions reset.
  Moving to Supabase Postgres is the next step for a real clinic.
- One server process only (the rate limits and session locks are in memory).
- Demo OTP is not security. Do not show it to a real patient.
- No reminders, confirmation messages or clinic notifications yet.
