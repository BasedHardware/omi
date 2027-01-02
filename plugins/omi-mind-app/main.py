"""Omi memory-trigger app that saves each conversation into the user's MIND.

MIND (https://m-i-n-d.ai) is a persistent memory and knowledge graph shared by
the user's AI agents. This self-hosted bridge receives Omi's "memory created"
webhook and writes the conversation (summary, action items, transcript) as a
private MIND entry through the public REST API. It serves one MIND account: every
allowlisted uid writes with the single configured MIND key.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from mind_entry import (
    MAX_BODY_BYTES,
    REQUEST_TIMEOUT_SECONDS,
    ReceiptCache,
    Settings,
    conversation_to_entry,
    delivery_key,
    entry_id_from_response,
)


def _error(code: str, status: int) -> JSONResponse:
    return JSONResponse({"status": "error", "error": code}, status_code=status)


async def read_capped_body(request: Request, limit: int = MAX_BODY_BYTES) -> bytes | None:
    """Read the body without buffering more than `limit` bytes; None means it was too large."""
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > limit:
        return None
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > limit:
            return None
    return bytes(body)


async def save_entry(settings: Settings, entry: dict[str, Any], client: httpx.AsyncClient | None = None) -> str:
    owns_client = client is None
    client = client or httpx.AsyncClient(timeout=REQUEST_TIMEOUT_SECONDS)
    try:
        response = await client.post(
            f"{settings.mind_base_url}/developer/v1/entries",
            json=entry,
            headers={"X-API-Key": settings.mind_api_key, "Accept": "application/json"},
        )
        response.raise_for_status()
        try:
            return entry_id_from_response(response.json())
        except ValueError as exc:
            raise httpx.HTTPError("invalid MIND response") from exc
    finally:
        if owns_client:
            await client.aclose()


def create_app(settings: Settings | None = None) -> FastAPI:
    app = FastAPI(title="MIND for Omi")
    receipts = ReceiptCache()
    save_lock = asyncio.Lock()

    def current() -> Settings:
        return settings or Settings.from_env()

    @app.get("/health")
    async def health() -> dict[str, bool]:
        return {"ok": True}

    @app.get("/setup/status")
    async def setup_status(uid: str = "") -> dict[str, bool]:
        s = current()
        return {"is_setup_completed": bool(uid) and s.configured and s.allows(uid)}

    @app.post("/webhook/memory")
    async def memory_webhook(request: Request, uid: str = "", token: str = "") -> JSONResponse:
        s = current()
        if not s.configured:
            return _error("not_configured", 503)
        if not s.token_ok(token):
            return _error("unauthorized", 401)
        if not uid or not s.allows(uid):
            # Ignore deliveries for anyone not on the allowlist.
            return JSONResponse({"status": "ignored"})
        body = await read_capped_body(request)
        if body is None:
            return _error("payload_too_large", 413)
        try:
            conversation = json.loads(body)
        except ValueError:
            return _error("invalid_json", 400)
        entry = conversation_to_entry(conversation)
        if entry is None:
            return JSONResponse({"status": "skipped"})
        # Omi's webhook sender sets Idempotency-Key; the older X-Omi-Idempotency-Key is still accepted.
        idem = request.headers.get("idempotency-key") or request.headers.get("x-omi-idempotency-key", "")
        key = delivery_key(uid, idem, entry)
        # Serialize saves so a retry that races the first delivery still finds its receipt.
        async with save_lock:
            existing = receipts.get(key)
            if existing is not None:
                return JSONResponse({"status": "saved", "entry_id": existing, "duplicate": True})
            try:
                entry_id = await save_entry(s, entry)
            except httpx.HTTPStatusError as exc:
                code = "mind_key_rejected" if exc.response.status_code in (401, 403) else "mind_api_error"
                return _error(code, 502)
            except httpx.HTTPError:
                return _error("mind_unreachable", 502)
            receipts.put(key, entry_id)
        return JSONResponse({"status": "saved", "entry_id": entry_id})

    return app


app = create_app()
