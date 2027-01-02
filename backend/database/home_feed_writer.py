"""No-I/O Home projection coverage fence at the existing atomic Commit boundary.

Content remains on owning documents. episode_links contains content-free dirty
receipts so explicit preparation can reconcile hard deletes without scanning
history. Result positions and source preconditions belong to the existing fence.
"""

from uuid import UUID, uuid4
from contextvars import ContextVar
from contextlib import contextmanager
import inspect
from functools import wraps
from threading import Lock
from typing import TYPE_CHECKING, Any, Mapping
import weakref

from config.capture_retention import RETAINED_AT
from config.home import home_producer_lease_skip_enabled, home_receipt_known_dirty_skip_enabled
from config.listen_reconnect import FIELD as PRODUCER_FIELD
from database.batch_account_authority_schema import USER_POLICY_FIELDS

from database.home_feed_fields import LIST_TRANSCRIPT, LIST_TRANSCRIPT_SOURCE_VERSION as LIST_SOURCE_VERSION

if TYPE_CHECKING:
    from google.cloud.firestore_v1.types import Document, DocumentMask, Value, Write
else:
    try:
        from google.cloud.firestore_v1.types import Document, DocumentMask, Value, Write
    except ImportError:
        # Unit tests that replace google.cloud.firestore_v1 with a non-package stub still import
        # note_stored_conversation via conversations_v3; real Commit hooks always have the SDK.
        Document = DocumentMask = Value = Write = None  # type: ignore[assignment]
from models.finalization_owner import CUSTODY_FIELD

_ERASING_ROOTS: ContextVar[frozenset[str]] = ContextVar("home_feed_erasing_roots", default=frozenset())

_ERASING: ContextVar[frozenset[str]] = ContextVar("home_feed_erasing_owner", default=frozenset())


def suppress_during_account_erasure(fn):
    @wraps(fn)
    def wrapped(uid, *args, **kwargs):
        token = _ERASING.set(_ERASING.get() | {uid})
        try:
            return fn(uid, *args, **kwargs)
        finally:
            _ERASING.reset(token)

    return wrapped


CONTROL = 'home_feed_control'
SCHEMA = 1
# Metadata progress does not remove source text or change feed ownership.
SAFE_FIELDS = frozenset(
    {
        'action_item_refresh',
        'updated_at',
        'last_speech_at',
        'last_activity_at',
        'member_activity',
        'processing_admitted_at',
        'processing_heartbeat_at',
        'postprocessing',
        'playback_eager_epoch',
        'audio_files',
        'audio_url',
        'audio_base64_url',
        'record_upload_sessions',
        'sync_audio_writers',
        'sync_audio_upload_revision',
        'share_email_recipients',
        'share_email_in_flight',
        'external_data',
        'summary_due_at',
        'v3_live_title_state',
        'v3_early_name',
        'demand_enrichment_applied_hash',
        'demand_memories',
        'demand_app',
        'derived_effects_transcript_sha256',
        'go_eager_applied_revision',
    }
)


# listen_batch_reconnect.renew rewrites only this nested lease every RENEW_SECONDS; it carries no Home content.
PRODUCER_LEASE_PATH = f'{PRODUCER_FIELD}.lease_expires_at'


# Firestore transaction id -> the Transaction whose callback recorded receipt hints. Weak: a hint lives
# exactly as long as its transaction object, and a retried attempt runs under a new id, so a hint read by
# one attempt never applies to another.
_RECEIPT_HINTS: 'weakref.WeakValueDictionary[bytes, Any]' = weakref.WeakValueDictionary()
_RECEIPT_HINT_ATTR = '_omi_home_dirty_receipts'
_RECEIPT_HINT_LOCK = Lock()


def _generated_version(value: Any) -> bool:
    """A home_source_version the Commit hook (or its Go mirror) generated: a canonical uuid4 hex."""
    try:
        return isinstance(value, str) and UUID(hex=value).version == 4 and UUID(hex=value).hex == value
    except ValueError:
        return False


def receipt_known_dirty(row: Mapping[str, Any] | None) -> bool:
    """Whether a stored conversation proves its ``episode_links`` receipt is already ``home_dirty``.

    The Commit hook (and Go's stageHome) writes a fresh generated ``home_source_version`` and the
    receipt ``home_dirty=True`` in one Commit. Only Home preparation clears the receipt, and it does so
    in the transaction that stores ``home_prepared_source_version == home_source_version`` on the same
    conversation (or for a conversation that no longer exists). So a stored generated version that
    preparation has not caught up with means the receipt is still dirty.
    """
    if not row:
        return False
    version = row.get('home_source_version')
    return _generated_version(version) and row.get('home_prepared_source_version') != version


def note_stored_conversation(transaction: Any, ref: Any, row: Mapping[str, Any] | None) -> None:
    """Record a conversation this transaction attempt read whose Home receipt is already dirty.

    ``row`` must be read inside ``transaction``: the read locks the conversation, so preparation cannot
    clear the receipt before this attempt commits. ``ref`` is that conversation's DocumentReference. The
    Commit hook then leaves that receipt's upsert out of this attempt's Commit (it would bill a write that
    changes nothing). Never raises; anything unexpected keeps the receipt write.
    """
    try:
        if not receipt_known_dirty(row) or not home_receipt_known_dirty_skip_enabled():
            return
        tx_id = getattr(transaction, '_id', None)
        path = getattr(ref, 'path', None)
        if not isinstance(tx_id, bytes) or not tx_id or not isinstance(path, str):
            return
        with _RECEIPT_HINT_LOCK:
            hints = getattr(transaction, _RECEIPT_HINT_ATTR, None)
            if hints is None or hints[0] != tx_id:
                hints = (tx_id, set())
                setattr(transaction, _RECEIPT_HINT_ATTR, hints)
                _RECEIPT_HINTS[tx_id] = transaction
            hints[1].add(path)
    except Exception:
        return


_FENCED_KNOWN_DIRTY: ContextVar[frozenset[str]] = ContextVar("home_feed_fenced_known_dirty", default=frozenset())


@contextmanager
def fenced_known_dirty(path: str | None):
    """Name a conversation whose read proved its receipt dirty, for one write fenced on that read.

    ``path`` is the conversation's DocumentReference path. The Commit hook leaves that receipt's upsert
    out only when the request's write to it carries a last-update-time precondition: a Commit that
    lands proves the conversation (and so its receipt, see ``receipt_known_dirty``) did not change
    since the read. An unfenced write of the same path keeps the receipt.
    """
    if not path:
        yield
        return
    token = _FENCED_KNOWN_DIRTY.set(_FENCED_KNOWN_DIRTY.get() | {path})
    try:
        yield
    finally:
        _FENCED_KNOWN_DIRTY.reset(token)


def dirty_receipt_path(ref: Any, row: Mapping[str, Any] | None) -> str | None:
    """``ref``'s path when its stored ``row`` proves the Home receipt dirty and the skip is on."""
    if not receipt_known_dirty(row) or not home_receipt_known_dirty_skip_enabled():
        return None
    path = getattr(ref, 'path', None)
    return path if isinstance(path, str) else None


def update_conversation_unfenced(ref: Any, data: Mapping[str, Any], row: Mapping[str, Any] | None, fence) -> Any:
    """``ref.update(data)``, fenced on the read of ``row`` only to drop a receipt that read proved dirty.

    ``fence()`` returns the last-update-time write option of that read. A conversation that moved since
    (FailedPrecondition) is written exactly as before, unfenced and with its receipt.
    """
    path = dirty_receipt_path(ref, row)
    if path:
        from google.api_core.exceptions import FailedPrecondition

        try:
            with fenced_known_dirty(path):
                return ref.update(data, option=fence())
        except FailedPrecondition:
            pass
    return ref.update(data)


def _fenced_known_dirty(request: Any) -> set[str]:
    paths = _FENCED_KNOWN_DIRTY.get()
    if not paths:
        return set()
    raw_writes = request.get('writes') if isinstance(request, dict) else getattr(request, 'writes', None)
    proven = set()
    for raw in raw_writes or ():
        write = Write.pb(Write(raw) if isinstance(raw, dict) else raw)
        if not write.HasField('update') or not write.current_document.HasField('update_time'):
            continue
        parts = write.update.name.split('/')
        path = '/'.join(parts[5:9]) if len(parts) == 9 and parts[4] == 'documents' else ''
        if path in paths:
            proven.add(path)
    return proven


def known_dirty_receipts(request: Any) -> frozenset[str]:
    """Conversation paths whose receipt the committing transaction attempt (or a fenced write) proved dirty.

    Never raises.
    """
    try:
        fenced = _fenced_known_dirty(request)
    except Exception:
        fenced = set()
    try:
        tx_id = request.get('transaction') if isinstance(request, dict) else getattr(request, 'transaction', None)
        if not tx_id:
            return frozenset(fenced)
        with _RECEIPT_HINT_LOCK:
            transaction = _RECEIPT_HINTS.get(tx_id)
            hints = getattr(transaction, _RECEIPT_HINT_ATTR, None) if transaction is not None else None
            # The SDK clears _id once an attempt commits or rolls back, so a finished attempt's hints never
            # apply to a later transaction, even one given the same id.
            if hints is None or hints[0] != tx_id or getattr(transaction, '_id', None) != tx_id:
                return frozenset(fenced)
            return frozenset(hints[1] | fenced)
    except Exception:
        return frozenset(fenced)


def _parts(write):
    path = write.delete or write.update.name or write.transform.document
    parts = path.split('/')
    return parts if len(parts) == 9 and parts[4:6] == ['documents', 'users'] else []


def _policy_owner(write):
    path = write.delete or write.update.name or write.transform.document
    parts = path.split('/')
    if len(parts) < 7 or parts[4:6] != ['documents', 'users']:
        return None
    if len(parts) == 9 and parts[7] in {'subscriptions', 'privacy'}:
        return '/'.join(parts[:7])
    roots = {p.split('.', 1)[0].strip('`') for p in write.update_mask.field_paths}
    roots.update(t.field_path.split('.', 1)[0] for t in write.update_transforms)
    if (
        len(parts) == 7
        and not write.delete
        and (not Write.pb(write).HasField('update_mask') or roots.intersection(USER_POLICY_FIELDS))
    ):
        return '/'.join(parts[:7])
    return None


def affects_home(write):
    write = Write(write) if isinstance(write, dict) else write
    if _policy_owner(write):
        return True
    parts = _parts(write)
    if not parts or parts[7] not in {'conversations', 'episodes', 'deleted_conversations'}:
        return False
    if write.delete or not Write.pb(write).HasField('update_mask'):
        return True
    paths = list(write.update_mask.field_paths)
    if parts[7] == 'conversations' and home_producer_lease_skip_enabled():
        paths = [p for p in paths if p != PRODUCER_LEASE_PATH]
    fields = {p.split('.', 1)[0].strip('`') for p in paths}
    fields.update(t.field_path.split('.', 1)[0] for t in write.update_transforms)
    if parts[7] == 'conversations':
        # A saver lists only the player. Neither field contributes Home content.
        if fields == {'audio_files', 'recording_pieces'}:
            return False
        # Queue-only parking cannot change Home. A version stamp could overflow a full recording.
        if (
            fields <= {'v3_owner_deleted', 'v3_pending', 'v3_pending_since'}
            and 'v3_pending_since' not in write.update.fields
            and not write.update_transforms
            and not write.update.fields.get('v3_pending', Value()).boolean_value
        ):
            return False
        # Nested lease and receipt updates carry no Home content. Mixed
        # output commits still follow the normal Home invalidation rules.
        fields.discard(CUSTODY_FIELD)
        fields.discard(RETAINED_AT)
    additive = write.update.fields.get('home_append_only')
    if (
        additive is not None
        and additive.boolean_value
        and not fields.intersection(
            {
                'structured',
                'deleted',
                'discarded',
                'is_locked',
                'sync_merged_into',
                'dream_duplicate_of',
                'episode_id',
                'user_title',
                'relevance_decision',
                'status',
                'user_corrections',
                'sync_relevance_user_kept',
                'folder_user_set',
                'has_photos',
                'sync_bridge_pending',
            }
        )
    ):
        return False
    # Preparation only changes home_* fields, atomically with its control CAS.
    return any(not p.startswith('home_') and p not in SAFE_FIELDS for p in fields)


def _patch(path, values):
    return Write(update=Document(name=path, fields=values), update_mask=DocumentMask(field_paths=list(values)))


def augment_home_writes(writes, known_dirty: frozenset[str] = frozenset()):
    """Append Home receipts and control; ``known_dirty`` names conversations whose receipt is already dirty."""
    writes = [Write(write) if isinstance(write, dict) else write for write in writes]
    additions, owners, policy_owners = [], set(), set()
    deleted_owners = {write.delete for write in writes if write.delete and len(write.delete.split('/')) == 7}
    for index, write in enumerate(writes):
        policy_owner = _policy_owner(write)
        if (
            policy_owner
            and policy_owner not in deleted_owners
            and policy_owner not in _ERASING_ROOTS.get()
            and policy_owner.split('/')[6] not in _ERASING.get()
        ):
            owners.add(policy_owner)
            policy_owners.add(policy_owner)
        parts = _parts(write)
        if not affects_home(write):
            # Append-only writes bypass Home invalidation, but can change
            # transcript-derived speech, duration and previews.
            if parts and parts[7] == 'conversations' and write.update.name:
                paths = write.update_mask.field_paths
                if any(p.split('.', 1)[0].strip('`') == 'transcript_segments' for p in paths):
                    prepared = Write(write)
                    for field in (LIST_TRANSCRIPT, LIST_SOURCE_VERSION):
                        prepared.update.fields.pop(field, None)
                        if field not in prepared.update_mask.field_paths:
                            prepared.update_mask.field_paths.append(field)
                    writes[index] = prepared
            continue
        if not parts or parts[7] not in {'conversations', 'episodes', 'deleted_conversations'}:
            continue
        owner = '/'.join(parts[:7])
        if owner in deleted_owners or owner in _ERASING_ROOTS.get() or parts[6] in _ERASING.get():
            continue
        owners.add(owner)
        values = {}
        if parts[7] == 'episodes':
            if write.delete:
                policy_owners.add(owner)
            else:
                values = {
                    'home_needs_prepare': Value(boolean_value=True),
                    'home_content_epoch': Value(string_value=uuid4().hex),
                }
        elif parts[7] == 'conversations' and not write.delete:
            paths = (
                list(write.update_mask.field_paths)
                + [t.field_path for t in write.update_transforms]
                + [t.field_path for t in write.transform.field_transforms]
            )
            roots = {p.split('.', 1)[0].strip('`') for p in paths} | set(write.update.fields)
            values = {'home_source_version': Value(string_value=uuid4().hex)}
            if (
                'transcript_segments' in write.update.fields
                and LIST_TRANSCRIPT in write.update.fields
                and write.update.fields[LIST_TRANSCRIPT].string_value
            ):
                values[LIST_SOURCE_VERSION] = values['home_source_version']
            if {'transcript_segments', 'user_corrections'}.intersection(roots):
                values['home_content_invalidated'] = Value(boolean_value='structured' not in roots)
        if values:
            transformed = {t.field_path for t in write.update_transforms}
            if write.update.name and not transformed.intersection(values):
                # Copy; the caller's request, precondition and result slot are
                # preserved. Metadata joins the original source write rather
                # than billing a second update of the same document.
                prepared = Write(write)
                prepared.update.fields.update(values)
                if parts[7] == 'conversations' and LIST_SOURCE_VERSION not in values:
                    for field in (LIST_TRANSCRIPT, LIST_SOURCE_VERSION):
                        prepared.update.fields.pop(field, None)
                        if Write.pb(write).HasField('update_mask') and field not in prepared.update_mask.field_paths:
                            prepared.update_mask.field_paths.append(field)
                if Write.pb(write).HasField('update_mask'):
                    prepared.update_mask.field_paths.extend(
                        key for key in values if key not in prepared.update_mask.field_paths
                    )
                writes[index] = prepared
            else:
                additions.append(_patch('/'.join(parts), values))
        if parts[7] == 'conversations' and not write.delete and '/'.join(parts[5:9]) in known_dirty:
            # The transaction read this conversation and proved its receipt is already dirty (see
            # receipt_known_dirty): rewriting home_dirty=True would bill a write that changes nothing.
            pass
        elif parts[7] != 'episodes':
            # These receipts survive deletion, have no content and are consumed
            # by explicit POST preparation. The authoritative ownership link is
            # preserved even when the source and link are written together.
            additions.append(_patch(f'{owner}/episode_links/{parts[8]}', {'home_dirty': Value(boolean_value=True)}))
    for owner in sorted(owners):
        values = {'ready': Value(boolean_value=False), 'generation': Value(string_value=uuid4().hex)}
        if owner in policy_owners:
            values.update(policy_dirty=Value(boolean_value=True), policy_epoch=Value(string_value=uuid4().hex))
        additions.append(_patch(f'{owner}/episode_links/{CONTROL}', values))
    return [*writes, *additions]


@contextmanager
def _bulk_erasure_scope(request, kwargs):
    writes = (
        (request.get('writes') if isinstance(request, dict) else request.writes)
        if request is not None
        else kwargs.get('writes', ())
    )
    owners = {
        write.delete
        for raw in writes or ()
        if (write := Write(raw)).delete and len(write.delete.split('/')) == 7 and write.delete.split('/')[5] == 'users'
    }
    token = _ERASING_ROOTS.set(_ERASING_ROOTS.get() | owners)
    try:
        yield
    finally:
        _ERASING_ROOTS.reset(token)


def bulk_erasure_scope(fn):
    if inspect.iscoroutinefunction(fn):

        @wraps(fn)
        async def asynchronous(client, request=None, **kwargs):
            with _bulk_erasure_scope(request, kwargs):
                return await fn(client, request=request, **kwargs)

        return asynchronous

    @wraps(fn)
    def synchronous(client, request=None, **kwargs):
        with _bulk_erasure_scope(request, kwargs):
            return fn(client, request=request, **kwargs)

    return synchronous
