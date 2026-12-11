"""JSON Schema definitions for the hosted MCP ``create_conversation`` tool."""

from typing import Any, Dict

from models.conversation_enums import ConversationSource, ExternalIntegrationConversationSource
from utils.conversations.external_create import (
    ALLOWED_MCP_SEGMENT_SOURCES,
    MAX_EXTERNAL_ID_CHARS,
    MAX_EXTERNAL_SEGMENTS,
    MAX_EXTERNAL_TEXT_CHARS,
    MAX_SOURCE_SPEC_CHARS,
)

_TEXT_SOURCE_ENUM = [s.value for s in ExternalIntegrationConversationSource]
_SEGMENT_SOURCE_ENUM = [s.value for s in ALLOWED_MCP_SEGMENT_SOURCES]

CREATE_CONVERSATION_INPUT_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "text": {
            "type": "string",
            "minLength": 1,
            "maxLength": MAX_EXTERNAL_TEXT_CHARS,
            "description": (
                "Plain conversation text or transcript (1 to 100,000 characters). "
                "Mutually exclusive with transcript_segments."
            ),
        },
        "transcript_segments": {
            "type": "array",
            "minItems": 1,
            "maxItems": MAX_EXTERNAL_SEGMENTS,
            "description": (
                "Structured transcript segments (1 to 500 items) preserving speaker and timing info. "
                "Mutually exclusive with text."
            ),
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["text", "start", "end"],
                "properties": {
                    "text": {"type": "string", "minLength": 1, "description": "Spoken text in this segment"},
                    "start": {"type": "number", "minimum": 0, "description": "Start offset in seconds"},
                    "end": {"type": "number", "exclusiveMinimum": 0, "description": "End offset in seconds (> start)"},
                    "speaker": {"type": "string", "description": "Speaker identifier (e.g. SPEAKER_00)"},
                    "speaker_id": {"type": "integer", "minimum": 0, "description": "Non-negative numeric speaker ID"},
                    "is_user": {
                        "type": "boolean",
                        "default": False,
                        "description": "Whether the owner spoke this turn",
                    },
                    "person_id": {"type": "string", "description": "Saved Omi person ID if known"},
                },
            },
        },
        "text_source": {
            "type": "string",
            "enum": _TEXT_SOURCE_ENUM,
            "default": ExternalIntegrationConversationSource.other.value,
            "description": "Text source classification when supplying text: audio_transcript, message, or other_text",
        },
        "text_source_spec": {
            "type": "string",
            "maxLength": MAX_SOURCE_SPEC_CHARS,
            "description": "Optional provenance label (e.g. 'bee', 'email', 'slack')",
        },
        "source": {
            "type": "string",
            "enum": _SEGMENT_SOURCE_ENUM,
            "default": ConversationSource.external_integration.value,
            "description": "Conversation source when supplying transcript_segments (default: external_integration)",
        },
        "started_at": {
            "type": "string",
            "format": "date-time",
            "description": "Original ISO 8601 start timestamp (preserves historical date; defaults to now UTC)",
        },
        "finished_at": {
            "type": "string",
            "format": "date-time",
            "description": "Original ISO 8601 end timestamp (defaults to started_at + duration)",
        },
        "language": {
            "type": "string",
            "default": "en",
            "description": "ISO language code (e.g. 'en', 'es', 'fr')",
        },
        "external_id": {
            "type": "string",
            "minLength": 1,
            "maxLength": MAX_EXTERNAL_ID_CHARS,
            "description": (
                "Stable caller-supplied identifier for idempotent migration retries (e.g. 'bee:conv-123'). "
                "Re-sending the same external_id returns the existing record without creating a duplicate."
            ),
        },
        "folder_id": {
            "type": "string",
            "minLength": 1,
            "maxLength": MAX_EXTERNAL_ID_CHARS,
            "description": "Optional folder ID from your Omi folders (transcript_segments imports)",
        },
        "geolocation": {
            "type": "object",
            "description": "Optional geolocation ({latitude, longitude, address?})",
            "required": ["latitude", "longitude"],
            "properties": {
                "latitude": {"type": "number"},
                "longitude": {"type": "number"},
                "address": {"type": "string"},
            },
        },
        "extract_memories": {
            "type": "boolean",
            "default": True,
            "description": (
                "When true (default), Omi extracts memories/facts from the imported conversation according to "
                "account processing rules. Set to false when importing facts separately with create_memories "
                "to avoid duplicate fact extraction."
            ),
        },
    },
}

CREATE_CONVERSATION_SUCCESS_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "required": [
        "success",
        "outcome",
        "conversation_id",
        "status",
        "discarded",
        "visibility",
        "memory_extraction",
    ],
    "properties": {
        "success": {"type": "boolean"},
        "outcome": {"type": "string", "enum": ["created", "duplicate", "tombstoned"]},
        "conversation_id": {"type": "string"},
        "external_id": {"type": ["string", "null"]},
        "status": {"type": "string"},
        "discarded": {"type": "boolean"},
        "deleted": {"type": "boolean"},
        "processing_deferred": {"type": "boolean"},
        "visibility": {"type": "string", "enum": ["visible", "discarded", "processing", "deferred", "deleted"]},
        "memory_extraction": {"type": "string", "enum": ["completed", "pending", "skipped"]},
        "conversation": {"type": ["object", "null"]},
        "message": {"type": "string"},
    },
}
