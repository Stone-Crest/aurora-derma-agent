"""Run the preview on localhost. Never bind publicly from the demo launcher."""

import os
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

import uvicorn

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))


def open_when_ready():
    for _ in range(40):
        time.sleep(0.4)
        try:
            with urllib.request.urlopen("http://127.0.0.1:8000/health", timeout=1):
                webbrowser.open("http://127.0.0.1:8000/")
                break
        except OSError:
            continue


if __name__ == "__main__":
    os.environ["ALLOWED_ORIGINS"] = ""  # Local preview is always same-origin.
    if "--open" in sys.argv:
        threading.Thread(target=open_when_ready, daemon=True).start()
    uvicorn.run("aurora_derma.api:app", host="127.0.0.1", port=8000, proxy_headers=False, access_log=False)
