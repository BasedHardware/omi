"""Shared canonical creation boundary for external conversation ingestion.

Used by Developer API (``/v1/dev/user/conversations``) and the hosted MCP
``create_conversation`` tool so validation, historical timestamp preservation,
deterministic ``external_id`` idempotency, tombstone suppression, and canonical
``process_conversation`` execution share a single path.
"""

from __future__ import annotations

import logging
import math
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, Iterable, Mapping, Optional, Tuple

from database import conversation_tombstones
import database.conversations as conversations_db
import database.folders as folders_db
from models.conversation import (
    Conversation as OmiConversation,
    CreateConversation,
    ExternalIntegrationCreateConversation,
)
from models.conversation_enums import (
    ConversationSource,
    ConversationStatus,
    ExternalIntegrationConversationSource,
)
from models.geolocation import Geolocation, GeolocationInput, validated_geolocation_or_none
from utils.conversations import demand_processing as demand_processing_module
from utils.conversations import process_conversation as process_conversation_module
from utils.conversations.location import resolve_geolocation
from utils.conversations.processing_trigger import ProcessingTrigger
from utils.conversations.transcript_hash import stored_transcript_segment

logger = logging.getLogger(__name__)

MAX_EXTERNAL_TEXT_CHARS = 100_000
MAX_EXTERNAL_SEGMENTS = 500
MAX_SEGMENT_OFFSET_SECONDS = 7 * 24 * 3600
MAX_EXTERNAL_ID_CHARS = 200
MAX_SOURCE_SPEC_CHARS = 120
DEFAULT_TEXT_DURATION_SECONDS = 300
ALLOWED_MCP_SEGMENT_SOURCES = (ConversationSource.external_integration,)
_ALLOWED_SEGMENT_SOURCE_VALUES = frozenset(s.value for s in ALLOWED_MCP_SEGMENT_SOURCES)

_MCP_EXTERNAL_CONVERSATION_NAMESPACE = uuid.uuid5(uuid.NAMESPACE_URL, "https://api.omi.me/mcp/conversations/external")


class ExternalConversationValidationError(ValueError):
    """Raised when caller-supplied external conversation input fails validation."""


def deterministic_external_conversation_id(uid: str, external_id: str) -> str:
    """Derive a stable UUID5 document ID scoped by ``(uid, external_id)``."""
    return str(uuid.uuid5(_MCP_EXTERNAL_CONVERSATION_NAMESPACE, f"{uid}\0{external_id}"))


def parse_utc_datetime(value: Any, *, field_name: str) -> Optional[datetime]:
    """Parse an optional datetime or ISO-8601 string into timezone-aware UTC."""
    if value is None:
        return None
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, str):
        raw = value.strip()
        if not raw:
            return None
        normalized = raw[:-1] + "+00:00" if raw.endswith(("Z", "z")) else raw
        try:
            dt = datetime.fromisoformat(normalized)
        except ValueError as exc:
            raise ExternalConversationValidationError(f"Invalid {field_name}: expected ISO 8601 datetime") from exc
    else:
        raise ExternalConversationValidationError(f"Invalid {field_name}: expected ISO 8601 datetime string")
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _coerce_geolocation(
    geolocation: Any,
    *,
    resolve_geolocation_fn: Callable[[Optional[Geolocation]], Optional[Geolocation]] = resolve_geolocation,
) -> Optional[Geolocation]:
    if geolocation is None:
        return None
    if isinstance(geolocation, Geolocation):
        raw = geolocation
    elif isinstance(geolocation, GeolocationInput):
        raw = validated_geolocation_or_none(geolocation)
    elif isinstance(geolocation, Mapping):
        try:
            geo_input = GeolocationInput.model_validate(dict(geolocation))
        except Exception as exc:
            raise ExternalConversationValidationError(f"Invalid geolocation: {exc}") from exc
        raw = validated_geolocation_or_none(geo_input)
    else:
        raise ExternalConversationValidationError("geolocation must be an object")
    return resolve_geolocation_fn(raw)


def _normalize_external_id(external_id: Any) -> Optional[str]:
    if external_id is None:
        return None
    if not isinstance(external_id, str):
        raise ExternalConversationValidationError("external_id must be a string")
    cleaned = external_id.strip()
    if not cleaned:
        raise ExternalConversationValidationError("external_id cannot be empty")
    if len(cleaned) > MAX_EXTERNAL_ID_CHARS:
        raise ExternalConversationValidationError(f"external_id cannot exceed {MAX_EXTERNAL_ID_CHARS} characters")
    return cleaned


def _normalize_language(language: Any) -> str:
    if language is None:
        return "en"
    if not isinstance(language, str):
        raise ExternalConversationValidationError("language must be a string")
    cleaned = language.strip()
    return cleaned or "en"


def validate_and_build_text_conversation(
    *,
    text: Any,
    text_source: Any = ExternalIntegrationConversationSource.other,
    text_source_spec: Any = None,
    started_at: Any = None,
    finished_at: Any = None,
    language: Any = "en",
    geolocation: Any = None,
    external_id: Any = None,
    enforce_spec_limit: bool = True,
    normalize_spec_and_language: bool = True,
    resolve_geolocation_fn: Callable[[Optional[Geolocation]], Optional[Geolocation]] = resolve_geolocation,
) -> Tuple[ExternalIntegrationCreateConversation, str]:
    """Validate text-conversation inputs and build ``ExternalIntegrationCreateConversation``."""
    if not isinstance(text, str) or not text.strip():
        raise ExternalConversationValidationError("text cannot be empty")
    if len(text) > MAX_EXTERNAL_TEXT_CHARS:
        raise ExternalConversationValidationError(f"text cannot exceed {MAX_EXTERNAL_TEXT_CHARS:,} characters")

    try:
        raw_text_source = ExternalIntegrationConversationSource.other if text_source is None else text_source
        parsed_text_source = (
            raw_text_source
            if isinstance(raw_text_source, ExternalIntegrationConversationSource)
            else ExternalIntegrationConversationSource(raw_text_source)
        )
    except ValueError as exc:
        allowed = ", ".join(s.value for s in ExternalIntegrationConversationSource)
        raise ExternalConversationValidationError(f"Invalid text_source: expected one of {allowed}") from exc

    spec_value: Optional[str] = None
    if text_source_spec is not None:
        if not isinstance(text_source_spec, str):
            raise ExternalConversationValidationError("text_source_spec must be a string")
        if normalize_spec_and_language:
            spec_trimmed = text_source_spec.strip()
            if enforce_spec_limit and len(spec_trimmed) > MAX_SOURCE_SPEC_CHARS:
                raise ExternalConversationValidationError(
                    f"text_source_spec cannot exceed {MAX_SOURCE_SPEC_CHARS} characters"
                )
            spec_value = spec_trimmed or None
        else:
            if enforce_spec_limit and len(text_source_spec) > MAX_SOURCE_SPEC_CHARS:
                raise ExternalConversationValidationError(
                    f"text_source_spec cannot exceed {MAX_SOURCE_SPEC_CHARS} characters"
                )
            spec_value = text_source_spec

    parsed_start = parse_utc_datetime(started_at, field_name="started_at")
    parsed_finish = parse_utc_datetime(finished_at, field_name="finished_at")
    effective_start = parsed_start if parsed_start is not None else datetime.now(timezone.utc)
    effective_finish = (
        parsed_finish
        if parsed_finish is not None
        else effective_start + timedelta(seconds=DEFAULT_TEXT_DURATION_SECONDS)
    )
    if effective_finish < effective_start:
        raise ExternalConversationValidationError("finished_at must be after started_at")

    if normalize_spec_and_language:
        language_code = _normalize_language(language)
    else:
        if language is not None and not isinstance(language, str):
            raise ExternalConversationValidationError("language must be a string")
        language_code = language or "en"
    resolved_geo = _coerce_geolocation(geolocation, resolve_geolocation_fn=resolve_geolocation_fn)
    cleaned_ext_id = _normalize_external_id(external_id)

    create_obj = ExternalIntegrationCreateConversation(
        text=text.strip(),
        text_source=parsed_text_source,
        text_source_spec=spec_value,
        started_at=effective_start,
        finished_at=effective_finish,
        language=language_code,
        geolocation=resolved_geo,
        source=ConversationSource.external_integration,
        app_id=None,
    )
    if cleaned_ext_id is not None and spec_value is None:
        create_obj.text_source_spec = "mcp_import"
    return create_obj, language_code


def validate_and_build_segment_conversation(
    uid: str,
    *,
    transcript_segments: Any,
    started_at: Any = None,
    finished_at: Any = None,
    language: Any = "en",
    source: Any = ConversationSource.external_integration,
    folder_id: Any = None,
    geolocation: Any = None,
    external_id: Any = None,
    text_source_spec: Any = None,
    resolve_geolocation_fn: Callable[[Optional[Geolocation]], Optional[Geolocation]] = resolve_geolocation,
) -> Tuple[CreateConversation, str]:
    """Validate structured transcript segments and build ``CreateConversation``."""
    if not isinstance(transcript_segments, Iterable) or isinstance(transcript_segments, (str, bytes, Mapping)):
        raise ExternalConversationValidationError("transcript_segments must be a non-empty array")
    raw_segments = list(transcript_segments)
    if not raw_segments:
        raise ExternalConversationValidationError("transcript_segments cannot be empty")
    if len(raw_segments) > MAX_EXTERNAL_SEGMENTS:
        raise ExternalConversationValidationError(f"Maximum {MAX_EXTERNAL_SEGMENTS} transcript segments allowed")

    stored_segments = []
    max_end = 0.0
    total_chars = 0
    for idx, seg in enumerate(raw_segments):
        if isinstance(seg, Mapping):
            seg_text = seg.get("text")
            start_val = seg.get("start")
            end_val = seg.get("end")
            speaker = seg.get("speaker")
            speaker_id = seg.get("speaker_id")
            is_user = seg.get("is_user", False)
            person_id = seg.get("person_id")
        else:
            seg_text = getattr(seg, "text", None)
            start_val = getattr(seg, "start", None)
            end_val = getattr(seg, "end", None)
            speaker = getattr(seg, "speaker", None)
            speaker_id = getattr(seg, "speaker_id", None)
            is_user = getattr(seg, "is_user", False)
            person_id = getattr(seg, "person_id", None)

        if not isinstance(seg_text, str) or not seg_text.strip():
            raise ExternalConversationValidationError(f"Segment {idx}: text cannot be empty")
        total_chars += len(seg_text)
        if total_chars > MAX_EXTERNAL_TEXT_CHARS:
            raise ExternalConversationValidationError(
                f"Total transcript_segments text cannot exceed {MAX_EXTERNAL_TEXT_CHARS:,} characters"
            )
        if (
            isinstance(start_val, bool)
            or not isinstance(start_val, (int, float))
            or not math.isfinite(float(start_val))
        ):
            raise ExternalConversationValidationError(f"Segment {idx}: start must be a finite number")
        if isinstance(end_val, bool) or not isinstance(end_val, (int, float)) or not math.isfinite(float(end_val)):
            raise ExternalConversationValidationError(f"Segment {idx}: end must be a finite number")

        start_f = float(start_val)
        end_f = float(end_val)
        if start_f < 0:
            raise ExternalConversationValidationError(f"Segment {idx}: start time cannot be negative")
        if end_f <= start_f:
            raise ExternalConversationValidationError(f"Segment {idx}: end time must be after start time")
        if start_f > MAX_SEGMENT_OFFSET_SECONDS or end_f > MAX_SEGMENT_OFFSET_SECONDS:
            raise ExternalConversationValidationError(
                f"Segment {idx}: start/end must be relative offset seconds (<= {MAX_SEGMENT_OFFSET_SECONDS})"
            )
        if not isinstance(is_user, bool):
            raise ExternalConversationValidationError(f"Segment {idx}: is_user must be a boolean")
        if speaker is not None and not isinstance(speaker, str):
            raise ExternalConversationValidationError(f"Segment {idx}: speaker must be a string")
        if speaker_id is not None and (isinstance(speaker_id, bool) or not isinstance(speaker_id, int)):
            raise ExternalConversationValidationError(f"Segment {idx}: speaker_id must be an integer")
        if speaker_id is not None and speaker_id < 0:
            raise ExternalConversationValidationError(f"Segment {idx}: speaker_id must be non-negative")
        if person_id is not None and not isinstance(person_id, str):
            raise ExternalConversationValidationError(f"Segment {idx}: person_id must be a string")

        default_speaker = ("SPEAKER_" + str(speaker_id).zfill(2)) if speaker_id is not None else "SPEAKER_00"
        stored = stored_transcript_segment(
            {
                "text": seg_text,
                "speaker": speaker if speaker is not None else default_speaker,
                "speaker_id": speaker_id,
                "is_user": is_user,
                "person_id": person_id,
                "start": start_f,
                "end": end_f,
            }
        )
        if stored is None:
            raise ExternalConversationValidationError(f"Segment {idx}: text cannot be empty")
        stored_segments.append(stored)
        max_end = max(max_end, end_f)

    parsed_start = parse_utc_datetime(started_at, field_name="started_at")
    parsed_finish = parse_utc_datetime(finished_at, field_name="finished_at")
    effective_start = parsed_start if parsed_start is not None else datetime.now(timezone.utc)
    if parsed_finish is not None:
        effective_finish = parsed_finish
    else:
        try:
            effective_finish = effective_start + timedelta(seconds=max_end)
        except OverflowError as exc:
            raise ExternalConversationValidationError("finished_at overflow: segment offsets out of range") from exc
    if effective_finish <= effective_start:
        raise ExternalConversationValidationError("finished_at must be after started_at")

    raw_source = ConversationSource.external_integration if source is None else source
    if isinstance(raw_source, ConversationSource):
        source_val = raw_source.value
    elif isinstance(raw_source, str):
        source_val = raw_source
    else:
        raise ExternalConversationValidationError(f"Invalid source: {source}")
    if source_val not in _ALLOWED_SEGMENT_SOURCE_VALUES:
        allowed = ", ".join(sorted(_ALLOWED_SEGMENT_SOURCE_VALUES))
        raise ExternalConversationValidationError(f"Invalid source: expected one of {allowed}")
    parsed_source = ConversationSource(source_val)

    cleaned_folder_id: Optional[str] = None
    if folder_id is not None:
        if not isinstance(folder_id, str) or not folder_id.strip():
            raise ExternalConversationValidationError("folder_id must be a non-empty string")
        cleaned_folder_id = folder_id.strip()
        if len(cleaned_folder_id) > MAX_EXTERNAL_ID_CHARS:
            raise ExternalConversationValidationError(f"folder_id cannot exceed {MAX_EXTERNAL_ID_CHARS} characters")
        if not folders_db.get_folder(uid, cleaned_folder_id):
            raise ExternalConversationValidationError("folder_id does not match any of your folders")

    language_code = _normalize_language(language)
    resolved_geo = _coerce_geolocation(geolocation, resolve_geolocation_fn=resolve_geolocation_fn)
    cleaned_ext_id = _normalize_external_id(external_id)

    external_data: Dict[str, Any] = {"import_origin": "mcp_create_conversation"}
    if cleaned_ext_id is not None:
        external_data["external_import_id"] = cleaned_ext_id
    if text_source_spec is not None:
        if not isinstance(text_source_spec, str):
            raise ExternalConversationValidationError("text_source_spec must be a string")
        trimmed_spec = text_source_spec.strip()
        if len(trimmed_spec) > MAX_SOURCE_SPEC_CHARS:
            raise ExternalConversationValidationError(
                f"text_source_spec cannot exceed {MAX_SOURCE_SPEC_CHARS} characters"
            )
        if trimmed_spec:
            external_data["external_source_spec"] = trimmed_spec

    create_obj = CreateConversation(
        started_at=effective_start,
        finished_at=effective_finish,
        transcript_segments=stored_segments,
        geolocation=resolved_geo,
        source=parsed_source,
        language=language_code,
        folder_id=cleaned_folder_id,
        external_data=external_data,
    )
    return create_obj, language_code


def _status_str(raw_status: Any) -> str:
    if hasattr(raw_status, "value"):
        return str(raw_status.value)
    return str(raw_status or ConversationStatus.completed.value)


def _lazy_enrichment_active(uid: str) -> bool:
    lazy_fn = getattr(demand_processing_module, "lazy_enrichment_enabled", None)
    return bool(callable(lazy_fn) and lazy_fn(uid) is True)


def _derive_visibility_and_memory_state(
    uid: str,
    *,
    status: str,
    discarded: bool,
    processing_deferred: bool,
    extract_memories: bool,
    derived_effects_pending: bool = False,
    lazy_pending: Optional[bool] = None,
) -> Tuple[str, str]:
    if discarded:
        return "discarded", "skipped"
    if not extract_memories:
        if processing_deferred:
            return "deferred", "skipped"
        if status in {ConversationStatus.processing.value, ConversationStatus.in_progress.value}:
            return "processing", "skipped"
        return "visible", "skipped"
    if processing_deferred:
        return "deferred", "pending"
    if status in {ConversationStatus.processing.value, ConversationStatus.in_progress.value}:
        return "processing", "pending"
    is_lazy_pending = _lazy_enrichment_active(uid) if lazy_pending is None else lazy_pending
    if derived_effects_pending or is_lazy_pending:
        return "visible", "pending"
    return "visible", "completed"


def _outcome_message(outcome: str, visibility: str, memory_extraction: str) -> str:
    if outcome == "tombstoned":
        return "A conversation with this external_id was previously deleted and was not recreated."
    if outcome == "duplicate":
        return f"Existing conversation returned for external_id (visibility={visibility}, memory_extraction={memory_extraction})."
    if visibility == "discarded":
        return "Conversation created and marked discarded; no memories or action items were extracted."
    if memory_extraction == "pending":
        return "Conversation created; memory extraction is pending asynchronous processing and is not yet searchable."
    if memory_extraction == "skipped":
        return "Conversation created without memory extraction (extract_memories=false)."
    return "Conversation created and processed."


def create_external_conversation(
    uid: str,
    *,
    text: Any = None,
    transcript_segments: Any = None,
    text_source: Any = ExternalIntegrationConversationSource.other,
    text_source_spec: Any = None,
    started_at: Any = None,
    finished_at: Any = None,
    language: Any = "en",
    source: Any = ConversationSource.external_integration,
    folder_id: Any = None,
    geolocation: Any = None,
    external_id: Any = None,
    extract_memories: Any = True,
) -> Dict[str, Any]:
    """Create a conversation from text or structured segments via ``process_conversation``.

    When ``external_id`` is provided, checks tombstones and existing records by
    deterministic UUID5 before running LLM processing so retries never create
    duplicates or resurrect user-deleted conversations.
    """
    has_text = text is not None
    has_segments = transcript_segments is not None
    if has_text and has_segments:
        raise ExternalConversationValidationError("Provide either text or transcript_segments, not both")
    if not has_text and not has_segments:
        raise ExternalConversationValidationError("Either text or transcript_segments is required")
    if not isinstance(extract_memories, bool):
        raise ExternalConversationValidationError("extract_memories must be a boolean")

    cleaned_ext_id = _normalize_external_id(external_id)
    det_id = deterministic_external_conversation_id(uid, cleaned_ext_id) if cleaned_ext_id is not None else None

    if has_text:
        if folder_id is not None:
            raise ExternalConversationValidationError("folder_id is only supported with transcript_segments")
        create_obj, language_code = validate_and_build_text_conversation(
            text=text,
            text_source=text_source,
            text_source_spec=text_source_spec,
            started_at=started_at,
            finished_at=finished_at,
            language=language,
            geolocation=geolocation,
            external_id=cleaned_ext_id,
            resolve_geolocation_fn=lambda g: g,
        )
        trigger = ProcessingTrigger.CAPTURE_END
    else:
        create_obj, language_code = validate_and_build_segment_conversation(
            uid,
            transcript_segments=transcript_segments,
            started_at=started_at,
            finished_at=finished_at,
            language=language,
            source=source,
            folder_id=folder_id,
            geolocation=geolocation,
            external_id=cleaned_ext_id,
            text_source_spec=text_source_spec,
            resolve_geolocation_fn=lambda g: g,
        )
        trigger = ProcessingTrigger.CLIENT_FINALIZE

    def _tombstoned_response() -> Dict[str, Any]:
        return {
            "success": False,
            "outcome": "tombstoned",
            "conversation_id": det_id,
            "external_id": cleaned_ext_id,
            "status": "deleted",
            "discarded": True,
            "deleted": True,
            "processing_deferred": False,
            "visibility": "deleted",
            "memory_extraction": "skipped",
            "conversation": None,
            "message": _outcome_message("tombstoned", "deleted", "skipped"),
        }

    def _duplicate_response(existing_doc: Mapping[str, Any]) -> Dict[str, Any]:
        status = _status_str(existing_doc.get("status"))
        discarded = bool(existing_doc.get("discarded", False))
        processing_deferred = bool(existing_doc.get("processing_deferred", False))
        raw_ext_data = existing_doc.get("external_data")
        ext_data: Mapping[str, Any] = raw_ext_data if isinstance(raw_ext_data, Mapping) else {}
        stored_extract = not bool(ext_data.get("skip_memory_extraction", False))
        derived_effects_pending = ext_data.get("mcp_derived_effects_state") == "pending"
        lazy_settled = bool(existing_doc.get("demand_enrichment_applied_hash"))
        lazy_pending = False if lazy_settled else None
        visibility, mem_state = _derive_visibility_and_memory_state(
            uid,
            status=status,
            discarded=discarded,
            processing_deferred=processing_deferred,
            extract_memories=stored_extract,
            derived_effects_pending=derived_effects_pending,
            lazy_pending=lazy_pending,
        )
        return {
            "success": True,
            "outcome": "duplicate",
            "conversation_id": str(existing_doc.get("id") or det_id),
            "external_id": cleaned_ext_id,
            "status": status,
            "discarded": discarded,
            "deleted": False,
            "processing_deferred": processing_deferred,
            "visibility": visibility,
            "memory_extraction": mem_state,
            "conversation_dict": dict(existing_doc),
            "message": _outcome_message("duplicate", visibility, mem_state),
        }

    if det_id is not None and cleaned_ext_id is not None:
        if conversation_tombstones.is_deleted(uid, det_id):
            return _tombstoned_response()
        existing = conversations_db.get_conversation(uid, det_id)
        if isinstance(existing, dict) and existing:
            return _duplicate_response(existing)

    # Resolve reverse geocode only when actually creating a new conversation so
    # tombstoned or duplicate retries never trigger third-party geocode calls.
    if create_obj.geolocation is not None:
        create_obj.geolocation = resolve_geolocation(create_obj.geolocation)

    persisted_flag = True

    def _observe_persistence(persisted: bool) -> None:
        nonlocal persisted_flag
        persisted_flag = persisted

    import_metadata: Dict[str, Any] = {"import_origin": "mcp_create_conversation"}
    if cleaned_ext_id is not None:
        import_metadata["external_import_id"] = cleaned_ext_id
    if extract_memories:
        # Written atomically with the conversation document; cleared to "completed"
        # only after inline derived effects finish so a post-persist timeout or
        # crash never misreports "completed" on duplicate retry.
        import_metadata["mcp_derived_effects_state"] = "pending"

    conversation: OmiConversation = process_conversation_module.process_conversation(
        uid,
        language_code,
        create_obj,
        conversation_id=det_id,
        skip_memory_extraction=not extract_memories,
        external_data=import_metadata,
        persistence_observer=_observe_persistence,
        trigger=trigger,
    )

    if det_id is not None and not persisted_flag:
        if conversation_tombstones.is_deleted(uid, det_id):
            return _tombstoned_response()
        raced = conversations_db.get_conversation(uid, det_id)
        if isinstance(raced, dict) and raced:
            return _duplicate_response(raced)

    derived_effects_pending = False
    if extract_memories and persisted_flag and not conversation.discarded and not conversation.processing_deferred:
        if _lazy_enrichment_active(uid):
            derived_effects_pending = True
        else:
            try:
                conversations_db.update_conversation(
                    uid,
                    conversation.id,
                    {"external_data.mcp_derived_effects_state": "completed"},
                )
                conversation.external_data = {
                    **(conversation.external_data or {}),
                    "mcp_derived_effects_state": "completed",
                }
            except Exception:
                logger.warning("external_create derived_effects completion marker failed uid=%s", uid)
                derived_effects_pending = True

    if folder_id is not None and not conversation.discarded:
        try:
            folders_db.update_folder_conversation_count(uid, folder_id.strip())
        except Exception:
            logger.warning("external_create folder count refresh failed uid=%s", uid)

    status = _status_str(conversation.status)
    discarded = bool(conversation.discarded)
    processing_deferred = bool(conversation.processing_deferred)
    visibility, mem_state = _derive_visibility_and_memory_state(
        uid,
        status=status,
        discarded=discarded,
        processing_deferred=processing_deferred,
        extract_memories=extract_memories,
        derived_effects_pending=derived_effects_pending,
    )
    conv_dict = conversation.model_dump() if hasattr(conversation, "model_dump") else conversation.dict()
    return {
        "success": True,
        "outcome": "created",
        "conversation_id": conversation.id,
        "external_id": cleaned_ext_id,
        "status": status,
        "discarded": discarded,
        "deleted": False,
        "processing_deferred": processing_deferred,
        "visibility": visibility,
        "memory_extraction": mem_state,
        "conversation_dict": conv_dict,
        "message": _outcome_message("created", visibility, mem_state),
    }
