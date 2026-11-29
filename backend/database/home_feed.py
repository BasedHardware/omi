"""Side-effect-free compact feed and explicit bounded projection preparation.

Initial coverage walks document IDs, never a guessed created-time window. After
coverage, content-free dirty ownership receipts drive incremental preparation.
A source mutation and coverage invalidation share the existing Commit fence.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
import json
import hashlib

from google.cloud import firestore
from google.cloud.firestore_v1 import FieldFilter
from google.cloud.firestore_v1.types import Write
from config.home import home_step_projection_enabled
from prometheus_client import Counter, Histogram

from database._client import get_firestore_client, run_transactional
from database import conversations
from database.account_deletion_policy import account_deletion_marker_blocks_access
from database.conversation_payload import read_conversation_payload
from utils.conversation_payload import PAYLOAD_FIELD, ConversationProjectionTooLarge, InvalidConversationPayload
from utils.conversations import transcribing_hold
from utils.conversations.fragment_visibility import SETTLING_FIELDS, is_relevance_discarded
from utils.conversations.home_titles import SUMMARY_DEBT_FIELDS, display_title
from database.home_feed_writer import CONTROL, SCHEMA
from database.home_feed_queries import CONVERSATIONS
from utils.encryption import ENCRYPTION_SECRET
from utils.home_feed.projection import stamp, reveal_display, seal_display, utc
from utils.home_feed.paging import decode_cursor, encode_cursor, merge_page
from utils.conversations import home_step

PREPARE_LIMIT = 50
MAX_PREPARE_READS = 400
MAX_PREPARE_BYTES = 2 * 1024 * 1024
# Never read transcripts, photos, member lists or the episode's full content on GET.
FEED_FIELDS = [
    'home_sort_at',
    'home_display',
    'home_display_version',
    'home_projection_schema',
    'home_visible',
    'home_standalone',
    'home_member_count',
    'home_sources',
    'home_status',
    'home_step',
    'record_projection_revision',
    'user_title',
    'home_starred',
    'home_is_locked',
    'home_has_tasks',
    'home_finished_at',
    'home_started_at',
]
CONVERSATION_FIELDS = [
    'v3_derived',
    'recording',
    'home_hidden',
    'id',
    'started_at',
    'created_at',
    'recorded_start',
    'recorded_end',
    'finished_at',
    'status',
    'structured',
    PAYLOAD_FIELD,
    'data_protection_level',
    'user_title',
    'starred',
    'is_locked',
    'discarded',
    'deleted',
    'sync_merged_into',
    'dream_duplicate_of',
    'episode_id',
    'source',
    'has_content',
    'has_photos',
    'sync_relevance',
    'relevance_decision',
    'sync_relevance_user_kept',
    'sync_processing_hold',
    'bridge_pending',
    'record_projection_revision',
    'record_lane_owner',
    'sync_live_target',
    'record_audio_closed',
    'server_batch_audio_closed',
    'record_phase',
    'finalization_status',
    'summary_retryable',
    'record_upload_failed',
    'summary_delivery',
    'summary_backfill_blocked',
    'home_content_invalidated',
    'home_source_version',
    'home_prepared',
    'home_prepared_source_version',
    'home_legacy_source_updated_at',
    'home_compat_owner',
    'sync_bridge_pending',
    'folder_user_set',
    'episode_transcription_pending_at',
    'episode_transcription_deadline_at',
    'server_batch_audio_start',
    'server_batch_audio_end',
    *SETTLING_FIELDS,
    *SUMMARY_DEBT_FIELDS,
    *transcribing_hold.READ_FIELDS,
]
WORK = Counter('omi_home_feed_preparation_documents_total', 'Explicit preparation reads and writes', ['kind'])
FEED_WORK = Counter('omi_home_feed_work_total', 'Compact feed units', ['kind'])
FEED_LATENCY = Histogram('omi_home_feed_seconds', 'Compact feed request latency')
FEED_OUTCOME = Counter('omi_home_feed_requests_total', 'Compact feed request results', ['outcome'])


class PreparationRequired(RuntimeError):
    pass


class AccountUnavailable(RuntimeError):
    pass


class PreparationTooLarge(RuntimeError):
    pass


def _user(client, uid):
    return client.collection('users').document(uid)


def _control(user):
    return user.collection('episode_links').document(CONTROL)


def _eligible_by_metadata(row):
    if (
        not row
        or row.get('recording')
        or row.get('home_hidden')
        or row.get('_home_deleted')
        or is_relevance_discarded(row)
        or row.get('sync_merged_into')
    ):
        return False
    if row.get('v3_derived'):
        # The v3 planner owns Home visibility; failed tiles remain recoverable rows.
        return conversations.is_visible_conversation(row, presentation=True)
    return conversations.is_visible_conversation(row, presentation=True)


def _visible(row):
    return _eligible_by_metadata(row) and (
        bool(row.get('v3_derived')) or home_step.classify(row) not in {home_step.NOISE, home_step.FAILED}
    )


def _revision(snapshot):
    value = getattr(snapshot, 'update_time', None)
    return value.isoformat() if isinstance(value, datetime) else None


def _conversation_projection(uid, row):
    result = stamp(uid, row, 'conversation')
    if not result:
        # Unknown recorded clocks stay unknown and cannot fabricate a sorted
        # recording. Existing legacy APIs remain available for these records.
        raise PreparationRequired('home_feed_unknown_recorded_time')
    result.update(
        home_prepared=True,
        home_prepared_source_version=row.get('home_source_version'),
        home_visible=_visible(row),
        home_standalone=True,
        home_member_count=1,
        home_sources=[str(row['source'])[:64]] if row.get('source') else [],
        home_status=str(row.get('status') or 'completed'),
        home_step=home_step.classify(row),
        home_starred=bool(row.get('starred')),
        home_is_locked=bool(row.get('is_locked')),
        home_finished_at=(
            None if row.get('status') == 'in_progress' else utc(row.get('recorded_end')) or utc(row.get('finished_at'))
        ),
    )
    if not row.get('home_source_version'):
        result['home_legacy_source_updated_at'] = utc(row.get('home_legacy_source_updated_at')) or utc(
            row.get('_home_snapshot_updated_at')
        )
    if row.get('home_content_invalidated'):
        result['home_display'] = seal_display(
            uid, {'schema': SCHEMA, 'title': '', 'emoji': '', 'preview': '', 'summary_available': False}
        )
    return result


def prepare(uid: str, *, firestore_client: Any = None) -> dict[str, Any]:
    """One bounded transaction; only called by explicit authenticated POST.

    At most 50 requested source/receipt candidates, 400 requested document reads
    and 400 derived writes. Stop at a 2 MiB processed-JSON target, allowing a
    final selected document after a 3 MiB pre-read ceiling. Chunk reads
    reserve their document count and encoded payload size within a 4 MiB
    combined allowance. An 8 MiB protobuf guard bounds the staged Commit.
    Unconsumed work remains in content-free dirty receipts.
    """
    client = firestore_client if firestore_client is not None else get_firestore_client()
    user = _user(client, uid)
    control_ref = _control(user)

    @firestore.transactional
    def body(tx):
        counts = {'reads': 0, 'requested': 0, 'bytes': 0}
        hard_bytes = MAX_PREPARE_BYTES + 2 * 1024 * 1024

        def charge(doc, kind):
            counts['reads'] += 1
            counts['bytes'] += len(json.dumps(doc.to_dict() or {}, default=str).encode())
            WORK.labels(kind=kind).inc()
            return doc

        def available(reserve=1):
            return counts['requested'] + reserve <= MAX_PREPARE_READS and counts['bytes'] < hard_bytes - 1024 * 1024

        def reserve_chunks(documents, size):
            if counts['requested'] + documents > MAX_PREPARE_READS or counts['bytes'] + size > hard_bytes:
                raise PreparationTooLarge('home_feed_prepare_payload_budget')
            counts['requested'] += documents
            counts['reads'] += documents
            counts['bytes'] += size
            WORK.labels(kind='requested_read_upper_bound').inc(documents)
            WORK.labels(kind='payload_chunk_read').inc(documents)

        def load_notes(doc, row):
            if (
                PAYLOAD_FIELD not in row
                or 'structured' in row
                or row.get('is_locked')
                or row.get('data_protection_level') == 'private'
                or row.get('home_content_invalidated')
                or not _eligible_by_metadata(row)
            ):
                return True
            try:
                hydrated = read_conversation_payload(
                    client, tx, doc, field_paths=['structured'], reserve_chunks=reserve_chunks
                )
            except PreparationTooLarge:
                return False
            except (InvalidConversationPayload, ConversationProjectionTooLarge) as error:
                raise PreparationRequired('home_feed_payload_unavailable') from error
            if 'structured' in hydrated:
                row['structured'] = hydrated['structured']
            return True

        def get(ref, fields=None, kind='metadata_read'):
            if not available():
                raise PreparationTooLarge('home_feed_prepare_read_budget')
            counts['requested'] += 1
            WORK.labels(kind='requested_read_upper_bound').inc()
            return charge(ref.get(field_paths=fields, transaction=tx), kind)

        def collect(query, kind, requested):
            # Streaming can prefetch the full query limit before early cancel.
            # Reserve that upper bound; consumed snapshots are a separate metric.
            if not available(requested):
                raise PreparationTooLarge('home_feed_prepare_read_budget')
            counts['requested'] += requested
            WORK.labels(kind='requested_read_upper_bound').inc(requested)
            result = []
            for doc in query.stream(transaction=tx):
                result.append(charge(doc, kind))
                if counts['bytes'] >= MAX_PREPARE_BYTES or not available():
                    break
            return result

        deletion = get(client.collection('account_deletions').document(uid), ['wipe_status'])
        if account_deletion_marker_blocks_access(
            marker_exists=deletion.exists, raw_status=(deletion.to_dict() or {}).get('wipe_status')
        ):
            raise AccountUnavailable('home_feed_account_unavailable')
        privacy = get(
            client.collection('batch_pipeline_privacy').document(hashlib.sha256(uid.encode()).hexdigest()),
            ['blocked', 'purging', 'memo_blocked', 'memo_token'],
        )
        if any((privacy.to_dict() or {}).get(field) for field in ('blocked', 'purging', 'memo_blocked')):
            raise AccountUnavailable('home_feed_account_unavailable')
        snapshot = get(control_ref)
        state = snapshot.to_dict() or {}
        phase = state.get('phase', 'conversations')
        ready_members = home_step_projection_enabled()
        policy_changed = state.get('schema') == SCHEMA and state.get('ready_members') != ready_members
        rebuild_all = state.get('rebuild_all', False) or policy_changed
        if state.get('policy_dirty') or policy_changed:
            phase, rebuild_all = 'conversations', True
        cursor = None if state.get('policy_dirty') or policy_changed else state.get('cursor')
        if state.get('schema') != SCHEMA:
            phase, cursor = 'conversations', None
        if phase == 'episodes':
            # Episodes are retired (SCA-5535): an older revision's persisted episodes
            # phase passes straight through to the dirty receipts, reading nothing.
            phase, cursor = 'dirty', None
        pending = []
        scanned_history = phase == 'conversations'
        checked_dirty = False
        if phase == 'conversations':
            collection = user.collection('conversations')
            query = collection.order_by('__name__').limit(PREPARE_LIMIT)
            if cursor:
                query = query.start_after({'__name__': collection.document(cursor)})
            query = query.select(CONVERSATION_FIELDS)
            pending = [(phase, doc) for doc in collect(query, 'source_read', PREPARE_LIMIT)]
            if not pending:
                phase, cursor = 'dirty', None
        if phase == 'dirty' and not scanned_history:
            checked_dirty = True
            links = collect(
                user.collection('episode_links')
                .where(filter=FieldFilter('home_dirty', '==', True))
                .select(['home_dirty'])
                .limit(PREPARE_LIMIT),
                'receipt_read',
                PREPARE_LIMIT,
            )
            pending.extend(('dirty_link', doc) for doc in links)
        rows, source_snapshots, receipt_updates = {}, {}, {}
        processed = []
        for kind, doc in pending:
            raw = doc.to_dict() or {}
            if kind == 'dirty_link':
                if not available(4) or counts['bytes'] >= MAX_PREPARE_BYTES:
                    break
                cid = doc.id
                source = get(user.collection('conversations').document(cid), CONVERSATION_FIELDS, 'source_read')
                if source.exists:
                    row: dict[str, Any] = dict(source.to_dict() or {}, id=cid, _home_force_prepare=True)
                    row['_home_snapshot_updated_at'] = getattr(source, 'update_time', None)
                    row['created_at'] = utc(row.get('created_at')) or getattr(source, 'create_time', None)
                    rows[cid] = row
                    source_snapshots[cid] = source
                receipt_updates[cid] = False
            else:
                row = dict(raw, id=doc.id)
                row['_home_snapshot_updated_at'] = getattr(doc, 'update_time', None)
                row['created_at'] = utc(row.get('created_at')) or getattr(doc, 'create_time', None)
                rows[doc.id] = row
                source_snapshots[doc.id] = doc
            processed.append((kind, doc))
        for cid, row in list(rows.items()):
            if (
                not rebuild_all
                and not row.get('_home_force_prepare')
                and row.get('home_prepared')
                and row.get('home_prepared_source_version') == row.get('home_source_version')
            ):
                rows.pop(cid)
                continue
            if not available(2):
                receipt_updates[cid] = True
                rows.pop(cid)
                continue
            if get(user.collection('deleted_conversations').document(cid), []).exists:
                row['_home_deleted'] = True
            if not load_notes(source_snapshots[cid], row):
                receipt_updates[cid] = True
                rows.pop(cid)
        source_updates = {}
        for cid, row in rows.items():
            source_updates[cid] = _conversation_projection(uid, row)
        writes = len(source_updates) + len(receipt_updates) + 1
        if writes > 400:
            raise PreparationTooLarge('home_feed_prepare_write_budget')
        for cid, projection in source_updates.items():
            tx.update(user.collection('conversations').document(cid), projection)
        for cid, dirty in receipt_updates.items():
            tx.set(user.collection('episode_links').document(cid), {'home_dirty': dirty}, merge=True)
        if phase == 'conversations' and processed:
            cursor = processed[-1][1].id
        ready = checked_dirty and not pending
        tx.set(
            control_ref,
            {
                'schema': SCHEMA,
                'phase': phase,
                'cursor': cursor,
                'ready': ready,
                'ready_members': ready_members,
                'policy_dirty': False,
                'rebuild_all': rebuild_all and not ready,
            },
            merge=True,
        )
        commit_bytes = sum(len(Write.serialize(write)) for write in getattr(tx, '_write_pbs', ()))
        if commit_bytes > 8 * 1024 * 1024:
            raise PreparationTooLarge('home_feed_prepare_commit_budget')
        WORK.labels(kind='commit_bytes').inc(commit_bytes)
        WORK.labels(kind='projection_write').inc(writes)
        WORK.labels(kind='processed_bytes').inc(counts['bytes'])
        return {'ready': ready, 'processed': len(processed), 'has_more': not ready}

    return run_transactional(client, body)


@FEED_LATENCY.time()
def feed(
    uid: str,
    *,
    limit: int = 50,
    cursor: str | None = None,
    firestore_client: Any = None,
):
    client = firestore_client if firestore_client is not None else get_firestore_client()
    user = _user(client, uid)
    deletion = client.collection('account_deletions').document(uid).get()
    if account_deletion_marker_blocks_access(
        marker_exists=deletion.exists, raw_status=(deletion.to_dict() or {}).get('wipe_status')
    ):
        raise AccountUnavailable('home_feed_account_unavailable')
    authority_ref = client.collection('batch_pipeline_privacy').document(hashlib.sha256(uid.encode()).hexdigest())
    authority = authority_ref.get()
    authority_data = authority.to_dict() or {}
    if any(authority_data.get(field) for field in ('blocked', 'purging', 'memo_blocked')):
        raise AccountUnavailable('home_feed_account_unavailable')
    authority_version = _revision(authority)
    state_doc = _control(user).get()
    control = state_doc.to_dict() or {}
    if (
        control.get('schema') != SCHEMA
        or control.get('ready') is not True
        or control.get('ready_members') != home_step_projection_enabled()
    ):
        raise PreparationRequired('home_feed_preparation_required')
    generation = control.get('generation', '')
    # Policy string is part of every issued cursor; the trailing 0 is the retired episodes-admitted flag.
    policy = f'home:{SCHEMA}:0'
    state = decode_cursor(uid, cursor, policy, ENCRYPTION_SECRET)
    # The cursor state still carries the retired 'episode' stream, always done, so issued cursors keep their bytes.
    state['episode']['done'] = True

    def fetch(kind, after, size):
        collection = user.collection('conversations')
        query = CONVERSATIONS.build(collection, {'visible': True, 'standalone': True}, field_filter_factory=FieldFilter)
        query = query.order_by('home_sort_at', direction=firestore.Query.DESCENDING).order_by(
            '__name__', direction=firestore.Query.DESCENDING
        )
        if after:
            query = query.start_after(
                {'home_sort_at': datetime.fromisoformat(after[0]), '__name__': collection.document(after[1])}
            )
        rows = [dict(doc.to_dict() or {}, id=doc.id) for doc in query.select(FEED_FIELDS).limit(size).stream()]
        FEED_WORK.labels(kind='source_documents').inc(len(rows))
        return rows

    def project(kind, row):
        display = reveal_display(uid, row.get('home_display'))
        if display is None or row.get('home_projection_schema') != SCHEMA:
            raise PreparationRequired('home_feed_preparation_required')
        locked = bool(row.get('home_is_locked'))
        title = display.get('title', '')
        if kind == 'conversation' and not conversations.effective_user_title(row.get('user_title')):
            ready_receipt = bool(
                home_step_projection_enabled()
                and row.get('home_step') == home_step.READY
                and row.get('record_projection_revision')
            )
            pending = display.get('notes_pending')
            # Old encrypted cards did not record whether notes live outside the
            # preview. Keep their headline on ready receipt-bearing rows until
            # a normal source write or prepare refreshes the display metadata.
            if pending is True or (pending is not False and not ready_receipt):
                title = display_title(title, display.get('preview', ''), label_recording=ready_receipt)
        return {
            'id': f'{kind}:{row["id"]}',
            'kind': kind,
            'detail_id': row['id'],
            'sort_at': row['home_sort_at'],
            'started_at': row.get('home_started_at'),
            'finished_at': row.get('home_finished_at'),
            'title': '' if locked else title,
            'emoji': '' if locked else display.get('emoji', ''),
            'preview': '' if locked else display.get('preview', ''),
            'status': row.get('home_status') or 'completed',
            'home_step': row.get('home_step'),
            'starred': bool(row.get('home_starred')),
            'is_locked': locked,
            'has_tasks': bool(row.get('home_has_tasks')),
            'member_count': row.get('home_member_count', 1),
            'sources': row.get('home_sources') or [],
            'summary_available': bool(display.get('summary_available')) and not locked,
            'revision': row['home_display_version'],
        }

    items, more, truncated = merge_page(state, fetch, project, limit=limit)
    # Do not publish snapshots crossing an acknowledged privacy/ownership write.
    final_authority = authority_ref.get()
    if any((final_authority.to_dict() or {}).get(field) for field in ('blocked', 'purging', 'memo_blocked')):
        raise AccountUnavailable('home_feed_account_unavailable')
    if _revision(final_authority) != authority_version:
        raise PreparationRequired('home_feed_preparation_required')
    final_deletion = client.collection('account_deletions').document(uid).get()
    if account_deletion_marker_blocks_access(
        marker_exists=final_deletion.exists, raw_status=(final_deletion.to_dict() or {}).get('wipe_status')
    ):
        raise AccountUnavailable('home_feed_account_unavailable')
    fresh = _control(user).get().to_dict() or {}
    if fresh.get('ready') is not True or fresh.get('generation', '') != generation:
        raise PreparationRequired('home_feed_preparation_required')
    FEED_WORK.labels(kind='cards').inc(len(items))
    FEED_WORK.labels(kind='payload_bytes').inc(len(json.dumps(items, default=str).encode()))
    FEED_OUTCOME.labels(outcome='ok').inc()
    return {
        'generation': generation,
        'items': items,
        'next_cursor': encode_cursor(uid, state, policy, ENCRYPTION_SECRET) if more else None,
        'has_more': more,
        'truncated': truncated,
    }
