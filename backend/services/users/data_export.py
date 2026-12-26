from __future__ import annotations

import json
import base64
import tempfile
from collections import Counter
from datetime import datetime
from functools import partial
from itertools import chain
from typing import (
    IO,
    Any,
    Callable,
    Collection,
    Generator,
    Iterable,
    Iterator,
    Mapping,
    Optional,
    Sequence,
    TypeVar,
    cast,
)

from google.api_core.exceptions import NotFound

from database import chat as chat_db
from database.conversation_disclosure import Disclosure, disclose
from database.conversation_markers import ConversationMarkersUnavailable, InvalidConversationReference
from utils.conversations.media_disclosure import CardUnreadable, READ_ERRORS, pairing_allows, project_card, read_card
from database import conversations as conversations_db
from database import rpc_deadline
from database.action_items import iter_all_action_items
from database.plugin_user_state import export_plugin_user_state
from database.recording_cuts import SEND_BLOCKED
from database.transcript_multipart import MultipartReadExpired
from database.transcript_pointer import MultipartPointerReadExpired
from utils.retrieval.frame_request_storage import download_frame_request_pixels
from database.users import get_people, get_user_profile
from services.users.data_export_sources import ExportSources
from services.users.export_audio import ExportAudio
from services.users import data_export_iterators as _export_iterators
from services.users import data_export_registry as registry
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
_iter_user_child_collections = _export_iterators.iter_user_child_collections
_list_user_collections = _export_iterators.list_user_collections
database_client = _export_iterators.database_client


class PortabilityExportIncomplete(RuntimeError):
    """A retained user-data object could not be included in the export."""


class ExportReadUnavailable(RuntimeError):
    """A visibility read still failed after one retry."""

    retry_after = 5


_OMISSION_REASONS = {
    'missing': 'A source recording could not be found.',
    'claims': 'The link between the conversation and its recording could not be verified.',
    'intervals': 'The time range of the conversation could not be verified.',
    'invalid': 'A recording link was invalid.',
}
_EXCLUDED = 'The recording was deleted, hidden or restricted by recording permissions.'
_INVALID_REFERENCE = 'A conversation link was invalid.'
_READ_SECONDS = 5.0


_T = TypeVar('_T')


def _retry_read(read: Callable[[], _T]) -> _T:
    """Retry one visibility read before committing its output. Never replay an emitted row."""
    deadline = rpc_deadline.now() + 2 * _READ_SECONDS
    for attempt in range(2):
        check_portability_read()
        try:
            # Bound the underlying SDK calls too, including lookups inside pairing and disclosure.
            with rpc_deadline.rpc_deadline(min(deadline, rpc_deadline.now() + _READ_SECONDS)):
                if (rpc_deadline.remaining() or 0) <= 0:
                    raise TimeoutError
                return read()
        except (CardUnreadable, *READ_ERRORS) as exc:
            if attempt:
                raise ExportReadUnavailable from exc
    raise AssertionError('unreachable')


def _export_marker_ids(uid: str) -> Iterator[str]:
    """Retry only the current page. A partial attempt can add exclusions but never erase them."""
    cursor = None
    while True:
        observed: set[str] = set()

        def page(after: str | None = cursor) -> str | None:
            last = None
            count = 0
            for row in _iter_user_subcollection(uid, 'deleted_conversations', marker_after=after or ''):
                last = str(row.get('marker_cursor', row['id']))
                observed.update((last, str(row['id'])))
                count += 1
            if after and last and last <= after:
                raise InvalidConversationReference('Invalid marker cursor')
            return last if count == _export_iterators.MARKER_PAGE_SIZE else None

        cursor = _retry_read(page)
        yield from observed
        if cursor is None:
            return


def _export_card(
    uid: str, conv: JsonRecord, audio: ExportAudio | None, affected_sources: set[str]
) -> tuple[Disclosure, str | None, bool]:
    visible = disclose(uid, conv, strict=audio is None)
    restricted = visible.row is not conv
    reason = None
    if visible.incomplete:
        reason = 'Some recording intervals could not be verified.'
    if visible.row is None or conv.get('recording') or conv.get('v3_recording_ids') in (None, []):
        return visible, reason, restricted
    cid = conv.get('id')
    if not isinstance(cid, str) or not cid:
        return Disclosure(None, True), _OMISSION_REASONS['invalid'], restricted
    candidate = visible.row
    if restricted:
        candidate = dict(candidate, v3_recording_ids=conv['v3_recording_ids'])
    redirects: dict[str, str] = {}
    if audio is not None:
        # The private archive still requires every projected card, even for a known exclusion.
        view = project_card(uid, cid, candidate, firestore_client=conversations_db.db, resolved_merges=redirects)
        if view is conv:
            audio.resolve_merges(cid, redirects)
        return Disclosure(view, visible.incomplete or view is None), None, restricted
    verified_targets: set[str] = set()
    card = read_card(uid, cid, candidate, firestore_client=conversations_db.db, verified_targets=verified_targets)
    if card.view is not None and card.omission is not None:
        reason = _OMISSION_REASONS[card.omission]
        restricted = True
    # A local gap still counts even if the source is intentionally withheld.
    if card.view is None and card.omission != 'withheld':
        reason = _OMISSION_REASONS.get(card.omission or 'invalid', _OMISSION_REASONS['invalid'])
    if reason is not None:
        affected_sources.update(verified_targets)
    return Disclosure(card.view, reason is not None), reason, restricted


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


def _spool_export_memories_json(uid: str) -> IO[str]:
    """Materialize the memories, one JSON object per line, before any bytes reach the client.

    Spools to a bounded in-memory buffer with automatic disk spillover so large
    exports stay scalable without emitting partial JSON when iteration fails.
    """
    # 8 MiB before spilling to disk keeps typical exports in memory while
    # bounding resident size for very large accounts.
    spool = tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024, mode="w+", encoding="utf-8")
    try:
        # One memory per line: each is checked against the conversations once those have been read.
        for memory in MemoryService().iter_portability_export_memories(uid, include_archive=True):
            spool.write(_dumps_record(memory.model_dump(mode="python")) + "\n")
        spool.seek(0)
        return spool
    except BaseException:
        spool.close()
        raise


def _export_photo_manifest(
    uid: str,
    conversation_id: str,
    photo: Mapping[str, Any],
    *,
    require_bytes: bool = True,
    missing_images: set[str] | None = None,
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
        # Only the account API can describe a missing object in an explicitly incomplete file.
        # The private job must still stop before publishing an archive.
        check_portability_read()
        if missing_images is not None and storage_id in missing_images:
            result['bytes_unavailable_reason'] = 'missing_object'
            return result
        try:
            payload = download_frame_request_pixels(uid, storage_id)
        except NotFound:
            if missing_images is None:
                raise
            missing_images.add(storage_id)
            result['bytes_unavailable_reason'] = 'missing_object'
            return result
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


def _filter_export_records(rows: Iterable[Mapping[str, Any]]) -> Generator[Mapping[str, Any], None, None]:
    for row in rows:
        if not _is_hidden_export_record(row):
            yield row


def _section_rows(uid: str, path: str, whole: Collection[str], sources: ExportSources) -> Iterator[Mapping[str, Any]]:
    """Every row of one declared collection, decoded as declared, without speech from outside ``whole``."""
    entry = cast(registry.Export, registry.USER_COLLECTIONS[path])
    parent, _, child = path.partition('/')
    rows = _iter_user_nested_subcollection(uid, parent, child) if child else _iter_user_subcollection(uid, path)
    decoded = (registry.decode_row(uid, entry, row) for row in rows)
    if entry.deleted == 'prove':
        return sources.proved(decoded, entry.speech)
    kept = (row for item in decoded if (row := registry.without_cut_speech(entry, item, whole)) is not None)
    readers = {'out': sources.kept, 'memory': sources.memory_states, 'unlink': sources.unlinked}
    return readers[entry.deleted](kept) if entry.deleted else kept


def _yield_section(name: str, sections: Mapping[str, Iterable[Mapping[str, Any]]]) -> Iterator[str]:
    yield f'  {json.dumps(name)}: {{\n'
    for index, (key, rows) in enumerate(sections.items()):
        yield f"    {json.dumps(key)}: "
        yield from _yield_json_array(rows)
        yield ",\n" if index < len(sections) - 1 else "\n"
    yield '  },\n'


def _yield_nested_records(uid: str, found: set[str], conversation_ids: Sequence[str]) -> Iterator[str]:
    """Walk every declared parent once, writing the subcollections that have no section of their own."""
    yield '  "nested_records": [\n'
    first = True
    for parent in registry.PARENTS:
        wanted = {
            child
            for child in registry.children(parent)
            if getattr(registry.USER_COLLECTIONS[f'{parent}/{child}'], 'section', None) == 'nested_records'
        }
        # Deleted, cut, failed and quarantined conversations are not whole in the file, so nothing below them is.
        rows = _iter_user_child_collections(
            uid, parent, wanted, found, parent_ids=conversation_ids if parent == 'conversations' else None
        )
        for child, row in rows:
            if row is None:
                yield '\n'
                continue
            path = f'{parent}/{child}'
            record = registry.decode_row(uid, cast(registry.Export, registry.USER_COLLECTIONS[path]), row)
            if _is_hidden_export_record(record):
                continue
            if not first:
                yield ",\n"
            first = False
            yield "    " + _dumps_record({**record, 'collection_path': path}, indent=4)
    yield "\n  ]"


def _export_manifest(found: set[str]) -> JsonRecord:
    """What this user has that the file does not carry, by collection name only."""
    return {
        'about': registry.ABOUT,
        'left_out': {
            path: reason for path in sorted(found) if isinstance(reason := registry.USER_COLLECTIONS.get(path), str)
        },
        'undeclared': sorted(path for path in found if path not in registry.USER_COLLECTIONS),
    }


def _iter_user_data_export_from_spool(
    uid: str, memories_spool: IO[str] | None, audio: ExportAudio | None = None, *, recheck: bool = False
) -> Iterator[str]:
    def read(operation: Callable[[], _T]) -> _T:
        return operation() if audio is not None else _retry_read(operation)

    issues: Counter[str] = Counter()
    omitted: set[str] = set()
    uncertain_recordings: set[str] = set()
    affected_sources: set[str] = set()
    missing_images: set[str] | None = set() if audio is None else None

    def explanations() -> str:
        counts = issues.copy()
        if missing_images:
            counts['An image file could not be found.'] = len(missing_images)
        if unmatched := len(uncertain_recordings - affected_sources):
            counts['Some recording intervals could not be verified.'] += unmatched
        fields = []
        if omitted:
            fields.append('  "export_omissions": ' + _dumps({_EXCLUDED: len(omitted)}))
        if counts:
            fields.append('  "export_issues": ' + _dumps(counts))
        return ',\n'.join(fields)

    def failure_tail(error: Exception) -> str:
        if audio is not None:
            # The private archive worker needs the underlying failure to stop audio preparation.
            audio.complete = False
            raise error
        if isinstance(error, InvalidConversationReference):
            issues[_INVALID_REFERENCE] += 1
            return explanations() + ',\n  "export_complete": false\n}\n'
        if memories_spool is not None or recheck:
            raise ExportReadUnavailable from error
        # Headers have been sent. Stop at a record boundary before writing any derived sections.
        return (
            '  "export_error": "temporary_read_failure",\n'
            f'  "retry_after_seconds": {ExportReadUnavailable.retry_after},\n'
            '  "export_complete": false\n}\n'
        )

    yield "{\n"

    try:
        profile = cast(JsonRecord | None, read(lambda: get_user_profile(uid)))
    except ExportReadUnavailable as error:
        yield failure_tail(error)
        return
    if audio is not None:
        audio.account(profile or {})
    yield ('  "profile": ' + _dumps_record(profile if profile else {}, indent=2) + ",\n")

    yield '  "conversations": [\n'
    first = True
    incomplete = False
    restricted = False
    quarantined_conv_ids: set[str] = set()
    sources = ExportSources()

    def observe_export(row: Mapping[str, Any]) -> None:
        sources.observe(row)
        cid = row.get('id')
        # Never count raw documents here. Retention can keep an otherwise invisible tombstone alive.
        if isinstance(cid, str) and (
            row.get('deleted')
            or row.get('v3_audio_erased')
            or row.get('v3_audio_purge_pending')
            or _is_hidden_export_record(row)
        ):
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
    anchor_by_device: dict[tuple[str, ...], datetime | None] = {}
    whole_conv_ids: list[str] = []

    def _anchor_for_row(row: Mapping[str, Any]) -> datetime | None:
        raw_device = row.get("client_device_id") or row.get("device_key")
        device_key = raw_device.strip() if isinstance(raw_device, str) and raw_device.strip() else ""
        # The same phone can receive recordings from devices paired on different dates.
        keys = tuple(
            value.strip() if isinstance(value, str) else ''
            for value in (device_key, row.get('device_key'), row.get('capture_device_key'))
        )
        if keys not in anchor_by_device:
            anchor_by_device[keys] = read(
                lambda: resolve_pairing_anchor(
                    uid, recordings=[row], device_key=device_key or None, strict=audio is None
                )
            )
        return anchor_by_device[keys]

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
                                claim_status_cache[claim_cid] = read(
                                    partial(conversations_db.get_conversation_quarantine_status, uid, claim_cid)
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
            visible, reason, reduced = read(lambda: _export_card(uid, conv, audio, affected_sources))
            incomplete |= visible.incomplete
            restricted |= reduced
            if audio is None and reason is not None:
                if conv.get('recording') and isinstance(conv_id, str):
                    uncertain_recordings.add(conv_id)
                else:
                    links = conv.get('v3_recording_ids')
                    if isinstance(links, list):
                        affected_sources.update(link for link in links if isinstance(link, str))
                    if visible.row is not None:
                        reason = 'Only part of the conversation could be verified.'
                    issues[reason] += 1
            elif (
                audio is None
                and visible.row is None
                and not conv.get('recording')
                and not conv.get('deleted')
                and not conv.get('v3_audio_erased')
                and isinstance(conv_id, str)
                and conv_id
            ):
                omitted.add(conv_id)
            if audio is not None:
                # The app's pairing and owner checks, also when the pairing date is unknown. A failed read stops the export.
                if isinstance(conv_id, str) and not pairing_allows(uid, conv, strict=True):
                    audio.block(conv_id, 'before_pairing')
                elif isinstance(conv_id, str) and conv.get('owner_uid') not in (None, '', uid):
                    audio.block(conv_id, 'unrecognized')
                audio.observe(conv, whole=visible.row is conv and not visible.incomplete)
            if visible.row is not conv:
                if isinstance(conv_id, str) and conv_id:
                    quarantined_conv_ids.add(conv_id)
                    sources.shortened(conv)
            if visible.row is None or recheck:
                continue
            if not first:
                yield ",\n"
            first = False
            # Below or beside a cut conversation, no raw transcript, quote or correction has a trustworthy boundary.
            if visible.row is conv and isinstance(conv_id, str) and conv_id:
                whole_conv_ids.append(conv_id)
            # Names a conversation the user deleted, and only a vendor send check reads it.
            shown = {key: value for key, value in visible.row.items() if key != SEND_BLOCKED}
            yield "    " + _dumps_record(shown, indent=4)

        whole = frozenset(whole_conv_ids)
        if not recheck:
            markers = (
                _export_marker_ids(uid)
                if audio is None
                else (str(row['id']) for row in _iter_user_subcollection(uid, 'deleted_conversations'))
            )
            sources.settle(markers, hidden=quarantined_conv_ids, whole=whole)
    except (
        ExportReadUnavailable,
        ConversationMarkersUnavailable,
        MultipartReadExpired,
        MultipartPointerReadExpired,
        *READ_ERRORS,
    ) as exc:
        # Marker batches and expired multipart rows already retry inside their readers.
        yield '\n  ],\n' + failure_tail(exc)
        return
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
    for export_name, path in registry.section('top').items():
        rows = iter(_section_rows(uid, path, whole, sources))
        first_row = next(rows, None)
        if first_row is not None:
            yield f'  "{export_name}": '
            yield from _yield_json_array(chain((first_row,), rows))
            yield ",\n"

    yield '  "memories": '
    if memories_spool is None:
        memory_items = iter_portability_guarded(
            MemoryService().iter_portability_export_memories(uid, include_archive=True)
        )
        try:
            yield from _yield_json_array(sources.memories(memory.model_dump(mode="python") for memory in memory_items))
        finally:
            memory_items.close()
    else:
        yield from _yield_json_array(sources.memories(json.loads(line) for line in memories_spool))
    yield ',\n'

    # The ledger first: it names the deleted memories that review rows can still repeat.
    for section_name in ('memory_ledger_data', 'memory_review_data'):
        yield from _yield_section(
            section_name,
            {
                key: _filter_export_records(_section_rows(uid, path, whole, sources))
                for key, path in registry.section(section_name).items()
            },
        )

    # JIT rows are content-free control/history records, but remain part of
    # the user's retained product history and therefore must be portable.
    yield from _yield_section(
        'jit_data',
        {key: _section_rows(uid, path, whole, sources) for key, path in registry.section('jit_data').items()},
    )

    # Soft-dismissed people stay in the user's portable archive even though
    # normal product and MCP reads hide them.
    people = cast(Sequence[Mapping[str, Any]], get_people(uid, include_dismissed=True))
    yield '  "people": ' + _dumps_record(list(sources.people(people)), indent=2) + ",\n"

    # Plugins-service connections (Notion CRM, Zapier, Multion) live outside users/{uid}.
    plugin_state = export_plugin_user_state(uid)
    yield '  "plugin_integrations": ' + _dumps(plugin_state, indent=2) + ",\n"

    yield '  "action_items": '
    yield from _yield_json_array(sources.tasks(iter_all_action_items(uid)))
    yield ",\n"

    for section_name in ('task_data', 'other_data'):
        yield from _yield_section(
            section_name,
            {
                key: _filter_export_records(_section_rows(uid, path, whole, sources))
                for key, path in registry.section(section_name).items()
            },
        )

    yield '  "chat_messages": [\n'
    first = True
    messages = iter_portability_guarded(chat_db.iter_all_messages(uid))
    try:
        for msg in sources.messages(cast(Iterable[Mapping[str, Any]], messages)):
            if not first:
                yield ",\n"
            first = False
            yield "    " + _dumps_record(msg, indent=4)
    finally:
        messages.close()
    yield "\n  ]"

    def attachments(name: str, rows: Iterator[Mapping[str, Any]]) -> Generator[str, None, bool]:
        # Rows are authorized before the iterator yields them, hence no dangling comma on a failed read.
        opened = False
        try:
            first_row = next(rows, None)
            if first_row is not None:
                yield ',\n  "' + name + '": '
                opened = True
                yield from _yield_json_array(chain((first_row,), rows))
        except (ConversationMarkersUnavailable, *READ_ERRORS) as error:
            yield ('\n  ]' if opened else '') + ',\n' + failure_tail(error)
            return False
        return True

    if memories_spool is None:
        photo_source = iter_portability_guarded(conversations_db.iter_all_conversation_photos(uid))
        photo_rows = (
            _export_photo_manifest(uid, str(conversation_id), photo, require_bytes=False, missing_images=missing_images)
            for conversation_id, photo in photo_source
            if isinstance(photo, Mapping)
            and str(conversation_id) not in quarantined_conv_ids
            and not _is_hidden_export_record(photo)
        )
        try:
            if not (yield from attachments('conversation_photo_manifest', photo_rows)):
                return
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
                    _export_photo_manifest(
                        uid, str(conversation_id), photo, require_bytes=False, missing_images=missing_images
                    ),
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
        except (ConversationMarkersUnavailable, *READ_ERRORS) as error:
            yield ',\n' + failure_tail(error)
            return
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
                        missing_images=missing_images,
                    )
                yield request
        finally:
            close = getattr(rows, 'close', None)
            if callable(close):
                close()

    frame_rows = frame_request_rows()
    try:
        if not (yield from attachments('frame_requests', frame_rows)):
            return
    finally:
        frame_rows.close()

    found = set(_list_user_collections(uid))
    yield ",\n"
    yield from _yield_nested_records(uid, found, whole_conv_ids)
    yield ',\n  "export_manifest": ' + _dumps(_export_manifest(found), indent=2)

    yield "\n"

    if restricted:
        yield ',\n  "recording_redactions": {"applied": true}'
    if fields := explanations():
        yield ',\n' + fields
    if incomplete or issues or missing_images:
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
    uid: str, *, audio: ExportAudio | None = None, read_context: Optional[PortabilityReadContext] = None
) -> Iterator[str]:
    context = read_context if read_context is not None else PortabilityReadContext()
    return cast(Iterator[str], PortabilityScopedIterator(_iter_user_data_export_from_spool(uid, None, audio), context))
