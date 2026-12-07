"""Vercel entrypoint. Vercel finds `app` here and serves the whole FastAPI app
as one function. Locally, use `uvicorn visa_agent.api:app` instead."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "src"))

from visa_agent.api import app  # noqa: E402,F401
