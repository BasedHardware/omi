"""Authenticate Transport v2 tool deliveries and claim each signed nonce once."""

import asyncio
import os
import sqlite3
import time
from contextlib import closing
from pathlib import Path

import jwt
from fastapi import HTTPException, Request

from plugin_transport_wire import (
    DELIVERY_HEADER,
    canonical_payload,
    check_delivery,
    decode_token,
    nonce_key,
    nonce_ttl,
    single_header,
    verify_keyring,
)


def _consume_nonce(path: str, claims: dict) -> bool:
    with closing(sqlite3.connect(path, timeout=2)) as db, db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS omi_plugin_nonces "
            "(nonce TEXT PRIMARY KEY, expires INTEGER NOT NULL)"
        )
        db.execute("DELETE FROM omi_plugin_nonces WHERE expires <= ?", (int(time.time()),))
        ttl = nonce_ttl(claims)
        if ttl <= 0:
            return False
        result = db.execute(
            "INSERT OR IGNORE INTO omi_plugin_nonces VALUES (?, ?)",
            (nonce_key(claims), int(time.time()) + ttl + 1),
        )
        return result.rowcount == 1


async def require_tool_call(request: Request) -> dict:
    path = os.getenv("OMI_PLUGIN_REPLAY_DB_PATH", "")
    try:
        if not Path(path).is_absolute():
            raise ValueError("Missing replay database")
        keys = verify_keyring(os.getenv("OMI_PLUGIN_VERIFY_KEYS", ""))
    except ValueError:
        raise HTTPException(503, "omi_transport_not_configured") from None

    try:
        token = single_header(request, DELIVERY_HEADER)
        if not token:
            raise ValueError("Missing delivery credential")
        payload = await request.json()
        if not isinstance(payload, dict):
            raise ValueError("Invalid tool request")
        # Each allowed private app must sign for its own exact audience.
        app_id = payload.get("app_id")
        if not isinstance(app_id, str) or not app_id:
            raise ValueError("Missing app ID")
        claims = decode_token(token, app_id, "delivery", keys)
        check_delivery(request, claims, payload.get("uid"), canonical_payload(payload))
    except (ValueError, TypeError, RecursionError, jwt.PyJWTError):
        raise HTTPException(401, "unauthorized") from None

    try:
        if not await asyncio.to_thread(_consume_nonce, path, claims):
            raise HTTPException(401, "unauthorized")
    except (sqlite3.Error, OSError, ValueError):
        raise HTTPException(503, "omi_replay_unavailable") from None
    return payload
