"""Omi memory-trigger app that saves each conversation into the user's MIND.

MIND (https://m-i-n-d.ai) is a persistent memory and knowledge graph shared by
the user's AI agents. This self-hosted bridge receives Omi's "memory created"
webhook and writes the conversation (summary, action items, transcript) as a
private MIND entry through the public REST API.
"""

from __future__ import annotations

import hmac
import os
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

MAX_BODY_BYTES = 1_000_000
MAX_TRANSCRIPT_CHARS = 20_000
MAX_TITLE_CHARS = 120
REQUEST_TIMEOUT_SECONDS = 10.0


@dataclass(frozen=True)
class Settings:
    mind_api_key: str
    mind_base_url: str
    allowed_uids: frozenset[str]

    @classmethod
    def from_env(cls) -> Settings:
        return cls(
            mind_api_key=os.environ.get("MIND_API_KEY", "").strip(),
            mind_base_url=os.environ.get("MIND_BASE_URL", "https://m-i-n-d.ai").rstrip("/"),
            allowed_uids=frozenset(
                part.strip() for part in os.environ.get("OMI_ALLOWED_UIDS", "").split(",") if part.strip()
            ),
        )

    @property
    def configured(self) -> bool:
        return bool(self.mind_api_key) and bool(self.allowed_uids)

    def allows(self, uid: str) -> bool:
        return any(hmac.compare_digest(uid, allowed) for allowed in self.allowed_uids)


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _speaker(segment: dict[str, Any]) -> str:
    if segment.get("is_user") is True:
        return "Me"
    name = _text(segment.get("speaker_name"))
    if name:
        return name
    speaker_id = segment.get("speakerId")
    if isinstance(speaker_id, int) and not isinstance(speaker_id, bool):
        return f"Speaker {speaker_id}"
    return _text(segment.get("speaker")) or "Speaker"


def _slug(value: str) -> str:
    out = "".join(ch if ch.isalnum() else "-" for ch in value.lower())
    while "--" in out:
        out = out.replace("--", "-")
    return out.strip("-")[:40]


def conversation_to_entry(conversation: Any) -> dict[str, Any] | None:
    """Build a MIND entry from an Omi conversation, or None if there is nothing to save."""
    if not isinstance(conversation, dict) or conversation.get("discarded") is True:
        return None
    structured = conversation.get("structured") if isinstance(conversation.get("structured"), dict) else {}
    raw_segments = conversation.get("transcript_segments")
    segments = [s for s in raw_segments if isinstance(s, dict) and _text(s.get("text"))] if isinstance(raw_segments, list) else []
    title = _text(structured.get("title"))
    overview = _text(structured.get("overview"))
    if not title and not overview and not segments:
        return None

    if not title:
        words = " ".join(_text(s.get("text")) for s in segments).split()
        title = " ".join(words[:10]) or "Omi conversation"
    title = title[:MAX_TITLE_CHARS]

    when = _text(conversation.get("started_at")) or _text(conversation.get("created_at"))
    date_label = ""
    if when:
        try:
            date_label = datetime.fromisoformat(when.replace("Z", "+00:00")).strftime(" on %Y-%m-%d %H:%M UTC")
        except ValueError:
            date_label = ""
    category = _text(structured.get("category"))

    lines = [f"Omi conversation{date_label}{f' ({category})' if category else ''}."]
    if overview:
        lines += ["", "Summary:", overview]
    actions = structured.get("action_items") if isinstance(structured.get("action_items"), list) else []
    action_lines = [
        f"- [{'x' if a.get('completed') is True else ' '}] {_text(a.get('description'))}"
        for a in actions
        if isinstance(a, dict) and _text(a.get("description"))
    ]
    if action_lines:
        lines += ["", "Action items:", *action_lines]
    if segments:
        transcript = "\n".join(f"{_speaker(s)}: {_text(s.get('text'))}" for s in segments)
        if len(transcript) > MAX_TRANSCRIPT_CHARS:
            transcript = transcript[:MAX_TRANSCRIPT_CHARS] + "\n...[transcript truncated]"
        lines += ["", "Transcript:", transcript]
    conversation_id = _text(conversation.get("id"))
    if conversation_id:
        lines += ["", f"Omi conversation id: {conversation_id}"]

    tags = ["omi"]
    for extra in (category, _text(conversation.get("folder_name"))):
        slug = _slug(extra) if extra else ""
        if slug and slug not in tags:
            tags.append(slug)
    return {"title": title, "content": "\n".join(lines), "tags": tags, "source": "omi"}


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
        data = response.json()
        return str(data.get("entry_id") or data.get("id") or "")
    finally:
        if owns_client:
            await client.aclose()


def create_app(settings: Settings | None = None) -> FastAPI:
    app = FastAPI(title="MIND for Omi")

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
    async def memory_webhook(request: Request, uid: str = "") -> JSONResponse:
        s = current()
        if not s.configured:
            return JSONResponse({"status": "error", "error": "not_configured"}, status_code=503)
        if not uid or not s.allows(uid):
            # Ignore deliveries for anyone not on the allowlist.
            return JSONResponse({"status": "ignored"})
        body = await request.body()
        if len(body) > MAX_BODY_BYTES:
            return JSONResponse({"status": "error", "error": "payload_too_large"}, status_code=413)
        try:
            conversation = await request.json()
        except ValueError:
            return JSONResponse({"status": "error", "error": "invalid_json"}, status_code=400)
        entry = conversation_to_entry(conversation)
        if entry is None:
            return JSONResponse({"status": "skipped"})
        try:
            entry_id = await save_entry(s, entry)
        except httpx.HTTPStatusError as exc:
            code = "mind_key_rejected" if exc.response.status_code in (401, 403) else "mind_api_error"
            return JSONResponse({"status": "error", "error": code}, status_code=502)
        except httpx.HTTPError:
            return JSONResponse({"status": "error", "error": "mind_unreachable"}, status_code=502)
        return JSONResponse({"status": "saved", "entry_id": entry_id})

    return app


app = create_app()
