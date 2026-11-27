"""Vercel Serverless Function entrypoint for the Pranaam Hospitals A2UI 1.0 FastAPI app."""

from __future__ import annotations

import sys
from pathlib import Path

SERVER_DIR = str(Path(__file__).resolve().parent.parent / "server")
if SERVER_DIR not in sys.path:
    sys.path.insert(0, SERVER_DIR)

from main import app  # noqa: E402, F401
