"""Stdlib-only core of the MIND for Omi app: settings, auth checks and formatting.

Kept free of third-party imports so the repository CI (which installs only
PyYAML) can run the formatting and authorization tests hermetically.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

MAX_BODY_BYTES = 1_000_000
MAX_TRANSCRIPT_CHARS = 20_000
MAX_TITLE_CHARS = 120
REQUEST_TIMEOUT_SECONDS = 10.0
RECEIPT_CACHE_SIZE = 1024
DEFAULT_MIND_BASE_URL = "https://m-i-n-d.ai"
TRUNCATION_MARKER = "\n...[transcript truncated]"


@dataclass(frozen=True)
class Settings:
    mind_api_key: str
    mind_base_url: str
    allowed_uids: frozenset[str]
    webhook_secret: str = ""

    @classmethod
    def from_env(cls) -> Settings:
        return cls(
            mind_api_key=os.environ.get("MIND_API_KEY", "").strip(),
            mind_base_url=(os.environ.get("MIND_BASE_URL", "").strip() or DEFAULT_MIND_BASE_URL).rstrip("/"),
            allowed_uids=frozenset(
                part.strip() for part in os.environ.get("OMI_ALLOWED_UIDS", "").split(",") if part.strip()
            ),
            webhook_secret=os.environ.get("OMI_WEBHOOK_SECRET", "").strip(),
        )

    @property
    def configured(self) -> bool:
        return self.mind_api_key.startswith("mind_") and bool(self.mind_base_url) and bool(self.allowed_uids) and bool(self.webhook_secret)

    def allows(self, uid: str) -> bool:
        # Compare bytes: compare_digest raises TypeError for non-ASCII str input.
        given = uid.encode()
        return any(hmac.compare_digest(given, allowed.encode()) for allowed in self.allowed_uids)

    def token_ok(self, token: str) -> bool:
        """The uid is caller-controlled, so every delivery must also carry the shared secret."""
        return bool(self.webhook_secret) and hmac.compare_digest(token.encode(), self.webhook_secret.encode())


class ReceiptCache:
    """Bounded in-process map of delivery key -> MIND entry id, so retried deliveries don't duplicate entries."""

    def __init__(self, size: int = RECEIPT_CACHE_SIZE) -> None:
        self._size = size
        self._items: OrderedDict[str, str] = OrderedDict()

    def get(self, key: str) -> str | None:
        value = self._items.get(key)
        if value is not None:
            self._items.move_to_end(key)
        return value

    def put(self, key: str, entry_id: str) -> None:
        self._items[key] = entry_id
        self._items.move_to_end(key)
        while len(self._items) > self._size:
            self._items.popitem(last=False)


def delivery_key(uid: str, idempotency_header: str, entry: dict[str, Any]) -> str:
    """Omi's X-Omi-Idempotency-Key when sent, otherwise a hash of the uid and the exact entry."""
    header = idempotency_header.strip()
    if header:
        # Hash rather than truncate long keys so distinct keys never collide.
        return f"{uid}:hdr:{header}" if len(header) <= 200 else f"{uid}:hdrsha:{hashlib.sha256(header.encode()).hexdigest()}"
    digest = hashlib.sha256(json.dumps(entry, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    return f"{uid}:sha:{digest}"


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


def utc_label(value: str) -> str:
    """Format an ISO timestamp as ' on YYYY-MM-DD HH:MM UTC', converting any offset to UTC."""
    if not value:
        return ""
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc).strftime(" on %Y-%m-%d %H:%M UTC")
    except (ValueError, OverflowError):
        return ""


def conversation_to_entry(conversation: Any) -> dict[str, Any] | None:
    """Build a MIND entry from an Omi conversation, or None if there is nothing to save."""
    if not isinstance(conversation, dict) or conversation.get("discarded") is True:
        return None
    structured = conversation.get("structured") if isinstance(conversation.get("structured"), dict) else {}
    raw_segments = conversation.get("transcript_segments")
    segments = [s for s in raw_segments if isinstance(s, dict) and _text(s.get("text"))] if isinstance(raw_segments, list) else []
    title = _text(structured.get("title"))
    overview = _text(structured.get("overview"))
    actions = structured.get("action_items") if isinstance(structured.get("action_items"), list) else []
    action_lines = [
        f"- [{'x' if a.get('completed') is True else ' '}] {_text(a.get('description'))}"
        for a in actions
        if isinstance(a, dict) and _text(a.get("description"))
    ]
    if not title and not overview and not segments and not action_lines:
        return None

    if not title:
        words = " ".join(_text(s.get("text")) for s in segments).split()
        title = " ".join(words[:10]) or "Omi conversation"
    title = title[:MAX_TITLE_CHARS]

    date_label = utc_label(_text(conversation.get("started_at")) or _text(conversation.get("created_at")))
    category = _text(structured.get("category"))

    lines = [f"Omi conversation{date_label}{f' ({category})' if category else ''}."]
    if overview:
        lines += ["", "Summary:", overview]
    if action_lines:
        lines += ["", "Action items:", *action_lines]
    if segments:
        transcript = "\n".join(f"{_speaker(s)}: {_text(s.get('text'))}" for s in segments)
        if len(transcript) > MAX_TRANSCRIPT_CHARS:
            transcript = transcript[: MAX_TRANSCRIPT_CHARS - len(TRUNCATION_MARKER)] + TRUNCATION_MARKER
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


def entry_id_from_response(data: Any) -> str:
    """Return the entry id from a MIND create response, or raise ValueError for an unexpected body."""
    if not isinstance(data, dict):
        raise ValueError("invalid MIND response")
    entry_id = data.get("entry_id") or data.get("id")
    if not isinstance(entry_id, (str, int)) or isinstance(entry_id, bool) or not str(entry_id).strip():
        raise ValueError("invalid MIND response")
    return str(entry_id)
