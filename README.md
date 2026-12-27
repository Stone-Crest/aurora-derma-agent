# Aurora clinic assistant

For the existing GitHub Pages and Render setup, see [DEPLOY.md](DEPLOY.md).

The guided preview runs on one computer and saves fictional appointments in SQLite. The optional AI mode uses OpenAI and Chroma for clinic questions and tool selection. Both modes use the same server-controlled booking, rescheduling and cancellation flow.

## Run locally

Use Python 3.12 and run commands from the extracted folder. The Windows preview launcher always forces demo verification. For manual setup on Windows, use `.venv\Scripts\python.exe` in place of `.venv/bin/python` below.

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python run.py
```

Open [the clinic](http://127.0.0.1:8000/) through the server. Opening the HTML file alone cannot run the backend. See START-HERE.txt for a walkthrough. Local test data survives restart. To start with a fresh preview, stop the server and move the demo data folder to a private backup location.

## Optional features

- **Staff viewer** — Copy `.env.example` to `.env`, set a new random ADMIN_KEY and start with `python run.py` inside the activated environment. Open [staff appointments](http://127.0.0.1:8000/staff) and enter that key. The API denies access if the key is blank. The staff page lists appointments and supports CSV export. Keep exports private.
- **AI** — Install `python -m pip install -r requirements-ai.txt`, set ASSISTANT_MODE=openai and OPENAI_API_KEY in the local environment, then run `python run.py`. Leave OTP_MODE=demo for demonstrations. The index is cached by content and embedding model. Wait for knowledge_ready at /health before asking AI questions. The appointment buttons work independently of model availability. Chat and embedding calls can incur charges. General chat text and clinic material can be processed externally. Use fictional data. Do not put confidential details into free text.
- **SMS transport** — For an authorised test number, set OTP_MODE=sms in AI mode, an absolute DATA_DIR on a persistent volume, a random OTP_SECRET of at least 32 characters, TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN and TWILIO_FROM. Generate secrets separately with `python -c "import secrets; print(secrets.token_urlsafe(32))"`. Verify sender, country, template and consent requirements with the provider first. The implementation sends OTPs through Twilio. Provider acceptance does not guarantee delivery. This is not an appointment notification service. Use a dedicated test environment. Preview and SMS use separate database filenames. Keep SMS mode off on the sample website until you replace its demo copy.
- **Private keys** — Do not place secret keys in the JavaScript or HTML. Leave CHATBOT_API_KEY blank locally. If configured, a trusted proxy must supply x-api-key when forwarding requests. Restrict browser origins to intended domains. Run a single worker. Keep the local launcher private. For a hosted fictional demo follow DEPLOY.md and use a dedicated service with isolated storage. Do not use this demo with real patient data.
- **Storage** — Demo uses data/aurora.db. SMS uses DATA_DIR/appointments.db. In an activated shell set PYTHONPATH to src. Run `python -m aurora_derma.backup /private/path/new-snapshot.db` using an existing private directory. The snapshot includes sensitive session data. Protect it and test restoration on a separate machine. Restoring requires a stopped server and a clean data directory without old SQLite sidecar files. Do not restore demo data to SMS mode. Plan encrypted backups, expiry, access controls and recovery before any deployment.

## What enforces a booking

The language model can query the knowledge base, fees and availability or request a guided flow. It has no database write tools. The server asks for details separately and returns a review token. The widget sends that token to /confirm and uses /verify for the six-digit code. A fresh approval and verification are required for each change. A second visit on one day needs another explicit confirmation. The appointment and receipt commit together. Retrying the final request with the same token while the receipt is current returns the recorded outcome. Starting another conversation or resetting clears that session state. Keep your booking ID.

Only the database on this server is checked. Appointments entered elsewhere are invisible. Staff must reconcile calendars before relying on availability. The sample does not include WhatsApp, phone calling, appointment reminders, two-way calendar sync or multi-clinic hosting.

## Test and evaluate

In a fresh virtual environment, install requirements-ai.txt and pytest, then run `python -m pytest -q` from the project root. Without AI dependencies the optional integration test skips. Tests use temporary databases, simulated model and SMS responses and local test embeddings. The original tests have been adapted for the separate verification endpoint, stricter claim rules and explicit test clock.

For optional retrieval evaluation set PYTHONPATH to src, install AI dependencies and run `python -m aurora_derma.benchmark`. Add `--live` only if you want paid API calls for 200 synthetic multilingual queries. The benchmark checks keyword retrieval, not response correctness. Review real answers with the clinic. The API returns Server-Timing and logs model token counts without prompt content. Check provider billing for actual costs.

## Before any real clinic trial

Replace the fictional site and knowledge files, including annual holidays, fee rules, phone and address. Schedule and test backups. Validate staff authentication, secure transport, provider settings, privacy notices, access logs, retention, human escalation and clinical wording. Sessions expire after 24 hours of inactivity. The browser keeps chat in memory and resets after 15 idle minutes. Appointments persist until managed by the operator. Data files are not encrypted by this application. Rate limits and locks are process-local. Use an authenticated gateway and independent privacy and safety review. Automated emergency detection is a limited language filter and can miss or misclassify messages. This tool is for administrative support only.
