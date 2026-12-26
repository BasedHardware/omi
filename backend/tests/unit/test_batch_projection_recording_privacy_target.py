"""Recording-policy-denied batch_live_v1 conversations must not block ordinary sync projection."""

from collections import Counter
from copy import deepcopy
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
import logging
from types import SimpleNamespace

import pytest

from config.policy import ProjectionPolicy
from database import _client as _client_db
from database import conversations as conversations_db
from database.batch_pipeline_privacy import BatchPrivacyBlocked, BatchPrivacyReason, assert_batch_write_allowed
from database.batch_pipeline_projection import ProjectionStore
from database.sync_ledger import sync_content_ledger_ref
from tests.unit.fixtures.strict_firestore_transaction import (
    StrictFirestore,
    StrictFirestoreCollection,
    StrictFirestoreDocument,
    StrictFirestoreSnapshot,
)
from tests.unit.test_sync_cross_job_assignment import chunk
from utils.batch_pipeline import audio as batch_audio
from utils.batch_pipeline import context as batch_context
from utils.batch_pipeline import projection as projection_mod
from utils.batch_pipeline.contracts import Priority, ProjectionBinding, WorkItem
from utils.batch_pipeline.projection_privacy import PRIVACY_HELD
from utils.batch_pipeline.scheduler import owner_key
from utils.sync import safety_wal_coverage
from utils.sync.assignment import SyncDiscoveredTargetDenied, assign_in_transaction
from utils.sync.capture import chunk_identity


@pytest.fixture(autouse=True)
def _sync_env(monkeypatch):
    monkeypatch.setenv('OMI_ENV_STAGE', 'local')
    monkeypatch.setenv('SYNC_LINEAGE_LIVE_DEDUPE_ENABLED', 'off')
    monkeypatch.setenv('SYNC_SAFETY_WAL_DEDUPE_ENABLED', 'off')
    monkeypatch.setenv('SYNC_LIVE_OVERLAP_ENABLED', 'true')
    monkeypatch.setenv('SYNC_PROCESSING_HOLD_ENABLED', 'false')
    monkeypatch.setenv('LATE_AUDIO_SYNC_INTAKE_ENABLED', 'false')
    monkeypatch.setenv('CONVERSATION_OCCASION_RELEVANCE_ENABLED', 'false')
    monkeypatch.setenv('CONVERSATION_MERGE_BEFORE_PROCESSING', 'false')
    monkeypatch.setenv('CAPTURE_COVERAGE_MODE', 'off')
    monkeypatch.setenv('BATCH_PIPELINE_PROJECTION_OUTBOX', 'false')


def _batch_live_row(
    cid: str = 'live-record',
    ts: int = 1000,
    *,
    private_cloud_sync_enabled: bool = True,
    uses_custom_stt: bool = False,
    status: str = 'completed',
    sync_live_target: bool = True,
    sync_content_revision: int | None = None,
    record_audio_closed: bool = True,
) -> dict:
    row = chunk(cid, ts, text='Live recording line.')
    row['transcript_segments'][0]['id'] = f'{cid}-seg-0'
    row.update(
        deleted=False,
        created_at=row['started_at'],
        record_lane_owner='batch_live_v1',
        private_cloud_sync_enabled=private_cloud_sync_enabled,
        uses_custom_stt=uses_custom_stt,
        status=status,
        has_content=True,
        capture_evidence={'origin': 'live'},
        sync_live_target=sync_live_target,
        record_audio_closed=record_audio_closed,
        data_protection_level='standard',
    )
    if sync_content_revision is not None:
        row['sync_content_revision'] = sync_content_revision
    return row


def _plain_row(cid: str, ts: int, text: str = 'Plain text.', **extra) -> dict:
    row = dict(
        chunk(cid, ts, text=text),
        deleted=False,
        sync_content_revision=1,
        data_protection_level='standard',
    )
    row['created_at'] = row['started_at']
    row.update(extra)
    return row


def _encode_with_privacy(store: StrictFirestore, transaction, uid: str):
    def encode(planned: dict) -> dict:
        assert_batch_write_allowed(
            store,
            transaction,
            uid,
            conversation_ids=[planned['id'], *(planned.get('sync_merged_from') or [])],
        )
        return deepcopy(planned)

    return encode


def _dotted_get(row: dict, field_path: str):
    cur = row
    for part in field_path.split('.'):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


def _dotted_set(row: dict, field_path: str, value) -> None:
    cur = row
    parts = field_path.split('.')
    for part in parts[:-1]:
        cur = cur.setdefault(part, {})
    cur[parts[-1]] = value


def _matches_filter(row: dict, field_path: str, op: str, expected) -> bool:
    val = _dotted_get(row, field_path)
    if op == '!=':
        return val != expected
    if val is None:
        return False
    if op == '==':
        return val == expected
    if op == 'in':
        return val in expected
    if op == '>=':
        return val >= expected
    if op == '>':
        return val > expected
    if op == '<=':
        return val <= expected
    if op == '<':
        return val < expected
    raise AssertionError(f'Unsupported test filter op: {op}')


class _CountingDocument(StrictFirestoreDocument):
    def collection(self, name: str):
        return _CountingCollection(self._database, (*self.path, name))

    def get(self, transaction=None, *, field_paths=None, timeout=None, retry=None):
        self._database.read_counts[self.path] += 1
        return super().get(transaction=transaction, field_paths=field_paths, timeout=timeout, retry=retry)


class _ConversationQuery:
    def __init__(self, database, path: tuple[str, ...]):
        self._database = database
        self._path = path
        self._filters: list[tuple[str, str, object]] = []
        self._order_field: str | None = None
        self._order_desc: bool = False
        self._fields: tuple[str, ...] | None = None
        self._limit: int | None = None

    def _clone(self):
        q = _ConversationQuery(self._database, self._path)
        q._filters = list(self._filters)
        q._order_field = self._order_field
        q._order_desc = self._order_desc
        q._fields = self._fields
        q._limit = self._limit
        return q

    def where(self, *args, filter=None):
        assert not args and filter is not None
        q = self._clone()
        q._filters.append((filter.field_path, filter.op_string, filter.value))
        return q

    def order_by(self, field: str, direction=None):
        q = self._clone()
        q._order_field = field
        q._order_desc = str(direction).endswith('DESCENDING')
        return q

    def select(self, fields):
        q = self._clone()
        q._fields = tuple(fields)
        return q

    def limit(self, count: int):
        q = self._clone()
        q._limit = count
        return q

    def stream(self, transaction=None, timeout=None):
        if transaction is not None:
            transaction._assert_read_allowed()
        matched = [
            (path, value)
            for path, value in sorted(self._database.rows.items())
            if path[:-1] == self._path
            and all(_matches_filter(value, field, op, expected) for field, op, expected in self._filters)
        ]
        if self._order_field:
            matched = [item for item in matched if _dotted_get(item[1], self._order_field) is not None]
            matched.sort(key=lambda item: _dotted_get(item[1], self._order_field), reverse=self._order_desc)
        if self._limit is not None:
            matched = matched[: self._limit]
        self._database.query_streams.append((self._path, len(matched)))
        snapshots = []
        for path, value in matched:
            if self._fields is not None:
                data: dict = {}
                for field in self._fields:
                    selected = _dotted_get(value, field)
                    if selected is not None:
                        _dotted_set(data, field, deepcopy(selected))
            else:
                data = value
            snap = StrictFirestoreSnapshot(data)
            snap.reference = _CountingDocument(self._database, path)
            snapshots.append(snap)
        return iter(snapshots)


class _CountingCollection(StrictFirestoreCollection):
    def document(self, name: str):
        return _CountingDocument(self._database, (*self._path, name))

    def where(self, *args, filter=None):
        if args or filter is None:
            return super().where(*args, filter=filter)
        if self._path[-1] in {'conversations', 'recording_sessions'}:
            return _ConversationQuery(self._database, self._path).where(filter=filter)
        return super().where(filter=filter)

    def stream(self, *args, **kwargs):
        if self._path[-1] == 'photos':
            return iter(())
        return super().stream(*args, **kwargs)


class QueryCapableStrictFirestore(StrictFirestore):
    def __init__(self):
        super().__init__()
        self.read_counts: Counter[tuple[str, ...]] = Counter()
        self.query_streams: list[tuple[tuple[str, ...], int]] = []

    def collection(self, name: str):
        return _CountingCollection(self, (name,))


def _assign(
    store: StrictFirestore,
    incoming: dict,
    *,
    uid: str = 'u',
    target_id: str | None = None,
    candidate_id: str | None = None,
    live_candidate_ids: tuple[str, ...] = (),
    exclude_recording_denied: bool = True,
):
    transaction = store.transaction()
    return assign_in_transaction(
        transaction,
        store.collection('users').document(uid),
        incoming,
        target_id=target_id,
        candidate_id=candidate_id,
        live_candidate_ids=live_candidate_ids,
        decode=deepcopy,
        encode=_encode_with_privacy(store, transaction, uid),
        invalidate=lambda payload: None,
        exclude_recording_denied=exclude_recording_denied,
    )


# ---------------------------------------------------------------------------
# 1. Candidate selection: eligible_merge_target / get_closest_conversation_to_timestamps
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ('row_overrides', 'user_sync_enabled', 'expected'),
    [
        ({'record_lane_owner': 'batch_live_v1', 'private_cloud_sync_enabled': True}, None, True),
        ({'record_lane_owner': 'batch_live_v1', 'private_cloud_sync_enabled': False}, None, True),
        ({'record_lane_owner': 'batch_live_v1', 'private_cloud_sync_enabled': True}, False, False),
        ({'record_lane_owner': 'batch_live_v1', 'private_cloud_sync_enabled': False}, True, False),
        ({'record_lane_owner': 'batch_live_v1'}, True, False),
        (
            {'record_lane_owner': 'batch_live_v1', 'private_cloud_sync_enabled': True, 'uses_custom_stt': True},
            True,
            False,
        ),
        ({'record_lane_owner': 'batch_live_v1', 'private_cloud_sync_enabled': True}, True, True),
        ({'private_cloud_sync_enabled': False}, False, True),
    ],
)
def test_eligible_merge_target_respects_recording_policy(row_overrides, user_sync_enabled, expected):
    row = {'id': 'c1', 'deleted': False, **row_overrides}
    assert conversations_db.eligible_merge_target(row, user_sync_enabled=user_sync_enabled) is expected


def test_get_closest_conversation_default_vs_fenced_and_lazy_user_reads(monkeypatch):
    base = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)
    denied_live = {
        'id': 'denied-live',
        'started_at': base,
        'finished_at': base + timedelta(seconds=30),
        'created_at': base,
        'deleted': False,
        'record_lane_owner': 'batch_live_v1',
        'private_cloud_sync_enabled': True,
    }
    plain = {
        'id': 'plain-neighbor',
        'started_at': base + timedelta(seconds=60),
        'finished_at': base + timedelta(seconds=90),
        'created_at': base + timedelta(seconds=60),
        'deleted': False,
    }

    monkeypatch.setattr(conversations_db, 'prepare_conversation_for_read', lambda data, uid: data)
    monkeypatch.setattr(conversations_db, 'get_conversation_photos', lambda uid, cid: [])

    def run_lookup(*, convs, exclude_recording_denied=None):
        db = QueryCapableStrictFirestore()
        db.rows[('users', 'u')] = {'private_cloud_sync_enabled': False}
        for row in convs:
            db.rows[('users', 'u', 'conversations', row['id'])] = deepcopy(row)
        monkeypatch.setattr(conversations_db, 'db', db)
        if exclude_recording_denied is None:
            result = conversations_db.get_closest_fenced_conversation_to_timestamps(
                'u', int(base.timestamp()), int(base.timestamp()) + 30
            )
        else:
            result = conversations_db.get_closest_conversation_to_timestamps(
                'u',
                int(base.timestamp()),
                int(base.timestamp()) + 30,
                exclude_recording_denied=exclude_recording_denied,
            )
        return result, db.read_counts[('users', 'u')]

    # Default (non-fenced callers): keeps closer batch_live_v1 and performs zero user reads.
    unfiltered, user_reads = run_lookup(convs=[denied_live, plain], exclude_recording_denied=False)
    assert unfiltered is not None and unfiltered['id'] == 'denied-live'
    assert user_reads == 0

    # Fenced projector lookup: skips denied batch_live_v1, returns plain neighbor, reads user once.
    chosen, user_reads = run_lookup(convs=[denied_live, plain], exclude_recording_denied=None)
    assert chosen is not None and chosen['id'] == 'plain-neighbor'
    assert user_reads == 1

    # Only denied batch_live_v1 neighbor under fenced lookup -> None.
    only_denied, _ = run_lookup(convs=[denied_live], exclude_recording_denied=True)
    assert only_denied is None

    # No batch_live_v1 neighbor under fenced lookup -> zero reads on users/{uid}.
    chosen_plain, user_reads = run_lookup(convs=[plain], exclude_recording_denied=True)
    assert chosen_plain is not None and chosen_plain['id'] == 'plain-neighbor'
    assert user_reads == 0

    # Wrapped positional stubs of get_closest_conversation_to_timestamps still work seamlessly.
    seen_calls = []
    monkeypatch.setattr(
        conversations_db,
        'get_closest_conversation_to_timestamps',
        lambda uid, start, end: seen_calls.append((uid, start, end)) or {'id': 'stubbed'},
    )
    assert conversations_db.get_closest_fenced_conversation_to_timestamps('u', 100, 120) == {'id': 'stubbed'}
    assert seen_calls == [('u', 100, 120)]


# ---------------------------------------------------------------------------
# 2. Transactional assignment: live overlap, donor absorption, bridge_pending,
#    sync_merged_from ancestry, explicit target, record_origin, own anchor
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ('user_doc', 'live_kwargs'),
    [
        (
            {'data_protection_level': 'standard', 'private_cloud_sync_enabled': False},
            {'private_cloud_sync_enabled': True},
        ),
        (
            {'data_protection_level': 'standard', 'private_cloud_sync_enabled': True},
            {'private_cloud_sync_enabled': True, 'uses_custom_stt': True},
        ),
        (
            {'data_protection_level': 'standard', 'private_cloud_sync_enabled': True},
            {'private_cloud_sync_enabled': False},
        ),
    ],
)
def test_ordinary_sync_skips_denied_batch_live_overlap_and_leaves_it_untouched(user_doc, live_kwargs):
    store = StrictFirestore()
    store.rows[('users', 'u')] = dict(user_doc)
    denied = _batch_live_row('denied-live', 1000, **live_kwargs)
    store.rows[('users', 'u', 'conversations', 'denied-live')] = deepcopy(denied)
    before = deepcopy(store.rows[('users', 'u', 'conversations', 'denied-live')])

    incoming = dict(chunk('sync-wal', 1000, text='Offline wearable speech.'), data_protection_level='standard')
    result, created, survivors = _assign(
        store, incoming, candidate_id='denied-live', live_candidate_ids=('denied-live',)
    )

    assert created is True
    assert result['id'] == 'sync-wal'
    assert result.get('record_lane_owner') != 'batch_live_v1'
    assert len(survivors) == 1
    assert 'denied-live' not in result['sync_merged_from']
    assert store.rows[('users', 'u', 'conversations', 'denied-live')] == before


def test_ordinary_sync_merges_into_allowed_plain_neighbor_skipping_denied_batch_live():
    store = StrictFirestore()
    store.rows[('users', 'u')] = {'data_protection_level': 'standard', 'private_cloud_sync_enabled': False}
    denied = _batch_live_row('denied-live', 1000, private_cloud_sync_enabled=True)
    plain = dict(
        chunk('plain-neighbor', 970, text='Existing plain sync line.'),
        sync_content_revision=1,
        data_protection_level='standard',
    )
    store.rows[('users', 'u', 'conversations', 'denied-live')] = deepcopy(denied)
    store.rows[('users', 'u', 'conversations', 'plain-neighbor')] = deepcopy(plain)
    denied_before = deepcopy(store.rows[('users', 'u', 'conversations', 'denied-live')])

    # Fully contained inside denied-live (1000..1009.5) so batch_target_contains is True
    # and live_overlap would adopt denied-live without recording-policy filtering.
    incoming = dict(chunk('sync-wal', 1000, text='New wearable line.'), data_protection_level='standard')
    result, created, survivors = _assign(
        store,
        incoming,
        candidate_id='plain-neighbor',
        live_candidate_ids=('denied-live',),
    )

    assert created is False
    assert result['id'] == 'plain-neighbor'
    assert len(survivors) == 1
    assert 'denied-live' not in result['sync_merged_from']
    assert store.rows[('users', 'u', 'conversations', 'denied-live')] == denied_before


def test_donor_overlap_scan_never_absorbs_auto_mergeable_denied_batch_live_row(caplog):
    store = StrictFirestore()
    store.rows[('users', 'u')] = {'data_protection_level': 'standard', 'private_cloud_sync_enabled': False}
    # Even if a batch_live_v1 row carries sync_content_revision and sync_live_target=False
    # (so auto_mergeable(raw) is True) and sits in the temporal assignment index,
    # assign_in_transaction must skip it in the donor scan before planning/encode.
    denied_donor = _batch_live_row(
        'denied-donor',
        1000,
        private_cloud_sync_enabled=True,
        sync_live_target=False,
        sync_content_revision=2,
    )
    store.rows[('users', 'u', 'conversations', 'denied-donor')] = deepcopy(denied_donor)
    store.rows[('users', 'u', 'sync_assignment', 'recent')] = {
        'entries': [
            {
                'id': 'denied-donor',
                'started_at': denied_donor['started_at'],
                'finished_at': denied_donor['finished_at'],
                'source': 'omi',
                'client_device_id': 'pendant',
                'is_locked': False,
            }
        ]
    }
    before = deepcopy(store.rows[('users', 'u', 'conversations', 'denied-donor')])

    incoming = dict(chunk('sync-wal', 1020, text='Later offline speech.'), data_protection_level='standard')
    with caplog.at_level(logging.WARNING):
        result, created, survivors = _assign(store, incoming, candidate_id='denied-donor')

    assert created is True
    assert result['id'] == 'sync-wal'
    assert len(survivors) == 1
    assert 'denied-donor' not in result['sync_merged_from']
    assert 'to=privacy_replan' not in caplog.text
    assert store.rows[('users', 'u', 'conversations', 'denied-donor')] == before


def test_in_progress_denied_batch_live_row_never_sets_sync_bridge_pending():
    store = StrictFirestore()
    store.rows[('users', 'u')] = {'data_protection_level': 'standard', 'private_cloud_sync_enabled': False}
    open_denied = _batch_live_row(
        'open-denied-live',
        1000,
        private_cloud_sync_enabled=True,
        status='in_progress',
        record_audio_closed=False,
    )
    store.rows[('users', 'u', 'conversations', 'open-denied-live')] = deepcopy(open_denied)
    before = deepcopy(store.rows[('users', 'u', 'conversations', 'open-denied-live')])

    incoming = dict(chunk('sync-wal', 1002, text='Concurrent offline speech.'), data_protection_level='standard')
    result, created, _ = _assign(store, incoming, live_candidate_ids=('open-denied-live',))

    assert created is True
    assert result['id'] == 'sync-wal'
    assert 'sync_bridge_pending' not in result
    assert store.rows[('users', 'u', 'conversations', 'open-denied-live')] == before


@pytest.mark.parametrize('second_refusal', [False, True])
def test_sync_merged_from_denied_batch_live_donor_replans_without_mutating_existing_rows(second_refusal):
    store = StrictFirestore()
    store.rows[('users', 'u')] = {'data_protection_level': 'standard', 'private_cloud_sync_enabled': False}
    denied_donor = _batch_live_row('denied-ancestor', 900, private_cloud_sync_enabled=True)
    store.rows[('users', 'u', 'conversations', 'denied-ancestor')] = deepcopy(denied_donor)
    plain = dict(
        chunk('plain-with-denied-donor', 1000, text='Earlier plain line.'),
        sync_content_revision=1,
        sync_merged_from=['denied-ancestor'],
        data_protection_level='standard',
    )
    store.rows[('users', 'u', 'conversations', 'plain-with-denied-donor')] = deepcopy(plain)
    store.rows[('users', 'u', 'sync_assignment', 'recent')] = {
        'entries': [
            {
                'id': 'plain-with-denied-donor',
                'started_at': plain['started_at'],
                'finished_at': plain['finished_at'],
                'source': 'omi',
                'client_device_id': 'pendant',
                'is_locked': False,
            }
        ]
    }
    if second_refusal:
        second_denied = _batch_live_row('denied-ancestor-2', 910, private_cloud_sync_enabled=True)
        store.rows[('users', 'u', 'conversations', 'denied-ancestor-2')] = deepcopy(second_denied)
        second_plain = dict(
            chunk('second-plain', 1010, text='Second plain line.'),
            sync_content_revision=1,
            sync_merged_from=['denied-ancestor-2'],
            data_protection_level='standard',
        )
        store.rows[('users', 'u', 'conversations', 'second-plain')] = deepcopy(second_plain)
    before = deepcopy(store.rows)

    incoming = dict(chunk('sync-wal', 1020, text='Fresh offline speech.'), data_protection_level='standard')
    result, created, survivors = _assign(
        store,
        incoming,
        candidate_id='second-plain' if second_refusal else 'plain-with-denied-donor',
    )

    assert created is True and len(survivors) == 1
    assert result['id'] not in {'plain-with-denied-donor', 'second-plain', 'denied-ancestor', 'denied-ancestor-2'}
    assert result['sync_merged_from'] == []
    assert (
        store.rows[('users', 'u', 'conversations', 'denied-ancestor')]
        == before[('users', 'u', 'conversations', 'denied-ancestor')]
    )
    assert (
        store.rows[('users', 'u', 'conversations', 'plain-with-denied-donor')]
        == before[('users', 'u', 'conversations', 'plain-with-denied-donor')]
    )


def test_discovered_target_race_drops_denied_batch_live_row_inside_transaction():
    # Row-level denial on a discovered target must abort for clean re-planning without user reads.
    store_row = QueryCapableStrictFirestore()
    store_row.rows[('users', 'u')] = {'data_protection_level': 'standard', 'private_cloud_sync_enabled': True}
    row_denied = _batch_live_row('discovered-row-denied', 1000, private_cloud_sync_enabled=False)
    store_row.rows[('users', 'u', 'conversations', 'discovered-row-denied')] = deepcopy(row_denied)
    before_row = deepcopy(store_row.rows)

    incoming_row = dict(
        chunk('sync-wal', 1000, text='Offline speech racing row sync toggle.'),
        data_protection_level='standard',
        _sync_discovered_target=True,
    )
    with pytest.raises(SyncDiscoveredTargetDenied):
        _assign(store_row, incoming_row, target_id='discovered-row-denied')
    assert store_row.rows == before_row
    assert store_row.read_counts[('users', 'u')] == 0

    # Account-level denial discovered during validate_plan must also raise SyncDiscoveredTargetDenied.
    store_acct = QueryCapableStrictFirestore()
    store_acct.rows[('users', 'u')] = {'data_protection_level': 'standard', 'private_cloud_sync_enabled': False}
    acct_denied = _batch_live_row('discovered-live', 1000, private_cloud_sync_enabled=True)
    store_acct.rows[('users', 'u', 'conversations', 'discovered-live')] = deepcopy(acct_denied)
    before_acct = deepcopy(store_acct.rows)

    incoming_acct = dict(
        chunk('sync-wal', 1000, text='Offline speech racing account sync toggle.'),
        data_protection_level='standard',
        _sync_discovered_target=True,
    )
    with pytest.raises(SyncDiscoveredTargetDenied):
        _assign(store_acct, incoming_acct, target_id='discovered-live')
    assert store_acct.rows == before_acct


@pytest.mark.parametrize('ancestor_reason', ['recording_denied', 'deleted'])
def test_replan_plain_own_anchor_redirected_to_denied_ancestor_isolates_without_overwriting_tombstone(
    ancestor_reason,
):
    store = StrictFirestore()
    store.rows[('users', 'u')] = {'data_protection_level': 'standard', 'private_cloud_sync_enabled': False}
    if ancestor_reason == 'recording_denied':
        ancestor = _batch_live_row('denied-ancestor', 900, private_cloud_sync_enabled=True)
    else:
        ancestor = {'id': 'denied-ancestor', 'deleted': True}
    plain_parent = dict(
        chunk('plain-parent', 950, text='Merged earlier speech.'),
        sync_content_revision=1,
        data_protection_level='standard',
        sync_merged_from=['denied-ancestor'],
    )
    redirect_tombstone = {'id': 'sync-wal', 'deleted': True, 'sync_merged_into': 'plain-parent'}
    store.rows[('users', 'u', 'conversations', 'denied-ancestor')] = deepcopy(ancestor)
    store.rows[('users', 'u', 'conversations', 'plain-parent')] = deepcopy(plain_parent)
    store.rows[('users', 'u', 'conversations', 'sync-wal')] = deepcopy(redirect_tombstone)
    before = deepcopy(store.rows)

    incoming = dict(chunk('sync-wal', 1000, text='Retry of redirected unit.'), data_protection_level='standard')
    result, created, survivors = _assign(store, incoming)

    assert created is True
    assert len(survivors) == 1
    assert result['id'] not in {'sync-wal', 'plain-parent', 'denied-ancestor'}
    assert (
        store.rows[('users', 'u', 'conversations', 'sync-wal')] == before[('users', 'u', 'conversations', 'sync-wal')]
    )
    assert (
        store.rows[('users', 'u', 'conversations', 'plain-parent')]
        == before[('users', 'u', 'conversations', 'plain-parent')]
    )
    assert (
        store.rows[('users', 'u', 'conversations', 'denied-ancestor')]
        == before[('users', 'u', 'conversations', 'denied-ancestor')]
    )


def test_replan_plain_own_anchor_with_denied_ancestor_isolates_instead_of_freezing():
    store = StrictFirestore()
    store.rows[('users', 'u')] = {'data_protection_level': 'standard', 'private_cloud_sync_enabled': False}
    denied = _batch_live_row('denied-ancestor', 900, private_cloud_sync_enabled=True)
    plain_own = dict(
        chunk('sync-wal', 1000, text='Existing plain own row.'),
        sync_content_revision=1,
        data_protection_level='standard',
        sync_merged_from=['denied-ancestor'],
    )
    store.rows[('users', 'u', 'conversations', 'denied-ancestor')] = deepcopy(denied)
    store.rows[('users', 'u', 'conversations', 'sync-wal')] = deepcopy(plain_own)
    before = deepcopy(store.rows)

    incoming = dict(chunk('sync-wal', 1000, text='Follow-up retry text.'), data_protection_level='standard')
    result, created, survivors = _assign(store, incoming)

    assert created is True
    assert len(survivors) == 1
    assert result['id'] not in {'sync-wal', 'denied-ancestor'}
    assert (
        store.rows[('users', 'u', 'conversations', 'sync-wal')] == before[('users', 'u', 'conversations', 'sync-wal')]
    )
    assert (
        store.rows[('users', 'u', 'conversations', 'denied-ancestor')]
        == before[('users', 'u', 'conversations', 'denied-ancestor')]
    )


def test_stamp_gap_replan_preserves_privacy_excluded_and_handles_denied_ancestor(caplog):
    # Half A: overlapping donor carrier-a is excluded during initial privacy_plan, then stamp gap
    # refuses stamp-plain and reroutes to plain-after; privacy_excluded must keep carrier-a excluded
    # so carrier-a is never re-planned or re-hit with a second privacy_replan fallback.
    store_a = StrictFirestore()
    store_a.rows[('users', 'u')] = {'data_protection_level': 'standard', 'private_cloud_sync_enabled': False}
    denied = _batch_live_row('denied-ancestor', 900, private_cloud_sync_enabled=True)
    stamp_plain = dict(
        chunk('stamp-plain', 0, text='Stamped earlier speech.'),
        data_protection_level='standard',
    )
    carrier_a = dict(
        chunk('carrier-a', 1000, text='Overlapping plain donor.'),
        data_protection_level='standard',
        sync_content_revision=1,
        sync_merged_from=['denied-ancestor'],
    )
    plain_after = dict(
        chunk('plain-after', 1020, text='Allowed plain neighbor.'),
        data_protection_level='standard',
        sync_content_revision=1,
    )
    store_a.rows[('users', 'u', 'conversations', 'denied-ancestor')] = deepcopy(denied)
    store_a.rows[('users', 'u', 'conversations', 'stamp-plain')] = deepcopy(stamp_plain)
    store_a.rows[('users', 'u', 'conversations', 'carrier-a')] = deepcopy(carrier_a)
    store_a.rows[('users', 'u', 'conversations', 'plain-after')] = deepcopy(plain_after)
    store_a.rows[('users', 'u', 'sync_assignment', 'recent')] = {
        'entries': [
            {
                'id': 'carrier-a',
                'started_at': carrier_a['started_at'],
                'finished_at': carrier_a['finished_at'],
                'source': 'omi',
                'client_device_id': 'pendant',
                'is_locked': False,
            }
        ]
    }
    before_a = deepcopy(store_a.rows)

    incoming_a = dict(
        chunk('sync-wal', 1000, text='Speech after long clock gap.'),
        data_protection_level='standard',
        _sync_lineage_binding='stamp_fallback',
    )
    with caplog.at_level(logging.WARNING):
        result_a, created_a, _ = _assign(
            store_a,
            incoming_a,
            target_id='stamp-plain',
            candidate_id='plain-after',
            live_candidate_ids=('stamp-plain',),
        )
    assert created_a is False
    assert result_a['id'] == 'plain-after'
    assert caplog.text.count('to=privacy_replan') == 1
    for cid in ('stamp-plain', 'carrier-a', 'denied-ancestor'):
        assert store_a.rows[('users', 'u', 'conversations', cid)] == before_a[('users', 'u', 'conversations', cid)]

    # Half B: stamp-plain carries manual_speaker_assignments so it wins receipt_owner on the initial pass
    # and skips carrier-b (which also carries manual_speaker_assignments and a denied ancestor); stamp-gap
    # then excludes stamp-plain and discovers carrier-b for the first time during reroute, where
    # privacy_plan handles the refusal without crashing.
    store_b = StrictFirestore()
    store_b.rows[('users', 'u')] = {'data_protection_level': 'standard', 'private_cloud_sync_enabled': True}
    row_denied_ancestor = _batch_live_row('denied-ancestor-2', 910, private_cloud_sync_enabled=False)
    stamp_receipt = dict(
        chunk('stamp-receipt', 0, text='Stamped earlier speech.'),
        data_protection_level='standard',
        manual_speaker_assignments={'SPEAKER_00': 'person-a'},
    )
    carrier_b = dict(
        chunk('carrier-b', 1020, text='Nearby plain receipt candidate.'),
        data_protection_level='standard',
        sync_content_revision=1,
        manual_speaker_assignments={'SPEAKER_00': 'person-b'},
        sync_merged_from=['denied-ancestor-2'],
    )
    store_b.rows[('users', 'u', 'conversations', 'denied-ancestor-2')] = deepcopy(row_denied_ancestor)
    store_b.rows[('users', 'u', 'conversations', 'stamp-receipt')] = deepcopy(stamp_receipt)
    store_b.rows[('users', 'u', 'conversations', 'carrier-b')] = deepcopy(carrier_b)
    before_b = deepcopy(store_b.rows)
    incoming_b = dict(
        chunk('sync-wal', 1000, text='Speech after long clock gap.'),
        data_protection_level='standard',
        _sync_lineage_binding='stamp_fallback',
    )
    result_b, created_b, _ = _assign(
        store_b,
        incoming_b,
        target_id='stamp-receipt',
        candidate_id='carrier-b',
        live_candidate_ids=('stamp-receipt',),
    )
    assert created_b is True
    assert result_b['id'] not in {'stamp-receipt', 'carrier-b', 'denied-ancestor-2'}
    assert (
        store_b.rows[('users', 'u', 'conversations', 'denied-ancestor-2')]
        == before_b[('users', 'u', 'conversations', 'denied-ancestor-2')]
    )
    assert (
        store_b.rows[('users', 'u', 'conversations', 'carrier-b')]
        == before_b[('users', 'u', 'conversations', 'carrier-b')]
    )


def test_explicit_target_and_record_origin_still_fail_privacy_fence():
    store = StrictFirestore()
    store.rows[('users', 'u')] = {'data_protection_level': 'standard', 'private_cloud_sync_enabled': False}
    denied = _batch_live_row('explicit-live', 1000, private_cloud_sync_enabled=True)
    store.rows[('users', 'u', 'conversations', 'explicit-live')] = deepcopy(denied)
    before = deepcopy(store.rows)

    # Explicit target_id (no _sync_discovered_target) must refuse and write nothing.
    incoming = dict(chunk('sync-wal', 1000, text='Explicit target speech.'), data_protection_level='standard')
    with pytest.raises(BatchPrivacyBlocked) as exc:
        _assign(store, incoming, target_id='explicit-live')
    assert exc.value.reason == BatchPrivacyReason.RECORDING_PRIVACY_CHANGED
    assert exc.value.conversation_id == 'explicit-live'
    assert store.rows == before

    # record_origin (_batch_replace_live) must also refuse and write nothing.
    record_incoming = dict(
        chunk('explicit-live', 1000, text='Native record replacement.'),
        data_protection_level='standard',
        _batch_replace_live={'start': 1000.0, 'end': 1010.0, 'whole_native_record': True},
    )
    record_incoming['transcript_segments'][0]['id'] = 'rec-seg-0'
    with pytest.raises(BatchPrivacyBlocked) as rec_exc:
        _assign(store, record_incoming, target_id='explicit-live')
    assert rec_exc.value.reason == BatchPrivacyReason.RECORDING_PRIVACY_CHANGED
    assert store.rows == before


def test_denied_own_retry_anchor_never_overwrites_as_new_row():
    store = StrictFirestore()
    store.rows[('users', 'u')] = {'data_protection_level': 'standard', 'private_cloud_sync_enabled': False}
    denied_own = _batch_live_row(
        'sync-wal', 1000, private_cloud_sync_enabled=True, sync_live_target=False, sync_content_revision=1
    )
    store.rows[('users', 'u', 'conversations', 'sync-wal')] = deepcopy(denied_own)
    before = deepcopy(store.rows)

    incoming = dict(chunk('sync-wal', 1000, text='Retry of denied row.'), data_protection_level='standard')
    with pytest.raises(BatchPrivacyBlocked) as exc:
        _assign(store, incoming)
    assert exc.value.reason == BatchPrivacyReason.RECORDING_PRIVACY_CHANGED
    assert store.rows == before


def test_journal_level_recording_privacy_blocked_without_conversation_id_fails_closed():
    store = StrictFirestore()
    store.rows[('users', 'u')] = {'data_protection_level': 'standard', 'private_cloud_sync_enabled': True}
    before = deepcopy(store.rows)

    def encode_journal_revoked(planned):
        raise BatchPrivacyBlocked('recording_privacy_changed')

    with pytest.raises(BatchPrivacyBlocked) as exc:
        assign_in_transaction(
            store.transaction(),
            store.collection('users').document('u'),
            dict(chunk('sync-wal', 1000, text='Journal unit.'), data_protection_level='standard'),
            decode=deepcopy,
            encode=encode_journal_revoked,
            invalidate=lambda payload: None,
            exclude_recording_denied=True,
        )
    assert exc.value.reason == BatchPrivacyReason.RECORDING_PRIVACY_CHANGED
    assert exc.value.conversation_id is None
    assert store.rows == before


def test_non_fenced_callers_preserve_base_candidate_and_coverage_behavior(monkeypatch):
    # Legacy/non-fenced callers (exclude_recording_denied=False, the default) must keep exact base behavior
    # so cap-hold recovery, late audio, and safety WAL coverage do not lose coverage proof or duplicate rows.
    store = QueryCapableStrictFirestore()
    store.rows[('users', 'u')] = {'data_protection_level': 'standard', 'private_cloud_sync_enabled': False}
    denied = _batch_live_row(
        'denied-live', 1000, private_cloud_sync_enabled=True, sync_live_target=False, sync_content_revision=2
    )
    store.rows[('users', 'u', 'conversations', 'denied-live')] = deepcopy(denied)

    incoming = dict(chunk('sync-wal', 1025, text='Legacy caller recovery line.'), data_protection_level='standard')
    tx = store.transaction()
    result, created, survivors = assign_in_transaction(
        tx,
        store.collection('users').document('u'),
        incoming,
        candidate_id='denied-live',
        decode=deepcopy,
        encode=deepcopy,
        invalidate=lambda p: None,
    )
    assert created is False
    assert result['id'] == 'denied-live'
    assert len(survivors) <= 1
    assert any('Legacy caller recovery line.' in seg.get('text', '') for seg in result['transcript_segments'])

    # Default get_closest_conversation_to_timestamps (used by safety_wal_coverage, late_audio,
    # and legacy_segment_core) stays unfiltered so cap-hold recovery and coverage proof keep working.
    monkeypatch.setattr(conversations_db, 'db', store)
    monkeypatch.setattr(conversations_db, 'prepare_conversation_for_read', lambda data, uid: data)
    monkeypatch.setattr(conversations_db, 'get_conversation_photos', lambda uid, cid: [])
    store.read_counts.clear()
    target = conversations_db.get_closest_conversation_to_timestamps('u', 1000.0, 1010.0)
    assert target is not None and target['id'] == 'denied-live'
    assert store.read_counts[('users', 'u')] == 0

    # Discovered plain row with exclude_recording_denied=True skips denied-live, whereas default keeps it.
    assert conversations_db.get_closest_fenced_conversation_to_timestamps('u', 1000.0, 1010.0) is None
    assert callable(safety_wal_coverage.apply_safety_wal_coverage)


# ---------------------------------------------------------------------------
# 3. Real End-to-End Projector -> resolve_context -> assign_sync_conversation
# ---------------------------------------------------------------------------


def _seed_e2e_projector_case(
    monkeypatch,
    *,
    uid: str = 'synthetic-owner',
    duration_seconds: float = 10.0,
    private_cloud_sync_enabled: bool = False,
    user_sync_enabled: bool = False,
    record_origin: bool = False,
    native_record: bool = False,
    require_lineage_fence: bool = False,
    requires_compute_admission: bool = True,
    binding_target_id: str | None = None,
    recording_session_target: tuple[str, str] | None = None,
    extra_conversations: dict[str, dict] | None = None,
):
    client = QueryCapableStrictFirestore()
    client.rows[('users', uid)] = {
        'data_protection_level': 'standard',
        'private_cloud_sync_enabled': user_sync_enabled,
    }
    for cid, row in (extra_conversations or {}).items():
        client.rows[('users', uid, 'conversations', cid)] = deepcopy(row)
    raw_store = SimpleNamespace(client=client, namespace='bp_test')
    store = ProjectionStore(raw_store)
    binding = ProjectionBinding(
        owner_id=uid,
        job_id='job-1',
        content_id='content-1',
        segment_ids=('seg-1',),
        source='omi',
        client_device_id='pendant',
        private_cloud_sync_enabled=private_cloud_sync_enabled,
        data_protection_level='standard',
        target_conversation_id=binding_target_id,
        record_origin=record_origin,
        native_record=native_record,
    )
    policy = ProjectionPolicy(require_live_target=True)
    result_meta = {'outcome': 'success', 'result_uri': 'gs://synthetic/seg-1'}
    item = WorkItem(
        segment_id='seg-1',
        owner_id=uid,
        capture_at=1000.0,
        audio_uri='gs://synthetic/audio-1',
        duration_seconds=duration_seconds,
        priority=Priority.FRESH,
        conversation_id=binding_target_id or ('denied-live' if record_origin else 'seg-1-anchor'),
        privacy_generation=0,
        requires_compute_admission=requires_compute_admission,
    )
    audio_context: dict = {
        'owner_id': uid,
        'job_id': binding.job_id,
        'content_id': binding.content_id,
        'segment_id': item.segment_id,
        'capture_at': item.capture_at,
        'source': binding.source,
        'should_lock': binding.is_locked,
        'client_device_id': binding.client_device_id,
        'client_platform': binding.client_platform,
        'conversation_id': binding.target_conversation_id,
        'filenames': ['seg-1.wav'],
    }
    if recording_session_target is not None:
        session_id, target_cid = recording_session_target
        if ('users', uid, 'conversations', target_cid) in client.rows:
            conv_row = client.rows[('users', uid, 'conversations', target_cid)]
            ext = dict(conv_row.get('external_data') or {})
            ext.setdefault('recording_session_id', session_id)
            ext.setdefault('recording_origin_id', session_id)
            conv_row['external_data'] = ext
        audio_context.update(
            {
                'recording_session_id': session_id,
                'audio_start_seconds': 1000.0,
                'audio_end_seconds': 1009.5,
            }
        )
    if require_lineage_fence:
        monkeypatch.setenv('SYNC_LINEAGE_LIVE_DEDUPE_ENABLED', 'true')
        monkeypatch.setenv('SYNC_LINEAGE_RESOLVE_ENABLED', 'true')
        audio_context['capture_evidence_claims'] = {
            'seg-1.wav': {
                'capture_root': '11111111-1111-1111-1111-111111111111',
                'clock_epoch': 1,
                'source_frame_start': 0,
                'frame_count': 160000,
                'rate_hz': 16000,
                'codec': 'pcm16',
                'channel': 'mono',
            }
        }

    # Route conversations_db & _client_db Firestore operations directly through QueryCapableStrictFirestore without
    # stubbing resolve_context, get_closest_fenced_conversation_to_timestamps, or assign_sync_conversation.
    monkeypatch.setattr(_client_db, 'db', client)
    monkeypatch.setattr(_client_db, '_firestore_client', client)
    monkeypatch.setattr(conversations_db, 'db', client)
    monkeypatch.setattr(conversations_db, 'prepare_conversation_for_read', lambda data, _uid: data)
    monkeypatch.setattr(conversations_db, 'get_conversation_photos', lambda _uid, cid: [])
    monkeypatch.setattr(conversations_db, 'index_sync_assignment', lambda *args, **kwargs: None)
    monkeypatch.setattr(conversations_db, 'stop_quiet_check_for_conversation', lambda *args, **kwargs: None)
    monkeypatch.setattr(batch_audio, 'read_context', lambda raw: dict(audio_context))
    store.ref('owners', owner_key(uid)).create({'projection_watermark': None})
    store.ref('jobs', 'seg-1').create(
        {
            **item.to_dict(),
            'projection_binding': asdict(binding),
            'policy_parts': {'projection': policy.to_dict()},
            'result': result_meta,
            'state': 'committed',
        }
    )
    store.ref('results', 'seg-1').create(
        {
            'protocol_version': 1,
            'segment_id': 'seg-1',
            'owner_key': owner_key(uid),
            'capture_at': 1000.0,
            'committed_at': 1000.0,
            'previous_segment_id': None,
            'projection_state': 'pending',
            'result': result_meta,
        }
    )
    sync_content_ledger_ref(client, uid, binding.content_id).create(
        {
            'dispatch_protocol': 'batch_v1',
            'status': 'processing',
            'job_id': binding.job_id,
            'batch_pipeline': {
                'protocol_version': 1,
                'namespace': store.store.namespace,
                'segment_ids': list(binding.segment_ids),
            },
        }
    )
    payload = {
        'audio_seconds': 10.0,
        'speech_seconds': 4.0,
        'speech_spans': [{'start': 0.0, 'end': 4.0}],
        'language': 'en',
        'diarization': {'turns': [{'start': 0.0, 'end': 4.0, 'speaker': 'SPEAKER_00'}], 'speakers': {}},
        'words': [
            {'word': 'Hello', 'timestamp': [0.0, 1.0], 'speaker': 'SPEAKER_00'},
            {'word': 'world', 'timestamp': [1.0, 2.0], 'speaker': 'SPEAKER_00'},
            {'word': 'today', 'timestamp': [2.0, 4.0], 'speaker': 'SPEAKER_00'},
        ],
    }
    projector = projection_mod.Projector(
        raw_store,
        load_result=lambda work_item, uri: deepcopy(payload),
        publish=lambda b, res: None,
        clock=lambda: 2000.0,
        fetch_audio=lambda work_item: b'wav',
        require_lineage_fence=require_lineage_fence,
    )
    job = store.ref('jobs', 'seg-1').get().to_dict()
    entry = store.ref('results', 'seg-1').get().to_dict()
    return client, store, projector, job, entry, binding


@pytest.mark.parametrize(
    ('user_sync_enabled', 'live_kwargs'),
    [
        (False, {'private_cloud_sync_enabled': True}),
        (True, {'private_cloud_sync_enabled': False}),
        (True, {'private_cloud_sync_enabled': True, 'uses_custom_stt': True}),
    ],
)
def test_e2e_ordinary_sync_discovers_denied_batch_live_session_and_falls_back_cleanly(
    monkeypatch, user_sync_enabled, live_kwargs
):
    denied = _batch_live_row('denied-live', 1000, **live_kwargs)
    client, store, projector, job, entry, binding = _seed_e2e_projector_case(
        monkeypatch,
        user_sync_enabled=user_sync_enabled,
        recording_session_target=('rec-sess-1', 'denied-live'),
        extra_conversations={'denied-live': denied},
    )
    before_denied = deepcopy(client.rows[('users', binding.owner_id, 'conversations', 'denied-live')])

    outcome = projector._persist_read('seg-1', job, entry, binding, claimed=True)

    assert outcome is not PRIVACY_HELD
    saved_entry = store.ref('results', 'seg-1').get().to_dict()
    assert saved_entry['projection_state'] == 'persisted'
    assert not saved_entry.get('projection_privacy_refusal')
    assert saved_entry['projection']['conversation_id'] != 'denied-live'
    assert store.projection_watermark(owner_key(binding.owner_id)) == 'seg-1'
    assert client.rows[('users', binding.owner_id, 'conversations', 'denied-live')] == before_denied


def test_e2e_ordinary_sync_without_compute_admission_skips_denied_live_overlap(monkeypatch):
    denied = _batch_live_row('denied-live', 1000, private_cloud_sync_enabled=True)
    client, store, projector, job, entry, binding = _seed_e2e_projector_case(
        monkeypatch,
        user_sync_enabled=False,
        requires_compute_admission=False,
        extra_conversations={'denied-live': denied},
    )
    before_denied = deepcopy(client.rows[('users', binding.owner_id, 'conversations', 'denied-live')])

    outcome = projector._persist_read('seg-1', job, entry, binding, claimed=True)

    assert outcome is not PRIVACY_HELD
    saved_entry = store.ref('results', 'seg-1').get().to_dict()
    assert saved_entry['projection_state'] == 'persisted'
    assert saved_entry['projection']['conversation_id'] != 'denied-live'
    assert store.projection_watermark(owner_key(binding.owner_id)) == 'seg-1'
    assert client.rows[('users', binding.owner_id, 'conversations', 'denied-live')] == before_denied


def test_e2e_ordinary_sync_falls_back_to_plain_neighbor_and_plain_discovery_adds_zero_extra_reads(monkeypatch):
    denied = _batch_live_row('denied-live', 1000, private_cloud_sync_enabled=True)
    plain = _plain_row('plain-neighbor', 1040, text='Existing plain text.')
    client, store, projector, job, entry, binding = _seed_e2e_projector_case(
        monkeypatch,
        user_sync_enabled=False,
        recording_session_target=('rec-sess-1', 'denied-live'),
        extra_conversations={'denied-live': denied, 'plain-neighbor': plain},
    )
    before_denied = deepcopy(client.rows[('users', binding.owner_id, 'conversations', 'denied-live')])

    outcome = projector._persist_read('seg-1', job, entry, binding, claimed=True)

    assert outcome is not PRIVACY_HELD
    saved_entry = store.ref('results', 'seg-1').get().to_dict()
    assert saved_entry['projection_state'] == 'persisted'
    assert saved_entry['projection']['conversation_id'] == 'plain-neighbor'
    assert store.projection_watermark(owner_key(binding.owner_id)) == 'seg-1'
    assert client.rows[('users', binding.owner_id, 'conversations', 'denied-live')] == before_denied

    # Discovered plain target: zero pre-tx target reads and zero extra users/{uid} reads.
    plain_only = _plain_row('plain-discovered', 1000, text='Plain session target.')
    client_plain, _, projector_plain, job_p, entry_p, binding_p = _seed_e2e_projector_case(
        monkeypatch,
        user_sync_enabled=True,
        recording_session_target=('rec-sess-plain', 'plain-discovered'),
        extra_conversations={'plain-discovered': plain_only},
    )
    client_plain.read_counts.clear()
    assert projector_plain._persist_read('seg-1', job_p, entry_p, binding_p, claimed=True) is not PRIVACY_HELD

    client_explicit, _, projector_explicit, job_e, entry_e, binding_e = _seed_e2e_projector_case(
        monkeypatch,
        user_sync_enabled=True,
        binding_target_id='plain-discovered',
        extra_conversations={'plain-discovered': deepcopy(plain_only)},
    )
    client_explicit.read_counts.clear()
    assert projector_explicit._persist_read('seg-1', job_e, entry_e, binding_e, claimed=True) is not PRIVACY_HELD

    uid = binding_p.owner_id
    conv_reads_plain = sum(v for k, v in client_plain.read_counts.items() if k[:3] == ('users', uid, 'conversations'))
    conv_reads_explicit = sum(
        v for k, v in client_explicit.read_counts.items() if k[:3] == ('users', uid, 'conversations')
    )
    assert conv_reads_plain == conv_reads_explicit
    assert client_plain.read_counts[('users', uid)] == client_explicit.read_counts[('users', uid)]


def test_e2e_keeps_plain_binding_target_when_recording_session_is_denied(monkeypatch):
    denied = _batch_live_row('denied-live', 1000, private_cloud_sync_enabled=True)
    plain = _plain_row('plain-stamped', 1000, text='Plain stamped row.')
    client, store, projector, job, entry, binding = _seed_e2e_projector_case(
        monkeypatch,
        user_sync_enabled=False,
        binding_target_id='plain-stamped',
        recording_session_target=('rec-sess-1', 'denied-live'),
        extra_conversations={'denied-live': denied, 'plain-stamped': plain},
    )
    before_denied = deepcopy(client.rows[('users', binding.owner_id, 'conversations', 'denied-live')])

    outcome = projector._persist_read('seg-1', job, entry, binding, claimed=True)

    assert outcome is not PRIVACY_HELD
    saved_entry = store.ref('results', 'seg-1').get().to_dict()
    assert saved_entry['projection_state'] == 'persisted'
    assert saved_entry['projection']['conversation_id'] == 'plain-stamped'
    assert client.rows[('users', binding.owner_id, 'conversations', 'denied-live')] == before_denied


def test_e2e_redirected_own_anchor_and_plain_own_anchor_with_denied_ancestor_isolate_cleanly(monkeypatch):
    uid = 'synthetic-owner'
    anchor_id = chunk_identity(uid, 'omi', 'pendant', False, 1000.0)
    denied = _batch_live_row('denied-ancestor', 900, private_cloud_sync_enabled=True)
    plain_parent = _plain_row(
        'plain-parent',
        950,
        text='Parent holding denied ancestor.',
        sync_merged_from=['denied-ancestor'],
    )
    redirect = {'id': anchor_id, 'deleted': True, 'sync_merged_into': 'plain-parent'}

    client, store, projector, job, entry, binding = _seed_e2e_projector_case(
        monkeypatch,
        user_sync_enabled=False,
        extra_conversations={'denied-ancestor': denied, 'plain-parent': plain_parent, anchor_id: redirect},
    )
    before_tombstone = deepcopy(client.rows[('users', uid, 'conversations', anchor_id)])
    before_denied = deepcopy(client.rows[('users', uid, 'conversations', 'denied-ancestor')])

    outcome = projector._persist_read('seg-1', job, entry, binding, claimed=True)

    assert outcome is not PRIVACY_HELD
    saved_entry = store.ref('results', 'seg-1').get().to_dict()
    assert saved_entry['projection_state'] == 'persisted'
    isolated_cid = saved_entry['projection']['conversation_id']
    assert isolated_cid not in {anchor_id, 'plain-parent', 'denied-ancestor'}
    assert client.rows[('users', uid, 'conversations', anchor_id)] == before_tombstone
    assert client.rows[('users', uid, 'conversations', 'denied-ancestor')] == before_denied


def test_e2e_ordinary_sync_skips_closer_denied_row_for_plain_neighbor_directly(monkeypatch, caplog):
    denied = _batch_live_row('denied-live', 1000, private_cloud_sync_enabled=True)
    plain = _plain_row('plain-neighbor', 1060, text='Further plain neighbor.')
    client, store, projector, job, entry, binding = _seed_e2e_projector_case(
        monkeypatch,
        user_sync_enabled=False,
        extra_conversations={'denied-live': denied, 'plain-neighbor': plain},
    )
    before_denied = deepcopy(client.rows[('users', binding.owner_id, 'conversations', 'denied-live')])

    with caplog.at_level(logging.WARNING):
        outcome = projector._persist_read('seg-1', job, entry, binding, claimed=True)

    assert outcome is not PRIVACY_HELD
    saved_entry = store.ref('results', 'seg-1').get().to_dict()
    assert saved_entry['projection_state'] == 'persisted'
    assert saved_entry['projection']['conversation_id'] == 'plain-neighbor'
    assert 'to=privacy_replan' not in caplog.text
    assert client.rows[('users', binding.owner_id, 'conversations', 'denied-live')] == before_denied


@pytest.mark.parametrize(
    ('record_origin', 'native_record', 'require_lineage_fence', 'binding_target_id', 'session_target', 'expect_hold'),
    [
        (True, True, False, None, ('rec-sess-1', 'denied-live'), True),
        (False, True, False, None, ('rec-sess-1', 'denied-live'), False),
        (False, False, True, None, ('rec-sess-1', 'denied-live'), False),
        (False, False, False, 'denied-live', None, True),
        (False, False, False, 'redirect-to-denied', None, True),
    ],
)
def test_e2e_record_origin_native_record_lineage_fence_and_explicit_denied_target_fail_closed(
    monkeypatch,
    record_origin,
    native_record,
    require_lineage_fence,
    binding_target_id,
    session_target,
    expect_hold,
):
    denied = _batch_live_row('denied-live', 1000, private_cloud_sync_enabled=True)
    extra = {'denied-live': denied}
    if binding_target_id == 'redirect-to-denied':
        extra['redirect-to-denied'] = {'id': 'redirect-to-denied', 'deleted': True, 'sync_merged_into': 'denied-live'}

    client, store, projector, job, entry, binding = _seed_e2e_projector_case(
        monkeypatch,
        user_sync_enabled=False,
        record_origin=record_origin,
        native_record=native_record,
        require_lineage_fence=require_lineage_fence,
        binding_target_id=binding_target_id,
        recording_session_target=session_target,
        extra_conversations=extra,
    )
    before_denied = deepcopy(client.rows[('users', binding.owner_id, 'conversations', 'denied-live')])

    if expect_hold:
        outcome = projector._persist_read('seg-1', job, entry, binding, claimed=True)
        assert outcome is PRIVACY_HELD
        saved_entry = store.ref('results', 'seg-1').get().to_dict()
        assert saved_entry['projection_state'] == 'quarantine_held'
        assert saved_entry['projection_privacy_refusal']['reason'] == 'recording_privacy_changed'
        assert store.projection_watermark(owner_key(binding.owner_id)) == 'seg-1'
    else:
        with pytest.raises(BatchPrivacyBlocked) as exc:
            projector._persist_read('seg-1', job, entry, binding, claimed=True)
        assert exc.value.reason == BatchPrivacyReason.RECORDING_PRIVACY_CHANGED
        assert exc.value.conversation_id == 'denied-live'
    assert client.rows[('users', binding.owner_id, 'conversations', 'denied-live')] == before_denied


def test_resolve_part_context_never_marks_record_origin_as_discovered_target(monkeypatch):
    _, _, projector, _, _, binding = _seed_e2e_projector_case(
        monkeypatch,
        user_sync_enabled=False,
        record_origin=True,
        native_record=False,
    )
    work_item = WorkItem(
        segment_id='seg-1',
        owner_id=binding.owner_id,
        capture_at=1000.0,
        audio_uri='gs://synthetic/audio-1',
        duration_seconds=10.0,
        priority=Priority.FRESH,
        conversation_id='denied-live',
        privacy_generation=0,
        requires_compute_admission=True,
    )
    monkeypatch.setattr(
        batch_context,
        'resolve_context',
        lambda *args, **kwargs: batch_context.ResolvedContext('denied-live', binding_reason='bound'),
    )
    resolved, discovered = projector._resolve_part_context(work_item, work_item, binding, {}, ProjectionPolicy())
    assert resolved.target_id == 'denied-live'
    assert discovered is False


def test_e2e_discovered_redirected_plain_carrier_and_explicit_plain_target_replan_safely(monkeypatch):
    # Discovered target resolves to a plain carrier (carrying a denied ancestor via sync_merged_from);
    # must fall back cleanly and never mutate the denied row or carrier.
    denied = _batch_live_row('denied-ancestor', 900, private_cloud_sync_enabled=True)
    plain_carrier = dict(
        chunk('plain-carrier', 1000, text='Carrier with denied ancestor.'),
        sync_content_revision=1,
        data_protection_level='standard',
        sync_merged_from=['denied-ancestor'],
    )

    client, store, projector, job, entry, binding = _seed_e2e_projector_case(
        monkeypatch,
        user_sync_enabled=False,
        recording_session_target=('rec-sess-1', 'plain-carrier'),
        extra_conversations={
            'denied-ancestor': denied,
            'plain-carrier': plain_carrier,
        },
    )
    before_denied = deepcopy(client.rows[('users', binding.owner_id, 'conversations', 'denied-ancestor')])
    before_carrier = deepcopy(client.rows[('users', binding.owner_id, 'conversations', 'plain-carrier')])

    assert projector._persist_read('seg-1', job, entry, binding, claimed=True) is not PRIVACY_HELD
    saved_entry = store.ref('results', 'seg-1').get().to_dict()
    assert saved_entry['projection_state'] == 'persisted'
    assert saved_entry['projection']['conversation_id'] not in {'denied-ancestor', 'plain-carrier'}
    assert client.rows[('users', binding.owner_id, 'conversations', 'denied-ancestor')] == before_denied
    assert client.rows[('users', binding.owner_id, 'conversations', 'plain-carrier')] == before_carrier

    # Explicit plain target carrying a denied ancestor also replans safely around {denied-ancestor, plain-carrier}
    # without touching the denied row or freezing.
    client_exp, store_exp, projector_exp, job_e, entry_e, binding_e = _seed_e2e_projector_case(
        monkeypatch,
        user_sync_enabled=False,
        binding_target_id='plain-carrier',
        extra_conversations={'denied-ancestor': deepcopy(denied), 'plain-carrier': deepcopy(plain_carrier)},
    )
    before_denied_exp = deepcopy(client_exp.rows[('users', binding_e.owner_id, 'conversations', 'denied-ancestor')])
    assert projector_exp._persist_read('seg-1', job_e, entry_e, binding_e, claimed=True) is not PRIVACY_HELD
    assert store_exp.ref('results', 'seg-1').get().to_dict()['projection']['conversation_id'] != 'plain-carrier'
    assert client_exp.rows[('users', binding_e.owner_id, 'conversations', 'denied-ancestor')] == before_denied_exp


def test_assign_sync_conversation_retry_strips_discovered_flags_for_live_overlap_and_denied_ancestor(monkeypatch):
    uid = 'u'

    def _wire_client(client: QueryCapableStrictFirestore) -> None:
        monkeypatch.setattr(_client_db, 'db', client)
        monkeypatch.setattr(_client_db, '_firestore_client', client)
        monkeypatch.setattr(conversations_db, 'db', client)
        monkeypatch.setattr(conversations_db, 'prepare_conversation_for_read', lambda data, _uid: data)
        monkeypatch.setattr(conversations_db, 'get_conversation_photos', lambda _uid, cid: [])
        monkeypatch.setattr(conversations_db, 'index_sync_assignment', lambda *args, **kwargs: None)
        monkeypatch.setattr(conversations_db, 'stop_quiet_check_for_conversation', lambda *args, **kwargs: None)

    def _validate(client: QueryCapableStrictFirestore):
        def _check(transaction, planned):
            assert_batch_write_allowed(
                client,
                transaction,
                uid,
                conversation_ids=[planned['id'], *(planned.get('sync_merged_from') or [])],
            )

        return _check

    # Case A: discovered target is denied, and the unbound retry's live_overlap discovery returns a
    # plain sync_live_target carrier whose sync_merged_from includes a denied batch_live_v1 ancestor.
    # Because _sync_discovered_target was stripped before the retry, assign_sync_conversation must
    # not raise a second uncaught SyncDiscoveredTargetDenied; it replans cleanly around both rows.
    client_a = QueryCapableStrictFirestore()
    client_a.rows[('users', uid)] = {'data_protection_level': 'standard', 'private_cloud_sync_enabled': False}
    denied_discovered = _batch_live_row('denied-discovered', 1000, private_cloud_sync_enabled=True)
    denied_ancestor = _batch_live_row('denied-ancestor', 900, private_cloud_sync_enabled=True)
    live_carrier = _plain_row(
        'live-overlap-carrier',
        1000,
        text='Live carrier with denied ancestor.',
        client_device_id='pendant',
        status='completed',
        has_content=True,
        sync_live_target=True,
        sync_merged_from=['denied-ancestor'],
    )
    client_a.rows[('users', uid, 'conversations', 'denied-discovered')] = deepcopy(denied_discovered)
    client_a.rows[('users', uid, 'conversations', 'denied-ancestor')] = deepcopy(denied_ancestor)
    client_a.rows[('users', uid, 'conversations', 'live-overlap-carrier')] = deepcopy(live_carrier)
    _wire_client(client_a)
    monkeypatch.setattr(
        conversations_db,
        'find_sync_live_overlap_candidates',
        lambda _user_ref, _incoming: ['live-overlap-carrier'],
    )
    before_a = deepcopy(client_a.rows)
    incoming_a = dict(
        chunk('sync-retry-a', 1000, text='Speech after discovered target denied.'),
        client_device_id='pendant',
        data_protection_level='standard',
        _sync_discovered_target=True,
        _sync_lineage_binding='stamp_fallback',
        _batch_require_live_target=True,
    )
    conv_a, created_a, _ = conversations_db.assign_sync_conversation(
        uid,
        incoming_a,
        target_id='denied-discovered',
        firestore_client=client_a,
        validate_plan=_validate(client_a),
        exclude_recording_denied=True,
    )
    assert created_a is True
    assert conv_a['id'] not in {'denied-discovered', 'denied-ancestor', 'live-overlap-carrier'}
    assert (
        client_a.rows[('users', uid, 'conversations', 'denied-discovered')]
        == before_a[('users', uid, 'conversations', 'denied-discovered')]
    )
    assert (
        client_a.rows[('users', uid, 'conversations', 'denied-ancestor')]
        == before_a[('users', uid, 'conversations', 'denied-ancestor')]
    )
    assert (
        client_a.rows[('users', uid, 'conversations', 'live-overlap-carrier')]
        == before_a[('users', uid, 'conversations', 'live-overlap-carrier')]
    )

    # Case B: stale _sync_lineage_binding='stamp_fallback' from the dropped discovered target must
    # not leak onto an eligible live_overlap target adopted on the retry (even across a >300s span).
    client_b = QueryCapableStrictFirestore()
    client_b.rows[('users', uid)] = {'data_protection_level': 'standard', 'private_cloud_sync_enabled': False}
    denied_discovered_b = deepcopy(denied_discovered)
    denied_discovered_b['finished_at'] = denied_discovered_b['started_at'] + timedelta(seconds=500)
    client_b.rows[('users', uid, 'conversations', 'denied-discovered')] = denied_discovered_b
    live_clean = _plain_row(
        'live-overlap-clean',
        1000,
        text='Clean live overlap.',
        client_device_id='pendant',
        status='completed',
        has_content=True,
        sync_live_target=True,
    )
    client_b.rows[('users', uid, 'conversations', 'live-overlap-clean')] = deepcopy(live_clean)
    _wire_client(client_b)
    monkeypatch.setattr(
        conversations_db,
        'find_sync_live_overlap_candidates',
        lambda _user_ref, _incoming: ['live-overlap-clean'],
    )
    incoming_b = dict(
        chunk('sync-retry-b', 1005, text='Long speech overlapping clean live row.'),
        client_device_id='pendant',
        data_protection_level='standard',
        _sync_discovered_target=True,
        _sync_lineage_binding='stamp_fallback',
        _batch_require_live_target=True,
    )
    incoming_b['finished_at'] = incoming_b['started_at'] + timedelta(seconds=400)
    incoming_b['transcript_segments'][0]['end'] = 400.0
    conv_b, created_b, _ = conversations_db.assign_sync_conversation(
        uid,
        incoming_b,
        target_id='denied-discovered',
        firestore_client=client_b,
        validate_plan=_validate(client_b),
        exclude_recording_denied=True,
    )
    assert created_b is False
    assert conv_b['id'] == 'live-overlap-clean'


def test_get_closest_fenced_skips_user_doc_read_for_ineligible_batch_live_neighbors(monkeypatch):
    uid = 'u'
    client = QueryCapableStrictFirestore()
    client.rows[('users', uid)] = {'data_protection_level': 'standard', 'private_cloud_sync_enabled': False}
    deleted_live = dict(_batch_live_row('deleted-live', 1000, private_cloud_sync_enabled=True), deleted=True)
    v3_live = dict(_batch_live_row('v3-live', 1005, private_cloud_sync_enabled=True), v3_derived=True)
    plain = _plain_row('plain-neighbor', 1040, text='Eligible plain neighbor.')
    client.rows[('users', uid, 'conversations', 'deleted-live')] = deleted_live
    client.rows[('users', uid, 'conversations', 'v3-live')] = v3_live
    client.rows[('users', uid, 'conversations', 'plain-neighbor')] = plain
    monkeypatch.setattr(_client_db, 'db', client)
    monkeypatch.setattr(_client_db, '_firestore_client', client)
    monkeypatch.setattr(conversations_db, 'db', client)

    client.read_counts.clear()
    closest = conversations_db.get_closest_fenced_conversation_to_timestamps(uid, 1000, 1010)
    assert closest is not None
    assert closest['id'] == 'plain-neighbor'
    assert client.read_counts[('users', uid)] == 0
