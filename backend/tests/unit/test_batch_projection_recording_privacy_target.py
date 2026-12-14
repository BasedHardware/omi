"""Recording-policy-denied batch_live_v1 conversations must not block ordinary sync projection."""

from copy import deepcopy
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from config.policy import ProjectionPolicy
from database import conversations as conversations_db
from database.batch_pipeline_privacy import BatchPrivacyBlocked, BatchPrivacyReason, assert_batch_write_allowed
from database.batch_pipeline_projection import ProjectionStore
from database.sync_ledger import sync_content_ledger_ref
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from tests.unit.test_sync_cross_job_assignment import chunk
from utils.batch_pipeline import context as batch_context
from utils.batch_pipeline import projection as projection_mod
from utils.batch_pipeline.contracts import Priority, ProjectionBinding, WorkItem
from utils.batch_pipeline.projection_privacy import PRIVACY_HELD
from utils.batch_pipeline.scheduler import owner_key
from utils.sync.assignment import assign_in_transaction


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


def _assign(
    store: StrictFirestore,
    incoming: dict,
    *,
    uid: str = 'u',
    target_id: str | None = None,
    candidate_id: str | None = None,
    live_candidate_ids: tuple[str, ...] = (),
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
    )


# ---------------------------------------------------------------------------
# 1. Candidate selection: eligible_merge_target / get_closest_conversation_to_timestamps
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ('row_overrides', 'user_sync_enabled', 'expected'),
    [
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


def test_get_closest_conversation_skips_denied_batch_live_and_picks_plain_neighbor(monkeypatch):
    base = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)
    denied_live = {
        'id': 'denied-live',
        'started_at': base,
        'finished_at': base + timedelta(seconds=30),
        'deleted': False,
        'record_lane_owner': 'batch_live_v1',
        'private_cloud_sync_enabled': True,
    }
    plain = {
        'id': 'plain-neighbor',
        'started_at': base + timedelta(seconds=60),
        'finished_at': base + timedelta(seconds=90),
        'deleted': False,
    }

    user_reads = []

    class FakeDoc:
        def __init__(self, data):
            self._data = data

        def to_dict(self):
            return deepcopy(self._data)

    class FakeQuery:
        def __init__(self, rows):
            self._rows = rows

        def where(self, *args, **kwargs):
            return self

        def order_by(self, *args, **kwargs):
            return self

        def stream(self):
            return [FakeDoc(r) for r in self._rows]

    class FakeCollection:
        def __init__(self, rows):
            self._rows = rows

        def where(self, *args, **kwargs):
            return FakeQuery(self._rows)

        def document(self, cid):
            return SimpleNamespace(collection=lambda name: SimpleNamespace(stream=lambda: []))

    class FakeUserRef:
        def __init__(self, user_data, convs):
            self._user_data = user_data
            self._convs = convs

        def collection(self, name):
            assert name == 'conversations'
            return FakeCollection(self._convs)

        def get(self):
            user_reads.append(True)
            return FakeDoc(self._user_data)

    class FakeDB:
        def __init__(self, user_data, convs):
            self._user_ref = FakeUserRef(user_data, convs)

        def collection(self, name):
            assert name == 'users'
            return SimpleNamespace(document=lambda uid: self._user_ref)

    monkeypatch.setattr(conversations_db, 'prepare_conversation_for_read', lambda data, uid: data)
    monkeypatch.setattr(conversations_db, 'get_conversation_photos', lambda uid, cid: [])

    # Account private_cloud_sync_enabled=False: skip closer denied batch_live_v1, return plain neighbor.
    monkeypatch.setattr(conversations_db, 'db', FakeDB({'private_cloud_sync_enabled': False}, [denied_live, plain]))
    chosen = conversations_db.get_closest_conversation_to_timestamps(
        'u', int(base.timestamp()), int(base.timestamp()) + 30
    )
    assert chosen is not None and chosen['id'] == 'plain-neighbor'
    assert len(user_reads) == 1

    # Only denied batch_live_v1 neighbor -> returns None.
    monkeypatch.setattr(conversations_db, 'db', FakeDB({'private_cloud_sync_enabled': False}, [denied_live]))
    assert (
        conversations_db.get_closest_conversation_to_timestamps('u', int(base.timestamp()), int(base.timestamp()) + 30)
        is None
    )

    # No batch_live_v1 neighbor -> zero reads on users/{uid}.
    user_reads.clear()
    monkeypatch.setattr(conversations_db, 'db', FakeDB({'private_cloud_sync_enabled': False}, [plain]))
    chosen_plain = conversations_db.get_closest_conversation_to_timestamps(
        'u', int(base.timestamp()), int(base.timestamp()) + 30
    )
    assert chosen_plain is not None and chosen_plain['id'] == 'plain-neighbor'
    assert user_reads == []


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


def test_donor_overlap_scan_never_absorbs_auto_mergeable_denied_batch_live_row():
    store = StrictFirestore()
    store.rows[('users', 'u')] = {'data_protection_level': 'standard', 'private_cloud_sync_enabled': False}
    # Even if a batch_live_v1 row carries sync_content_revision and sync_live_target=False
    # (so auto_mergeable(raw) is True) and sits in the temporal assignment index,
    # assign_in_transaction must never pick or absorb it.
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
    result, created, survivors = _assign(store, incoming, candidate_id='denied-donor')

    assert created is True
    assert result['id'] == 'sync-wal'
    assert len(survivors) == 1
    assert 'denied-donor' not in result['sync_merged_from']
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
    store = StrictFirestore()
    store.rows[('users', 'u')] = {'data_protection_level': 'standard', 'private_cloud_sync_enabled': False}
    denied = _batch_live_row('discovered-live', 1000, private_cloud_sync_enabled=True)
    store.rows[('users', 'u', 'conversations', 'discovered-live')] = deepcopy(denied)
    before = deepcopy(store.rows[('users', 'u', 'conversations', 'discovered-live')])

    incoming = dict(
        chunk('sync-wal', 1000, text='Offline speech racing sync toggle.'),
        data_protection_level='standard',
        _sync_discovered_target=True,
    )
    result, created, survivors = _assign(store, incoming, target_id='discovered-live')

    assert created is True
    assert result['id'] == 'sync-wal'
    assert len(survivors) == 1
    assert store.rows[('users', 'u', 'conversations', 'discovered-live')] == before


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
        )
    assert exc.value.reason == BatchPrivacyReason.RECORDING_PRIVACY_CHANGED
    assert exc.value.conversation_id is None
    assert store.rows == before


# ---------------------------------------------------------------------------
# 3. End-to-end Projector + settle_refusals + ProjectionSession
# ---------------------------------------------------------------------------


def _seed_projector_case(
    monkeypatch,
    *,
    user_sync_enabled: bool = False,
    record_origin: bool = False,
    native_record: bool = False,
    binding_target_id: str | None = None,
    requires_compute_admission: bool = True,
    resolved_target_id: str | None = None,
    closest_candidate: dict | None = None,
    live_candidates: tuple[str, ...] = (),
    extra_conversations: dict[str, dict] | None = None,
):
    uid = 'synthetic-owner'
    client = StrictFirestore()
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
        private_cloud_sync_enabled=False,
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
        duration_seconds=10.0,
        priority=Priority.FRESH,
        conversation_id=binding_target_id or 'seg-1-anchor',
        privacy_generation=0,
        requires_compute_admission=requires_compute_admission,
    )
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
        'diarization': {
            'turns': [{'start': 0.0, 'end': 4.0, 'speaker': 'SPEAKER_00'}],
            'speakers': {},
        },
        'words': [
            {'word': 'Hello', 'timestamp': [0.0, 1.0], 'speaker': 'SPEAKER_00'},
            {'word': 'world', 'timestamp': [1.0, 2.0], 'speaker': 'SPEAKER_00'},
            {'word': 'today', 'timestamp': [2.0, 4.0], 'speaker': 'SPEAKER_00'},
        ],
    }

    def fake_assign_sync(
        owner_id,
        incoming,
        *,
        target_id=None,
        candidate_id=None,
        firestore_client=None,
        before_assign=None,
        validate_plan=None,
        after_assign=None,
        **kwargs,
    ):
        tx = client.transaction()
        if before_assign is not None:
            before_assign(tx)

        def encode(planned):
            if validate_plan is not None:
                validate_plan(tx, planned)
            return deepcopy(planned)

        planned = assign_in_transaction(
            tx,
            client.collection('users').document(owner_id),
            incoming,
            target_id=target_id,
            candidate_id=candidate_id,
            live_candidate_ids=live_candidates if target_id is None else (),
            decode=deepcopy,
            encode=encode,
            invalidate=lambda p: None,
        )
        if after_assign is not None:
            after_assign(tx, planned)
        return planned

    monkeypatch.setattr(
        batch_context,
        'resolve_context',
        lambda *args, **kwargs: batch_context.ResolvedContext(
            resolved_target_id,
            binding_reason='bound' if resolved_target_id else None,
        ),
    )
    monkeypatch.setattr(
        conversations_db,
        'get_closest_conversation_to_timestamps',
        lambda *args, **kwargs: deepcopy(closest_candidate) if closest_candidate is not None else None,
    )
    from utils.batch_pipeline import audio as batch_audio

    monkeypatch.setattr(batch_audio, 'read_context', lambda raw: {'synthetic': True})

    projector = projection_mod.Projector(
        raw_store,
        load_result=lambda work_item, uri: deepcopy(payload),
        publish=lambda b, res: None,
        clock=lambda: 2000.0,
        fetch_audio=lambda work_item: b'wav',
        assign_conversation=fake_assign_sync,
    )
    job = store.ref('jobs', 'seg-1').get().to_dict()
    entry = store.ref('results', 'seg-1').get().to_dict()
    return client, store, projector, job, entry, binding


def test_projector_ordinary_sync_skips_discovered_denied_batch_live_target(monkeypatch):
    denied = _batch_live_row('denied-live', 1000, private_cloud_sync_enabled=True)
    client, store, projector, job, entry, binding = _seed_projector_case(
        monkeypatch,
        user_sync_enabled=False,
        resolved_target_id='denied-live',
        live_candidates=('denied-live',),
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


def test_projector_ordinary_sync_without_compute_admission_skips_denied_live_overlap(monkeypatch):
    denied = _batch_live_row('denied-live', 1000, private_cloud_sync_enabled=True)
    client, store, projector, job, entry, binding = _seed_projector_case(
        monkeypatch,
        user_sync_enabled=False,
        requires_compute_admission=False,
        live_candidates=('denied-live',),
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


def test_projector_ordinary_sync_falls_back_to_plain_neighbor_when_discovered_live_target_denied(monkeypatch):
    denied = _batch_live_row('denied-live', 1000, private_cloud_sync_enabled=True)
    plain = dict(
        chunk('plain-neighbor', 1000, text='Existing plain text.'),
        sync_content_revision=1,
        data_protection_level='standard',
    )
    client, store, projector, job, entry, binding = _seed_projector_case(
        monkeypatch,
        user_sync_enabled=False,
        resolved_target_id='denied-live',
        closest_candidate=plain,
        live_candidates=('denied-live',),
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


def test_projector_keeps_plain_binding_target_when_lineage_override_is_denied(monkeypatch):
    denied = _batch_live_row('denied-live', 1000, private_cloud_sync_enabled=True)
    plain = dict(
        chunk('plain-stamped', 1000, text='Plain stamped row.'),
        sync_content_revision=1,
        data_protection_level='standard',
    )
    client, store, projector, job, entry, binding = _seed_projector_case(
        monkeypatch,
        user_sync_enabled=False,
        binding_target_id='plain-stamped',
        resolved_target_id='denied-live',
        extra_conversations={'denied-live': denied, 'plain-stamped': plain},
    )
    before_denied = deepcopy(client.rows[('users', binding.owner_id, 'conversations', 'denied-live')])

    outcome = projector._persist_read('seg-1', job, entry, binding, claimed=True)

    assert outcome is not PRIVACY_HELD
    saved_entry = store.ref('results', 'seg-1').get().to_dict()
    assert saved_entry['projection_state'] == 'persisted'
    assert saved_entry['projection']['conversation_id'] == 'plain-stamped'
    assert store.projection_watermark(owner_key(binding.owner_id)) == 'seg-1'
    assert client.rows[('users', binding.owner_id, 'conversations', 'denied-live')] == before_denied


@pytest.mark.parametrize(
    ('record_origin', 'native_record'),
    [
        (True, True),
        (False, False),
    ],
)
def test_projector_record_origin_or_explicit_binding_target_still_holds_cleanly_on_recording_privacy(
    monkeypatch, record_origin, native_record
):
    denied = _batch_live_row('denied-live', 1000, private_cloud_sync_enabled=True)
    client, store, projector, job, entry, binding = _seed_projector_case(
        monkeypatch,
        user_sync_enabled=False,
        record_origin=record_origin,
        native_record=native_record,
        binding_target_id='denied-live',
        resolved_target_id='denied-live',
        extra_conversations={'denied-live': denied},
    )
    before_denied = deepcopy(client.rows[('users', binding.owner_id, 'conversations', 'denied-live')])

    outcome = projector._persist_read('seg-1', job, entry, binding, claimed=True)

    assert outcome is PRIVACY_HELD
    saved_entry = store.ref('results', 'seg-1').get().to_dict()
    assert saved_entry['projection_state'] == 'quarantine_held'
    assert saved_entry['projection_privacy_refusal']['reason'] == 'recording_privacy_changed'
    assert store.projection_watermark(owner_key(binding.owner_id)) == 'seg-1'
    assert client.rows[('users', binding.owner_id, 'conversations', 'denied-live')] == before_denied
