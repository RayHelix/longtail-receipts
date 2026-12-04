"""ASGI entry point for platforms that auto-detect `app` (e.g. Vercel, many PaaS hosts).

Local use: `python -m receipts serve` (see README).
"""
from receipts.app import app  # noqa: F401
