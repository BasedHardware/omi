from __future__ import annotations

import json
import base64
import tempfile
from datetime import datetime
from itertools import chain, islice
from typing import IO, Any, Generator, Iterable, Iterator, Mapping, Optional, Sequence, cast

from database import chat as chat_db
from database.conversation_sources import visible_records
from database.conversation_disclosure import Disclosure, disclose
from utils.conversations.media_disclosure import project_card
from database import conversations as conversations_db
from database.action_items import iter_all_action_items
from database.plugin_user_state import export_plugin_user_state
from utils.retrieval.frame_request_storage import download_frame_request_pixels
from database.users import get_people, get_user_profile
from services.users.export_audio import ExportAudio
from services.users import data_export_iterators as _export_iterators
from services.users.data_export_iterators import (
    PortabilityScopedIterator,
    SpooledExportIterator,
)
from utils.conversations.pre_pairing_quarantine import (
    QUARANTINE_REASON,
    is_pre_pairing_quarantined,
    resolve_pairing_anchor,
    should_quarantine_derived,
    should_quarantine_untrusted_conversation,
)
from utils.memory.memory_service import MemoryService
from utils.other.portability_read import (
    PortabilityReadContext,
    check_portability_read,
    iter_portability_guarded,
    portability_read_scope,
)

JsonRecord = dict[str, Any]

_iter_user_subcollection = _export_iterators.iter_user_subcollection
_iter_user_nested_subcollection = _export_iterators.iter_user_nested_subcollection
database_client = _export_iterators.database_client


class PortabilityExportIncomplete(RuntimeError):
    """A retained user-data object could not be included in the export."""


# Primary/user-visible task intelligence records. Derived projections, leases,
# idempotency receipts, and outboxes are intentionally excluded: they are
# implementation state, not additional user-authored product data.
TASK_EXPORT_COLLECTIONS = (
    'candidates',
    'goals',
    'workstreams',
    'staged_tasks',
    'task_recurrence_inbox',
    'task_feedback',
    'task_outcomes',
    'task_interventions',
    'task_attention_overrides',
    'task_context_snapshots',
    'task_open_loop_snapshots',
    'chat_first_proactive_intents',
    'chat_first_dead_letters',
    'chat_first_deferrals',
)

# User-visible history/evidence nested beneath its owning Goal or Workstream.
# Projection heads, mutation receipts, leases, and outboxes stay excluded as
# rebuildable implementation state.
TASK_NESTED_EXPORT_COLLECTIONS = (
    ('goal_events', 'goals', 'events'),
    ('goal_history', 'goals', 'goal_history'),
    ('workstream_events', 'workstreams', 'events'),
    ('workstream_artifact_refs', 'workstreams', 'artifact_refs'),
    ('workstream_continuation_checkpoints', 'workstreams', 'continuation_checkpoints'),
)

# The daily memory sweep persists bounded model output in user-owned
# subcollections. These rows contain transcript-derived candidates and must
# be included in export even though they are not product-facing collections.
MEMORY_SWEEP_EXPORT_COLLECTIONS = (
    'daily_memory_sweep_sources',
    'daily_memory_sweep_daily_summary_staged',
    'daily_memory_sweep_onboarding_staged',
    'daily_memory_sweep_model_invocations',
)

# JIT is user-visible product history, not disposable implementation state.
# Export the content-free feedback and proactivity ledgers so a portability
# export can reconstruct what was shown, reserved, and explicitly corrected.
JIT_EXPORT_COLLECTIONS = (
    'jit_trigger_feedback',
    'jit_proactivity_events',
    'jit_proactivity_daily_budgets',
    'jit_proactivity_candidate_turns',
)

# Review decisions and corrections are retained user-owned memory history.
# Pending/accepted rows can contain candidate text, evidence, corrections, and
# explicit user reasons, so they belong in portability export rather than being
# treated as rebuildable projections. Privacy-scrubbed rows remain portable as
# content-free audit history.
MEMORY_REVIEW_EXPORT_COLLECTIONS = (
    'memory_review_queue',
    'memory_corrections',
)

# Account-lifetime canonical ledger history and lineage authority. These rows
# are retained independently of the user-facing MemoryDB projection and must
# remain portable, including content-free tombstones and receipts.
MEMORY_LEDGER_EXPORT_COLLECTIONS = (
    'memory_items',
    'memory_operations',
    'memory_commits',
    'memory_deletion_receipts',
    'memory_source_replacements',
    'memory_ledger_reopens',
    'memory_lineage',
    'memory_historical_overrides',
    'memory_evidence',
)


# Lossless, explicitly-marked marker for a value JSON cannot represent natively.
# Firestore stores ``bytes`` (``bytesValue``) in a handful of legacy fields --
# notably a conversation whose ``transcript_segments`` blob predates the
# compressed/pointer encodings. Base64 keeps the payload byte-for-byte
# recoverable while making the encoding unambiguous to a reader of the export.
_BYTES_BASE64_KEY = "$bytes_base64"

# Fallback marker for a value the export cannot encode even recursively. It keeps
# the record's position in the archive and names what was dropped instead of
# aborting every remaining record.
_UNSERIALIZABLE_TYPE_KEY = "$unserializable_type"


def _json_default(obj: object) -> Any:
    if isinstance(obj, datetime):
        return obj.isoformat()
    if isinstance(obj, (bytes, bytearray, memoryview)):
        return {_BYTES_BASE64_KEY: base64.b64encode(bytes(obj)).decode("ascii")}
    raise TypeError(f"Type {type(obj)} not serializable")


def _mark_unserializable(value: Any) -> Any:
    """Return a JSON-safe copy of ``value``, explicitly marking what cannot be encoded.

    JSON-safe leaves are returned untouched, so a record only reaches this path
    after ``json.dumps`` rejected it and its representable fields keep their
    original shape. Non-finite floats are deliberately preserved so the caller
    still fails closed on them; only structurally unencodable values are marked.
    """
    if value is None or isinstance(value, (str, bool, int, float)):
        return value
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, (bytes, bytearray, memoryview)):
        return {_BYTES_BASE64_KEY: base64.b64encode(bytes(value)).decode("ascii")}
    if isinstance(value, Mapping):
        return {str(key): _mark_unserializable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_mark_unserializable(item) for item in value]
    return {_UNSERIALIZABLE_TYPE_KEY: type(value).__name__}


def _dumps(obj: object, **kwargs: Any) -> str:
    """json.dumps that fails closed on NaN/Infinity instead of writing an invalid JSON token.

    Firestore permits these non-finite float values, but the default json encoder
    (allow_nan=True) writes them as bare NaN/Infinity/-Infinity tokens, which strict
    JSON parsers reject -- silently corrupting the completed export.
    """
    try:
        return json.dumps(obj, default=_json_default, allow_nan=False, **kwargs)
    except ValueError as exc:
        raise PortabilityExportIncomplete(
            "retained record contains a non-finite numeric value (NaN/Infinity) that cannot be exported as JSON"
        ) from exc


def _dump(obj: object, fp: IO[str], **kwargs: Any) -> None:
    """json.dump counterpart of `_dumps` for direct-to-spool writes."""
    try:
        json.dump(obj, fp, default=_json_default, allow_nan=False, **kwargs)
    except ValueError as exc:
        raise PortabilityExportIncomplete(
            "retained record contains a non-finite numeric value (NaN/Infinity) that cannot be exported as JSON"
        ) from exc


def _dumps_record(obj: object, **kwargs: Any) -> str:
    """Serialize one exported record without letting it abort every later record.

    A record can carry a value JSON structurally cannot encode (a legacy Firestore
    ``bytes`` blob, or another opaque value). ``_json_default`` already renders
    ``bytes`` losslessly, so this fallback only runs for records that still fail;
    it marks the offending leaves in place instead of dropping the record or
    failing the whole export. Non-finite numbers keep aborting the export through
    ``_dumps`` because a silently truncated numeric value is not a portable record.
    """
    try:
        return _dumps(obj, **kwargs)
    except TypeError:
        return _dumps(_mark_unserializable(obj), **kwargs)


def _yield_json_array(items: Iterable[Mapping[str, Any]]) -> Iterator[str]:
    iterator = iter(items)
    try:
        yield '[\n'
        first = True
        for item in iterator:
            if not first:
                yield ',\n'
            first = False
            yield '    ' + _dumps_record(item, indent=4)
        yield '\n  ]'
    finally:
        close = getattr(iterator, 'close', None)
        if callable(close):
            close()


def _checked_sources(uid: str, rows: Iterable[Mapping[str, Any]]) -> Generator[Mapping[str, Any], None, None]:
    """Explicit links can outlive their parent. Bound both the buffer and marker reads."""
    iterator = iter_portability_guarded(rows)
    try:
        while page := list(islice(iterator, 50)):
            check_portability_read()
            yield from visible_records(uid, page, client=conversations_db.db)
    finally:
        iterator.close()


def _export_memories(uid: str) -> Iterator[Mapping[str, Any]]:
    items = iter_portability_guarded(MemoryService().iter_portability_export_memories(uid, include_archive=True))
    try:
        yield from _checked_sources(uid, (memory.model_dump(mode="python") for memory in items))
    finally:
        items.close()


def _spool_export_memories_json(uid: str) -> IO[str]:
    """Materialize the memories JSON array before any bytes reach the client.

    Spools to a bounded in-memory buffer with automatic disk spillover so large
    exports stay scalable without emitting partial JSON when iteration fails.
    """
    # 8 MiB before spilling to disk keeps typical exports in memory while
    # bounding resident size for very large accounts.
    spool = tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024, mode="w+", encoding="utf-8")
    try:
        spool.write("[\n")
        first = True
        for memory in _export_memories(uid):
            if not first:
                spool.write(",\n")
            first = False
            spool.write("    " + _dumps_record(memory, indent=4))
        spool.write("\n  ]")
        spool.seek(0)
        return spool
    except BaseException:
        spool.close()
        raise


def _export_photo_manifest(
    uid: str, conversation_id: str, photo: Mapping[str, Any], *, require_bytes: bool = True
) -> JsonRecord:
    """Return a portable photo manifest, including durable bytes when present.

    ``require_bytes`` controls the no-reference case: frame requests in a
    retained state must abort (their bytes are known to exist, so omitting
    them would silently drop durable data), while legacy conversation photo
    rows can legitimately hold no bytes anywhere and must not permanently
    deny the user their export.
    """

    result: JsonRecord = {
        "conversation_id": conversation_id,
        "photo_id": photo.get("id"),
        "content_type": photo.get("content_type"),
        "created_at": photo.get("created_at"),
        "storage_id": photo.get("storage_id"),
        "bytes_available": False,
    }
    inline = photo.get("base64")
    # Some retained records have been migrated to durable storage while still
    # carrying the legacy empty inline marker. An empty marker is therefore
    # equivalent to an absent one, but a non-empty malformed inline payload is
    # authoritative and must fail closed rather than falling back to another
    # representation.
    if inline not in (None, ""):
        if not isinstance(inline, str):
            raise PortabilityExportIncomplete("retained inline image bytes are malformed")
        try:
            decoded = base64.b64decode(inline, validate=True)
        except Exception as exc:
            raise PortabilityExportIncomplete("retained inline image bytes are malformed") from exc
        if not decoded:
            raise PortabilityExportIncomplete("retained inline image bytes are empty")
        result["bytes_base64"] = inline
        result["bytes_available"] = True
        return result
    storage_id = photo.get("storage_id")
    if isinstance(storage_id, str) and storage_id:
        # A retained image is part of the portability boundary.  If its bytes
        # cannot be read, abort the export so the job can retry; returning a
        # nominally successful archive with ``bytes_available: false`` would
        # silently omit durable user data.
        check_portability_read()
        payload = download_frame_request_pixels(uid, storage_id)
        if not payload:
            raise PortabilityExportIncomplete("retained image object is empty")
        result["bytes_base64"] = base64.b64encode(payload).decode("ascii")
        result["bytes_available"] = True
        return result
    if require_bytes:
        raise PortabilityExportIncomplete("retained image bytes reference is missing or malformed")
    # A conversation photo row with neither inline bytes nor a storage
    # reference holds no durable image anywhere — there is nothing to omit.
    result["bytes_unavailable_reason"] = "no_retained_bytes_reference"
    return result


def _is_hidden_export_record(row: Mapping[str, Any] | None) -> bool:
    if not isinstance(row, Mapping):
        return False
    if is_pre_pairing_quarantined(row) or row.get("hidden") is True or row.get("suppressed") is True:
        return True
    promotion = row.get("promotion")
    if isinstance(promotion, Mapping) and (
        is_pre_pairing_quarantined(promotion)
        or promotion.get("home_hidden_reason") == QUARANTINE_REASON
        or promotion.get("hidden") is True
        or promotion.get("suppressed") is True
    ):
        return True
    return False


def _filter_export_records(uid: str, rows: Iterable[Mapping[str, Any]]) -> Generator[Mapping[str, Any], None, None]:
    for row in _checked_sources(uid, rows):
        if not _is_hidden_export_record(row):
            yield row


def _iter_user_data_export_from_spool(
    uid: str, memories_spool: IO[str] | None, audio: ExportAudio | None = None, *, recheck: bool = False
) -> Iterator[str]:
    yield "{\n"

    profile = cast(JsonRecord | None, get_user_profile(uid))
    if audio is not None:
        audio.account(profile or {})
    yield ('  "profile": ' + _dumps_record(profile if profile else {}, indent=2) + ",\n")

    yield '  "conversations": [\n'
    first = True
    incomplete = False
    restricted = False
    quarantined_conv_ids: set[str] = set()

    def observe_export(row: Mapping[str, Any]) -> None:
        cid = row.get('id')
        if isinstance(cid, str) and (row.get('deleted') or row.get('v3_audio_erased') or _is_hidden_export_record(row)):
            quarantined_conv_ids.add(cid)
        if audio is not None:
            audio.links(row)

    raw_conversations = iter_portability_guarded(
        conversations_db.iter_all_conversations(
            uid,
            include_discarded=True,
            include_recordings=True,
            on_read=observe_export,
        )
    )
    claim_status_cache: dict[str, str] = {}
    anchor_by_device: dict[str, datetime | None] = {}

    def _anchor_for_row(row: Mapping[str, Any]) -> datetime | None:
        raw_device = row.get("client_device_id") or row.get("device_key")
        device_key = raw_device.strip() if isinstance(raw_device, str) and raw_device.strip() else ""
        if device_key not in anchor_by_device:
            anchor_by_device[device_key] = resolve_pairing_anchor(uid, recordings=[row], device_key=device_key or None)
        return anchor_by_device[device_key]

    def _recording_predates_anchor(rec: Mapping[str, Any]) -> bool:
        return should_quarantine_derived({**rec, 'v3_derived': True}, [rec], _anchor_for_row(rec))

    def _untrusted_conv_predates_anchor(conv_row: Mapping[str, Any]) -> bool:
        return should_quarantine_untrusted_conversation(conv_row, _anchor_for_row(conv_row))

    try:
        for conv in raw_conversations:
            if conv is None:
                continue
            conv_id = conv.get('id')
            if _is_hidden_export_record(conv):
                if isinstance(conv_id, str) and conv_id:
                    quarantined_conv_ids.add(conv_id)
                continue
            if conv.get('recording'):
                if conv.get('capture_time_trust') == 'untrusted':
                    claims = [
                        claim_cid
                        for c in (conv.get('claims') or ())
                        if isinstance(c, Mapping) and isinstance((claim_cid := c.get('conversation_id')), str)
                    ]
                    if claims:
                        statuses: list[str] = []
                        has_active = False
                        for claim_cid in claims:
                            if claim_cid not in claim_status_cache:
                                claim_status_cache[claim_cid] = conversations_db.get_conversation_quarantine_status(
                                    uid, claim_cid
                                )
                            status = claim_status_cache[claim_cid]
                            statuses.append(status)
                            if status == 'active':
                                has_active = True
                                break
                        if not has_active and (
                            all(s == 'quarantined' for s in statuses) or _recording_predates_anchor(conv)
                        ):
                            if isinstance(conv_id, str) and conv_id:
                                quarantined_conv_ids.add(conv_id)
                                if audio is not None:
                                    audio.block(conv_id, 'before_pairing')
                            continue
                    elif _recording_predates_anchor(conv):
                        if isinstance(conv_id, str) and conv_id:
                            quarantined_conv_ids.add(conv_id)
                            if audio is not None:
                                audio.block(conv_id, 'before_pairing')
                        continue
            elif conv.get('capture_time_trust') == 'untrusted' and _untrusted_conv_predates_anchor(conv):
                if isinstance(conv_id, str) and conv_id:
                    quarantined_conv_ids.add(conv_id)
                    if audio is not None:
                        audio.block(conv_id, 'before_pairing')
                continue
            elif isinstance(conv_id, str) and conv_id:
                claim_status_cache[conv_id] = 'active'
            visible = disclose(uid, conv)
            if visible.row is not conv:
                restricted = True
            if visible.row is not None and conv.get('v3_recording_ids') not in (None, []) and not conv.get('recording'):
                redirects: dict[str, str] = {}
                # Even a locally redacted card must still respect its sources.
                candidate = visible.row
                if candidate is not conv:
                    candidate = dict(candidate, v3_recording_ids=conv['v3_recording_ids'])
                projected = (
                    project_card(
                        uid, conv_id, candidate, firestore_client=conversations_db.db, resolved_merges=redirects
                    )
                    if isinstance(conv_id, str) and conv_id
                    else None
                )
                visible = Disclosure(projected, visible.incomplete or projected is None)
                if audio is not None and projected is conv:
                    audio.resolve_merges(conv_id, redirects)
            if audio is not None:
                audio.observe(conv, whole=visible.row is conv and not visible.incomplete)
            incomplete |= visible.incomplete
            if visible.row is not conv:
                if isinstance(conv_id, str) and conv_id:
                    quarantined_conv_ids.add(conv_id)
            if visible.row is None or recheck:
                continue
            if not first:
                yield ",\n"
            first = False
            yield "    " + _dumps_record(visible.row, indent=4)
    finally:
        raw_conversations.close()
    yield "\n  ],\n"

    if recheck:
        if audio is not None:
            audio.complete = not incomplete
        return

    # Durable JIT receipts are user data too. They contain no pixels, but the
    # bounded derived vision description and lifecycle metadata remain part of
    # an exhaustive portability export.
    for collection_name, export_name in (
        ("frame_vision_receipts", "frame_vision_receipts"),
        ("conversation_keyframe_jobs", "conversation_keyframe_jobs"),
    ):
        rows = _checked_sources(uid, _iter_user_subcollection(uid, collection_name))
        first_row = next(rows, None)
        if first_row is not None:
            yield f'  "{export_name}": '
            yield from _yield_json_array(chain((first_row,), rows))
            yield ",\n"

    yield '  "memories": '
    if memories_spool is None:
        yield from _yield_json_array(_export_memories(uid))
    else:
        while chunk := memories_spool.read(64 * 1024):
            yield chunk
    yield ',\n'

    yield '  "memory_review_data": {\n'
    for index, collection_name in enumerate(MEMORY_REVIEW_EXPORT_COLLECTIONS):
        yield f"    {json.dumps(collection_name)}: "
        yield from _yield_json_array(_filter_export_records(uid, _iter_user_subcollection(uid, collection_name)))
        yield ",\n" if index < len(MEMORY_REVIEW_EXPORT_COLLECTIONS) - 1 else "\n"
    yield '  },\n'

    yield '  "memory_ledger_data": {\n'
    for index, collection_name in enumerate(MEMORY_LEDGER_EXPORT_COLLECTIONS):
        yield f"    {json.dumps(collection_name)}: "
        rows = _iter_user_subcollection(uid, collection_name)
        # Receipts preserve identifiers and audit state independently of source visibility.
        if collection_name not in ('memory_source_replacements', 'memory_deletion_receipts'):
            rows = _checked_sources(uid, rows)
        yield from _yield_json_array(row for row in rows if not _is_hidden_export_record(row))
        yield ",\n" if index < len(MEMORY_LEDGER_EXPORT_COLLECTIONS) - 1 else "\n"
    yield '  },\n'

    # JIT rows are content-free control/history records, but remain part of
    # the user's retained product history and therefore must be portable.
    yield '  "jit_data": {\n'
    for index, collection_name in enumerate(JIT_EXPORT_COLLECTIONS):
        yield f"    {json.dumps(collection_name)}: "
        yield from _yield_json_array(_iter_user_subcollection(uid, collection_name))
        yield ",\n" if index < len(JIT_EXPORT_COLLECTIONS) - 1 else "\n"
    yield '  },\n'

    # Soft-dismissed people stay in the user's portable archive even though
    # normal product and MCP reads hide them.
    people = cast(Sequence[Mapping[str, Any]], get_people(uid, include_dismissed=True))
    yield '  "people": ' + _dumps_record(people, indent=2) + ",\n"

    # Plugins-service connections (Notion CRM, Zapier, Multion) live outside users/{uid}.
    plugin_state = export_plugin_user_state(uid)
    yield '  "plugin_integrations": ' + _dumps(plugin_state, indent=2) + ",\n"

    yield '  "action_items": '
    yield from _yield_json_array(_checked_sources(uid, iter_all_action_items(uid)))
    yield ",\n"

    yield '  "task_data": {\n'
    task_export_sections = [
        (collection_name, _filter_export_records(uid, _iter_user_subcollection(uid, collection_name)))
        for collection_name in TASK_EXPORT_COLLECTIONS
    ]
    task_export_sections.extend(
        (
            export_name,
            _filter_export_records(
                uid, _iter_user_nested_subcollection(uid, parent_collection_name, child_collection_name)
            ),
        )
        for export_name, parent_collection_name, child_collection_name in TASK_NESTED_EXPORT_COLLECTIONS
    )
    task_export_sections.extend(
        (collection_name, _filter_export_records(uid, _iter_user_subcollection(uid, collection_name)))
        for collection_name in MEMORY_SWEEP_EXPORT_COLLECTIONS
    )
    for index, (collection_name, records) in enumerate(task_export_sections):
        yield f"    {json.dumps(collection_name)}: "
        yield from _yield_json_array(records)
        yield ",\n" if index < len(task_export_sections) - 1 else "\n"
    yield "  },\n"

    yield '  "chat_messages": [\n'
    first = True
    messages = _checked_sources(uid, chat_db.iter_all_messages(uid))
    try:
        for msg in cast(Iterable[Mapping[str, Any]], messages):
            if not first:
                yield ",\n"
            first = False
            yield "    " + _dumps_record(msg, indent=4)
    finally:
        messages.close()
    yield "\n  ]"

    if memories_spool is None:
        photo_source = iter_portability_guarded(conversations_db.iter_all_conversation_photos(uid))
        photo_rows = (
            _export_photo_manifest(uid, str(conversation_id), photo, require_bytes=False)
            for conversation_id, photo in photo_source
            if isinstance(photo, Mapping)
            and str(conversation_id) not in quarantined_conv_ids
            and not _is_hidden_export_record(photo)
        )
        try:
            first_photo = next(photo_rows, None)
            if first_photo is not None:
                yield ",\n"
                yield '  "conversation_photo_manifest": '
                yield from _yield_json_array(chain((first_photo,), photo_rows))
        finally:
            photo_rows.close()
            photo_source.close()
    else:
        # Photo manifests can contain base64 image bytes. Spool them independently
        # while conversations stream so account size cannot turn export into an
        # unbounded resident list.
        photo_spool = tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024, mode="w+", encoding="utf-8")
        photo_count = 0
        photo_source = iter_portability_guarded(conversations_db.iter_all_conversation_photos(uid))
        try:
            for conversation_id, photo in photo_source:
                if (
                    not isinstance(photo, Mapping)
                    or str(conversation_id) in quarantined_conv_ids
                    or _is_hidden_export_record(photo)
                ):
                    continue
                if photo_count:
                    photo_spool.write(",\n")
                photo_spool.write("    ")
                _dump(
                    _export_photo_manifest(uid, str(conversation_id), photo, require_bytes=False),
                    photo_spool,
                    indent=4,
                )
                photo_count += 1

            if photo_count:
                yield ",\n"
                yield '  "conversation_photo_manifest": [\n'
                photo_spool.seek(0)
                while chunk := photo_spool.read(64 * 1024):
                    yield chunk
                yield "\n  ]"
        finally:
            photo_source.close()
            photo_spool.close()

    # Frame-request metadata is user-owned audit history. Keep it separate from
    # conversation JSON and include a byte manifest for each referenced object.
    def frame_request_rows() -> Generator[Mapping[str, Any], None, None]:
        rows = _iter_user_subcollection(uid, "frame_requests")
        try:
            for row in rows:
                if (
                    not isinstance(row.get("state"), str)
                    or _is_hidden_export_record(row)
                    or str(row.get("conversation_id") or "") in quarantined_conv_ids
                ):
                    continue
                parent = row.get("conversation_id")
                if parent and (
                    not isinstance(parent, str) or '/' in parent or conversations_db.export_deleted_ids(uid, [parent])
                ):
                    continue
                request = dict(row)
                storage_id = request.get("storage_id")
                state = request["state"]
                cleanup_state = request.get("cleanup_state")
                # Uploaded and attached rows necessarily represent retained bytes.
                # A missing/malformed reference must abort before a 200 response;
                # metadata-only terminal states are allowed to omit pixels. Cleanup
                # deliberately preserves storage_id as audit metadata after object
                # deletion, so that stale identifier alone is not byte authority.
                cleanup_converged = cleanup_state in {"deleted", "not_required"}
                if state in {"uploaded", "attached"} or (not cleanup_converged and storage_id is not None):
                    request["image_manifest"] = _export_photo_manifest(
                        uid,
                        str(request.get("conversation_id") or ""),
                        {
                            "id": request.get("request_id") or request.get("id"),
                            "storage_id": storage_id,
                            "content_type": request.get("content_type"),
                            "created_at": request.get("created_at"),
                        },
                    )
                yield request
        finally:
            close = getattr(rows, 'close', None)
            if callable(close):
                close()

    frame_rows = frame_request_rows()
    try:
        first_frame = next(frame_rows, None)
        if first_frame is not None:
            yield ",\n"
            yield '  "frame_requests": '
            yield from _yield_json_array(chain((first_frame,), frame_rows))
    finally:
        frame_rows.close()

    yield "\n"

    if restricted:
        yield ',\n  "recording_redactions": {"applied": true}'
    if incomplete:
        if audio is not None:
            audio.complete = False
        yield ',\n  "export_complete": false\n}\n'
    elif memories_spool is None:
        yield ',\n  "export_complete": true\n}\n'
    else:
        yield "}\n"


def recheck_audio_visibility(uid: str, audio: ExportAudio) -> Iterator[str]:
    with portability_read_scope(PortabilityReadContext()):
        yield from _iter_user_data_export_from_spool(uid, None, audio, recheck=True)


def iter_user_data_export(
    uid: str, *, audio: ExportAudio | None = None, read_context: Optional[PortabilityReadContext] = None
) -> Iterator[str]:
    # Build the complete export before the first response byte. Every retained
    # image object and every authority-sensitive section must either be present
    # or raise a real HTTP error; a 200 response containing a truncated archive
    # is not a successful portability export. Both spools spill to disk after a
    # bounded in-memory prefix, so this remains safe for large accounts.
    with portability_read_scope(read_context):
        memories_spool = _spool_export_memories_json(uid)
        export_spool = tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024, mode="w+", encoding="utf-8")
        try:
            for chunk in _iter_user_data_export_from_spool(uid, memories_spool, audio):
                export_spool.write(chunk)
            export_spool.seek(0)
        except BaseException:
            export_spool.close()
            raise
        finally:
            memories_spool.close()
    return cast(Iterator[str], SpooledExportIterator(export_spool))


def iter_user_data_export_streaming(
    uid: str, *, read_context: Optional[PortabilityReadContext] = None
) -> Iterator[str]:
    context = read_context if read_context is not None else PortabilityReadContext()
    return cast(Iterator[str], PortabilityScopedIterator(_iter_user_data_export_from_spool(uid, None), context))
