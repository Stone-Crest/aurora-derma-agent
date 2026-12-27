# Publish the StoneCrest demo

Use this copy for the existing Stone-Crest/aurora-derma-agent repository. It includes public hosting addresses. A separate client can run the local preview without using your Render service. Change both data-pages attributes in docs/index.html and the allowed origins before deploying on another account.

## Repository layout

Extract the ZIP outside your checkout. Put the contents of the inner aurora-derma-agent folder at the root of your existing checkout. Keep your .git directory, configuration and data private. Review the diff, including obsolete files, before committing. Do not commit .env, database files, local test data or virtual environments. If credentials were ever committed, revoke and replace them separately. Check that Git tracks docs/index.html, docs/widget.js, the backend, requirements files and tools. Upload the files individually or push your commit. GitHub Pages does not unpack a ZIP.

## Render web service

Use the existing Python web service connected to the same branch. The service root is the repository root. Use Python 3.12, one worker, and /health for the health check.

- Build command for AI mode — `pip install -r requirements-ai.txt`
- Start command — `uvicorn aurora_derma.api:app --app-dir src --host 0.0.0.0 --port $PORT --workers 1`
- Set `ALLOWED_ORIGINS=https://stone-crest.github.io` without a repository path or trailing slash.
- Set `ASSISTANT_MODE=openai` and a new private OPENAI_API_KEY in Render for AI replies. Set `OTP_MODE=demo` for this fictional portfolio. Use a fresh isolated DATA_DIR for demos. Never point demo mode at patient data. If persistence matters, mount persistent storage and set DATA_DIR to that path.
- For a no-key preview use `ASSISTANT_MODE=preview` and `pip install -r requirements.txt`. No live AI requests will be made.
- Leave CHATBOT_API_KEY unset for a direct browser demo. If you require this key, use a trusted proxy to inject it instead. Never embed private keys in frontend files. Disable admin access unless testing on a protected backend. Set upstream rate limits and usage alerts before making paid endpoints public. CORS alone cannot prevent API abuse.

## GitHub Pages

Select Settings → Pages → Deploy from a branch → main → /docs → Save. If your current deployment already uses this source, keep it. Publish only the docs folder. The expected website is https://stone-crest.github.io/aurora-derma-agent/ and its API is https://aurora-derma-agent.onrender.com. The widget uses the Render address on that Pages origin only. When served from FastAPI it uses the current origin. Opening index.html from disk does not start the service.

## Check after deploying both halves

Open /health on Render and verify the mode. For AI questions wait for knowledge_ready to be true. Use /test-chat for an isolated widget check and /staff on the backend for the optional appointment viewer. Reload the Pages URL, start a fake booking, confirm, enter the demo code and check the receipt. If the widget fails, inspect the browser Network requests to /chat, /confirm and /verify. A missing route may mean Render is still running the older build. A 401 may indicate that CHATBOT_API_KEY is set. A CORS error warrants checking the exact public origin. Never enter patient information in the public demo.
