"""Shared hosted MCP conversation card schemas for lists, detail, batch and search."""

from typing import Any, Dict

from utils.mcp_server import detail_views, search_views
from utils.mcp_server.helpers import CONVERSATION_KINDS, MCP_RECORDED_CLOCKS

DATETIME_OR_NULL = {"type": ["string", "null"], "format": "date-time"}

_CONVERSATION_TIMESTAMPS: Dict[str, Any] = {
    "created_at": DATETIME_OR_NULL,
    "started_at": {
        **DATETIME_OR_NULL,
        "description": "Capture time, estimated when clock is estimated_device.",
    },
    "is_backfill": {"type": "boolean", "description": "Server arrival more than seven days after recording."},
    "arrival_at": {
        **DATETIME_OR_NULL,
        "description": "When the server first stored the card, or a later reprocess for cards recorded before 2026-10-29.",
    },
    "updated_at": {**DATETIME_OR_NULL, "description": "Firestore document revision at read time."},
    "finished_at": DATETIME_OR_NULL,
}

CONVERSATION_CARD_FIELDS: Dict[str, Any] = {
    'source': {'type': ['string', 'null']},
    'discarded': {'type': 'boolean'},
    'status': {
        'type': ['string', 'null'],
        'description': 'in_progress or processing means still being captured or written',
    },
    'kind': {
        'type': 'string',
        'enum': list(CONVERSATION_KINDS),
        'description': "media and background are not the user's own conversation (TV, other people nearby)",
    },
    'shown_on_home': {'type': 'boolean', 'description': 'false when Home hides the card'},
    'clock': {'type': 'string', 'enum': list(MCP_RECORDED_CLOCKS)},
    'summary_covers_through': {**DATETIME_OR_NULL, 'description': 'Last speech the stored summary covers'},
    'duration_seconds': {
        'type': ['integer', 'null'],
        'description': 'Speech span of the transcript; null on list and search cards, which carry no transcript',
    },
    'is_call': {'type': ['boolean', 'null']},
    'call_platform': {'type': ['string', 'null']},
    'calendar_event_id': {'type': ['string', 'null']},
    'revision': search_views.CARD_REVISION_OUTPUT,
    **_CONVERSATION_TIMESTAMPS,
    "participants_included": {
        "type": "boolean",
        "description": "Whether stored transcript speaker mappings were loaded; false also for locked content",
    },
    "participants": {
        "type": "array",
        "items": {
            "type": "object",
            "properties": {
                "speaker_id": {
                    "type": ["integer", "string", "null"],
                    "description": "Legacy nullable field; display voice identity is speaker_key",
                },
                "speaker_key": {"type": "string"},
                "speaker_label": {"type": "string"},
                "person_id": {"type": ["string", "null"]},
                "is_user": {"type": "boolean"},
            },
        },
    },
    "person_ids": {"type": "array", "items": {"type": "string"}},
}

DETAIL_CARD_FIELDS: Dict[str, Any] = {
    **CONVERSATION_CARD_FIELDS,
    'transcript': detail_views.LINES_OUTPUT,
    'transcript_range': detail_views.RANGE_OUTPUT,
}

LIST_CARD_FIELDS: Dict[str, Any] = {**DETAIL_CARD_FIELDS, **detail_views.LIST_TRANSCRIPT_OUTPUT}
