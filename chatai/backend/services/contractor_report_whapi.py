"""Whapi text and document sends. The token is read from the environment and never logged."""

from __future__ import annotations

import base64
import os

import httpx

from services.contractor_report_alert import personal_destination
from services.contractor_report_alert import trial_destination


class WhapiConfigError(RuntimeError):
    """WHAPI_URL or WHAPI_TOKEN is missing. No request was made."""


def require_config() -> tuple[str, str]:
    url = (os.environ.get("WHAPI_URL") or "").strip().rstrip("/")
    token = (os.environ.get("WHAPI_TOKEN") or "").strip()
    if not url or not token:
        raise WhapiConfigError("WHAPI_URL or WHAPI_TOKEN is missing")
    return url, token


def redact(text: str) -> str:
    cleaned = text or ""
    for key in ("WHAPI_TOKEN", "WHAPI_PHONE"):
        secret = (os.environ.get(key) or "").strip()
        if secret:
            cleaned = cleaned.replace(secret, "[redacted]")
    return cleaned


def _headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }


def _post(endpoint: str, payload: dict, token: str, client: httpx.Client | None, timeout: float):
    headers = _headers(token)
    if client is None:
        response = httpx.post(endpoint, headers=headers, json=payload, timeout=timeout)
    else:
        response = client.post(endpoint, headers=headers, json=payload)
    return response.status_code, response.text


def post_text(
    to: str,
    body: str,
    *,
    allow_farms: bool = False,
    blocked: set[str] | None = None,
    personal: bool = False,
    client: httpx.Client | None = None,
) -> tuple[int, str]:
    """POST /messages/text. A trial is either the test group or one personal phone."""
    if personal:
        to = personal_destination(to, blocked)
    elif not allow_farms:
        trial_destination(to, blocked)
    url, token = require_config()
    return _post(f"{url}/messages/text", {"to": to, "body": body}, token, client, 30)


def post_document(
    to: str,
    filename: str,
    content: bytes,
    *,
    allow_farms: bool = False,
    blocked: set[str] | None = None,
    personal: bool = False,
    client: httpx.Client | None = None,
    caption: str | None = None,
) -> tuple[int, str]:
    """POST /messages/document. media is a PDF data URI. The body is not logged.

    caption is the text shown under the document in the chat.
    """
    if personal:
        to = personal_destination(to, blocked)
    elif not allow_farms:
        trial_destination(to, blocked)
    url, token = require_config()
    encoded = base64.b64encode(content).decode("ascii")
    payload = {
        "to": to,
        "media": f"data:application/pdf;base64,{encoded}",
        "filename": filename,
        "mime_type": "application/pdf",
    }
    if (caption or "").strip():
        payload["caption"] = caption.strip()
    return _post(f"{url}/messages/document", payload, token, client, 120)
