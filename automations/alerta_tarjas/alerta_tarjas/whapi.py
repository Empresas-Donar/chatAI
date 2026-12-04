"""Whapi text send. The token is read from the environment and never logged."""

from __future__ import annotations

import os

import httpx

from alerta_tarjas.decision import prueba_destination


class WhapiConfigError(RuntimeError):
    """WHAPI_URL or WHAPI_TOKEN is missing. No request was made."""


def _config() -> tuple[str, str]:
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


def post_text(
    to: str,
    body: str,
    *,
    allow_farms: bool = True,
    blocked: set[str] | None = None,
    client: httpx.Client | None = None,
) -> tuple[int, str]:
    """POST /messages/text. allow_farms is false only for the prueba command."""
    if not allow_farms:
        prueba_destination(to, blocked)
    url, token = _config()
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }
    payload = {"to": to, "body": body}
    endpoint = f"{url}/messages/text"
    if client is None:
        response = httpx.post(endpoint, headers=headers, json=payload, timeout=30)
    else:
        response = client.post(endpoint, headers=headers, json=payload)
    return response.status_code, response.text
