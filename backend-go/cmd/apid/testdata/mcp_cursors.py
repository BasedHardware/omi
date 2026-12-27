"""Offline interoperability oracle using the actual backend codecs and synthetic keys."""

import json
import os
import sys
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "backend"))
os.environ.update(ENCRYPTION_SECRET="z" * 32, MEMORY_V3_CURSOR_SECRET="u" * 32)

from utils import conversation_page_cursor as speech
from utils.mcp_server import cursors, detail_cursors
from utils.mcp_server.errors import ToolExecutionError
from utils.memory import index_window as windows
from utils.memory import index_window_cursor as bookmark
from utils.memory import universal_list_cursor as memory


def reissue_memory(uid, token):
    key = memory.cursor_secret()
    state = memory.decode_universal_list_cursor(
        token, uid=uid, include_archive=False, include_pending_processing=False,
        device_scope="all", client_device_id=None, secret=key
    ).state
    windows.validate_window_cursors(state, uid)
    for kind in ("created", "updated"):
        name = "historical_" + kind + "_scan"
        pos = getattr(state, name)
        if pos is not None:
            scope = bookmark.query_scope({"uid": uid, "order": kind + "_at"})
            stamp, doc = bookmark.decode_cursor(pos.index_window_cursor, scope)
            new = windows.position_cursor(uid, kind, (stamp, doc))
            state = replace(state, **{name: replace(pos, index_window_cursor=new)})
    return memory.encode_universal_list_cursor(state, secret=key)


def reissue(uid, kind, token):
    if kind == "search_transcripts":
        scope = speech.query_scope(dict(surface="transcript-search-v1", uid=uid, query="spoken", start=None, end=None))
        return speech.encode_cursor(*speech.decode_cursor(token, scope), scope)
    if kind == "get_conversation_by_id":
        view = dict(conversation_id="c", max_segments=500, max_chars=4, fields=None,
                    summary_only=False, include_participants=True)
        pos = detail_cursors.decode_detail_cursor(token, uid=uid, filters=view)
        return detail_cursors.encode_detail_cursor(uid=uid, filters=view, position=pos, revision=pos.pop("revision", None))
    if kind in ("ingest", "ingest_utc"):
        suffix = "Z" if kind == "ingest" else "+00:00"
        since, _ = cursors.timestamp_keyset_position({"ts": "2025-01-01T00:00:00" + suffix, "id": "timestamp"})
        view = dict(ingested_since=cursors.serialize_timestamp(since), shown_only=True)
        pos = detail_cursors.open_mcp_cursor(token, uid=uid, filters=view, invalid=ToolExecutionError("bad ingest cursor"))
        assert pos["v"] == 1 and pos["query_started"]
        return detail_cursors.seal_mcp_cursor(uid=uid, filters=view, content=pos)
    shapes = {
        "get_conversations": dict(categories=[], start=None, end=None, shown_only=True),
        "get_screen_activity": dict(start=None, end=None, app="Ž<🌍&", group_by="none"),
        "get_chat_messages": {},
        "get_deleted_conversations": dict(deleted_since="2024-09-23T01:23:45.123000-04:00"),
        "get_action_items": dict(updated_since="2024-09-23T01:23:45.123000-04:00"),
        "get_daily_summaries": dict(start="2026-07-01", end="2026-07-03"),
        "get_memories": dict(categories=[], sort="updated_desc", reviewed=None, manually_added=None,
                             updated_after=None, include_activity=False, include_sensitive=True),
    }
    if kind == "window":
        kind = "get_memories"
        shapes[kind]["sort"] = "created_desc"
    args = dict(kind=kind, uid=uid, filters=shapes[kind])
    pos = cursors.decode_cursor(token, **args)
    if "uml" in pos:
        pos["uml"] = reissue_memory(uid, cursors.uml_position(pos))
    elif "offset" in pos:
        assert cursors.offset_position(pos) == 1
    elif kind == "get_screen_activity":
        cursors.keyset_position(pos)
    else:
        stamp, doc = cursors.timestamp_keyset_position(pos)
        pos = dict(ts=cursors.serialize_timestamp(stamp), id=doc)
    return cursors.encode_cursor(position=pos, **args)


data = json.load(sys.stdin)
print(json.dumps({k: reissue(data["uid"], k, v) for k, v in data["tokens"].items()}))
