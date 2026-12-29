"""Hermetic unit and HTTP route tests for owner-authenticated held-audio local replay."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from typing import Any
from unittest.mock import Mock

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from database import conversations as conversations_db
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from database.batch_pipeline_store import FirestoreTransaction
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore, StrictFirestoreSnapshot
from routers import held_local_replay as replay_router
from utils.other.timeout import TimeoutMiddleware
from utils.sync import held_local_replay as replay


class _FakeTx(FirestoreTransaction):
    def __init__(self, tables, client, conversations):
        super().__init__(client, 'batch_pipeline_test_held', client.transaction())
        self.conversations = conversations
        self._tables = tables

    def apply_rejoin(self):
        for (_, key), patch in self.patches.items():
            uid, cid = key.split('/')
            ref = self.client.collection('users').document(uid).collection('conversations').document(cid)
            self.client.rows[ref.path] = self.conversations.get(uid, cid)
            self.transaction.update(ref, patch)
            row = self.client.rows[ref.path]
            row['transcript_segments'] = conversations_db.decode_transcript_segments_verified(
                uid, row['transcript_segments'], True
            )
            self.conversations.rows[uid, cid] = row

    def get(self, table: str, key: str) -> dict[str, Any] | None:
        row = self._tables.setdefault(table, {}).get(key)
        return deepcopy(row) if row is not None else None

    def put(self, table: str, key: str, value: dict[str, Any]) -> None:
        self._tables.setdefault(table, {})[key] = deepcopy(value)


class _FakeBatchStore:
    def __init__(self):
        self.client = StrictFirestore()
        self.conversations = _FakeConversationStore()
        self.tables: dict[str, dict[str, dict[str, Any]]] = {'jobs': {}, 'allowance_holds': {}}

    def seed_job(self, segment_id: str, row: dict[str, Any]) -> None:
        owner_id = row['owner_id']
        owner_key = replay.owner_key_for(owner_id)
        full = {'segment_id': segment_id, 'owner_key': owner_key, **row}
        self.tables['jobs'][segment_id] = deepcopy(full)
        if full.get('state') == 'allowance_held':
            hold = self.tables['allowance_holds'].setdefault(
                owner_key, {'owner_key': owner_key, 'owner_id': owner_id, 'held_count': 0, 'active': True}
            )
            hold['held_count'] += 1
            hold['active'] = True

    def allowance_page(self, owner_key: str | None, after, limit: int, *, before=None) -> list[str]:
        rows = [
            job
            for job in self.tables['jobs'].values()
            if job.get('state') == 'allowance_held'
            and (owner_key is None or job.get('owner_key') == owner_key)
            and (before is None or float(job.get('capture_at') or 0.0) < before)
        ]
        rows.sort(key=lambda j: (float(j.get('capture_at') or 0.0), j['segment_id']))
        if after is not None:
            after_key = (float(after[0]), str(after[1]))
            rows = [j for j in rows if (float(j.get('capture_at') or 0.0), j['segment_id']) > after_key]
        return [j['segment_id'] for j in rows[:limit]]

    def run(self, fn):
        snapshot = deepcopy(self.tables)
        try:
            tx = _FakeTx(self.tables, self.client, self.conversations)
            result = fn(tx)
            tx.apply_rejoin()
            return result
        except Exception:
            self.tables = snapshot
            raise


class _FakeArtifacts:
    def __init__(self, payloads: dict[str, bytes]):
        self.payloads = payloads
        self.calls: list[tuple[str, str]] = []

    def fetch_audio(self, item) -> bytes:
        self.calls.append((item.owner_id, item.segment_id))
        return self.payloads[item.segment_id]


class _FakeConversationStore:
    def __init__(self):
        self.rows: dict[tuple[str, str], dict[str, Any]] = {}
        self.upsert_calls = 0
        self.revision = datetime(2026, 12, 24, tzinfo=timezone.utc)

    def seed(self, uid: str, cid: str, data: dict[str, Any]) -> None:
        self.rows[(uid, cid)] = deepcopy({'id': cid, **data})

    def get(self, uid: str, cid: str, **_kwargs) -> dict[str, Any] | None:
        row = self.rows.get((uid, cid))
        if row is None:
            return None
        return deepcopy(
            {**row, 'updated_at': row.get('updated_at') or self.revision, '_recovery_transcript_decoded': True}
        )

    def upsert(self, uid: str, data: dict[str, Any], **_kwargs) -> bool:
        self.upsert_calls += 1
        self.rows[(uid, data['id'])] = deepcopy(data)
        return True


def _sync_job(uid: str, *, capture_at: float, duration: float = 20.0, bp_id: str = 'bp_661') -> dict[str, Any]:
    return {
        'owner_id': uid,
        'state': 'allowance_held',
        'capture_at': capture_at,
        'duration_seconds': duration,
        'audio_uri': f'gs://based-hardware-batch-pipeline-staging/{uid}/chunk.enc#1',
        'priority': 1,
        'policy': {'source_role': 'backend-sync'},
        'projection_binding': {
            'owner_id': uid,
            'record_origin': False,
            'native_record': False,
            'is_locked': True,
            'job_id': bp_id,
            'language': 'en',
        },
    }


def _live_job(uid: str, *, capture_at: float, conversation_id: str, duration: float = 16.3) -> dict[str, Any]:
    return {
        'owner_id': uid,
        'state': 'allowance_held',
        'capture_at': capture_at,
        'duration_seconds': duration,
        'conversation_id': conversation_id,
        'audio_uri': f'gs://based-hardware-batch-pipeline-staging/{uid}/live.enc#2',
        'priority': 0,
        'policy': {'source_role': 'admission'},
        'projection_binding': {
            'owner_id': uid,
            'record_origin': True,
            'native_record': True,
            'is_locked': False,
            'job_id': 'bp_live_1',
            'language': 'en',
        },
    }


def _make_client(
    monkeypatch,
    *,
    uid_box: list[str],
    store: _FakeBatchStore,
    artifacts: _FakeArtifacts,
    conv_store: _FakeConversationStore,
    invalidated: list[str],
) -> TestClient:
    def held_replay_snapshot(tx, uid, conversation_id):
        snapshot = StrictFirestoreSnapshot(tx.conversations.get(uid, conversation_id))
        snapshot.update_time = tx.conversations.revision
        return snapshot

    monkeypatch.setattr(replay, 'held_replay_snapshot', held_replay_snapshot)
    store.conversations = conv_store
    monkeypatch.setattr(replay_router, '_namespace', lambda: 'batch_pipeline_prod')
    monkeypatch.setattr(replay_router, '_store', lambda _ns: store)
    monkeypatch.setattr(replay_router, 'artifacts_for', lambda _store: artifacts)
    monkeypatch.setattr(conversations_db, 'get_conversation', conv_store.get)
    monkeypatch.setattr(conversations_db, 'get_conversation_raw_snapshot', conv_store.get)
    monkeypatch.setattr(replay.conversation_tombstones, 'is_deleted', lambda uid, cid: False)
    monkeypatch.setattr(replay.conversation_lifecycle, 'create_completed_conversation', conv_store.upsert)
    monkeypatch.setattr(replay, '_invalidate_held_summary_cache', invalidated.append)

    app = FastAPI()
    app.include_router(replay_router.router)
    app.add_middleware(TimeoutMiddleware, methods_timeout={'GET': 30})
    app.dependency_overrides[replay_router.held_replay_uid] = lambda: uid_box[0]
    return TestClient(app)


@pytest.mark.parametrize('elapsed', [1, 75])
def test_download_uses_the_same_store_for_artifacts_and_held_audio(monkeypatch, caplog, elapsed):
    namespace = 'batch_pipeline_prod'
    store = _FakeBatchStore()
    store.seed_job('seg-1', _sync_job('owner-a', capture_at=1797100000.0))
    artifacts = _FakeArtifacts({'seg-1': b'RIFF-wav-1'})

    def store_for(requested_namespace):
        assert requested_namespace == namespace
        return store

    def artifacts_for(requested_store):
        assert requested_store is store
        return artifacts

    monkeypatch.setattr(replay_router, '_store', store_for)
    monkeypatch.setattr(replay_router, 'artifacts_for', artifacts_for)

    monkeypatch.setattr(replay_router, 'monotonic', Mock(side_effect=[0, elapsed]))
    with caplog.at_level('INFO', logger=replay_router.__name__):
        assert replay_router._run_download('owner-a', namespace, 'seg-1') == b'RIFF-wav-1'
    slow_events = [message for message in caplog.messages if 'held_audio_slow_preparation' in message]
    if elapsed == 75:
        assert slow_events == [
            'event=held_audio_slow_preparation elapsed_ms=75000 metadata_ms=0 download_ms=0 wav_bytes=10'
        ]
    else:
        assert slow_events == []


@pytest.mark.parametrize('reason', ['conversation_deleted', 'recording_privacy_changed'])
def test_download_unavailable_recording_returns_404(monkeypatch, reason):
    uid, segment_id, conversation_id = 'owner-a', 'seg-1', 'conversation-1'
    store = _FakeBatchStore()
    store.seed_job(segment_id, _live_job(uid, capture_at=1797100000.0, conversation_id=conversation_id))
    artifacts = _FakeArtifacts({})
    refusal = BatchPrivacyBlocked(reason, conversation_id=conversation_id)
    fetch_audio = Mock(side_effect=refusal)
    monkeypatch.setattr(artifacts, 'fetch_audio', fetch_audio)
    client = _make_client(
        monkeypatch,
        uid_box=[uid],
        store=store,
        artifacts=artifacts,
        conv_store=_FakeConversationStore(),
        invalidated=[],
    )

    response = client.get(f'/v2/sync-local-files/held-audio/{segment_id}/audio')
    assert response.status_code == 404
    assert response.headers['content-type'] == 'application/json'
    assert response.json() == {'detail': 'held_unit_not_found'}
    assert store.tables['jobs'][segment_id]['state'] == 'allowance_held'
    fetch_audio.assert_called_once()

    with pytest.raises(replay.HeldUnitNotFound, match='^held_unit_not_found$') as caught:
        replay.fetch_held_unit_audio(uid, segment_id, store=store, artifacts=artifacts)
    assert caught.value.__cause__ is refusal


def test_download_propagates_other_privacy_refusals(monkeypatch):
    store = _FakeBatchStore()
    store.seed_job('seg-1', _sync_job('owner-a', capture_at=1797100000.0))
    artifacts = _FakeArtifacts({})
    refusal = BatchPrivacyBlocked('privacy_generation_changed')
    monkeypatch.setattr(artifacts, 'fetch_audio', Mock(side_effect=refusal))

    with pytest.raises(BatchPrivacyBlocked) as caught:
        replay.fetch_held_unit_audio('owner-a', 'seg-1', store=store, artifacts=artifacts)
    assert caught.value is refusal


def test_cross_account_denial_on_list_audio_and_commit(monkeypatch):
    store = _FakeBatchStore()
    store.seed_job('seg-a1', _sync_job('owner-a', capture_at=1797100000.0))
    store.seed_job('seg-b1', _sync_job('owner-b', capture_at=1797100100.0))
    artifacts = _FakeArtifacts({'seg-a1': b'RIFF-owner-a-wav', 'seg-b1': b'RIFF-owner-b-wav'})
    conv_store = _FakeConversationStore()
    invalidated: list[str] = []
    uid_box = ['owner-b']
    client = _make_client(
        monkeypatch, uid_box=uid_box, store=store, artifacts=artifacts, conv_store=conv_store, invalidated=invalidated
    )

    # Owner B lists only their own held units.
    listed = client.get('/v2/sync-local-files/held-audio')
    assert listed.status_code == 200
    assert [u['segment_id'] for u in listed.json()['units']] == ['seg-b1']

    # Owner B cannot download Owner A's audio (404, ArtifactStore never invoked).
    audio = client.get('/v2/sync-local-files/held-audio/seg-a1/audio')
    assert audio.status_code == 404
    assert artifacts.calls == []

    # Owner B cannot commit Owner A's unit alone or mixed with their own unit.
    for seg_ids in (['seg-a1'], ['seg-b1', 'seg-a1']):
        resp = client.post(
            '/v2/sync-local-files/held-audio/commit',
            json={
                'segment_ids': seg_ids,
                'client_session_id': 'sess-attack',
                'segments': [{'text': 'stolen', 'start': 0.0, 'end': 1.0}],
            },
        )
        assert resp.status_code == 404
    assert conv_store.rows == {}
    assert store.tables['jobs']['seg-a1']['state'] == 'allowance_held'
    assert store.tables['jobs']['seg-b1']['state'] == 'allowance_held'


def test_backend_sync_replay_preserves_bytes_on_failure_and_is_idempotent(monkeypatch):
    store = _FakeBatchStore()
    store.seed_job('seg-1', _sync_job('owner-a', capture_at=1797100000.0))
    store.seed_job('seg-2', _sync_job('owner-a', capture_at=1797100020.0))
    artifacts = _FakeArtifacts({'seg-1': b'RIFF-wav-1', 'seg-2': b'RIFF-wav-2'})
    conv_store = _FakeConversationStore()
    invalidated: list[str] = []
    uid_box = ['owner-a']
    client = _make_client(
        monkeypatch, uid_box=uid_box, store=store, artifacts=artifacts, conv_store=conv_store, invalidated=invalidated
    )

    # Downloading audio returns decrypted bytes and preserves allowance_held state.
    dl = client.get('/v2/sync-local-files/held-audio/seg-1/audio')
    assert dl.status_code == 200
    assert dl.content == b'RIFF-wav-1'
    assert int(dl.headers['content-length']) == len(dl.content)
    assert dl.headers['content-type'] == 'audio/wav'
    assert store.tables['jobs']['seg-1']['state'] == 'allowance_held'
    assert store.tables['allowance_holds'][replay.owner_key_for('owner-a')]['held_count'] == 2

    # Simulated persistence failure preserves ALL server held jobs and held_count.
    def _boom(*_a, **_kw):
        raise RuntimeError('firestore write failed')

    with pytest.raises(RuntimeError, match='firestore write failed'):
        replay.commit_held_local_transcript(
            'owner-a',
            segment_ids=['seg-1', 'seg-2'],
            segments=[{'text': 'Hello world from Dec 12.', 'start': 0.0, 'end': 4.0}],
            client_session_id='local-held-dec12-1',
            store=store,
            persist_create=_boom,
            invalidate_cache=invalidated.append,
        )
    assert store.tables['jobs']['seg-1']['state'] == 'allowance_held'
    assert store.tables['jobs']['seg-2']['state'] == 'allowance_held'
    assert store.tables['allowance_holds'][replay.owner_key_for('owner-a')]['held_count'] == 2

    # Successful commit creates a rendered Home-visible conversation and supersedes both units.
    payload = {
        'segment_ids': ['seg-1', 'seg-2'],
        'client_session_id': 'local-held-dec12-1',
        'segments': [
            {'text': 'We met to plan the launch.', 'start': 0.0, 'end': 3.5, 'stt_provider': 'on_device:parakeet'},
            {'text': 'Shipping on Friday.', 'start': 3.6, 'end': 5.2, 'stt_provider': 'on_device:parakeet'},
        ],
    }
    first = client.post('/v2/sync-local-files/held-audio/commit', json=payload)
    assert first.status_code == 200
    body1 = first.json()
    assert body1['status'] == 'committed'
    assert body1['rejoined_existing'] is False
    assert body1['home_visible'] is True
    cid = body1['conversation_id']

    saved = conv_store.rows[('owner-a', cid)]
    assert saved['status'] == 'completed'
    assert saved['discarded'] is False
    assert saved['recording'] is False
    assert saved['home_hidden'] is False
    assert saved['home_list_visible'] is True
    assert saved['structured']['title'] == 'We met to plan the launch. Shipping on'
    assert len(saved['transcript_segments']) == 2
    assert store.tables['jobs']['seg-1']['state'] == 'privacy_blocked'
    assert store.tables['jobs']['seg-2']['state'] == 'privacy_blocked'
    assert store.tables['allowance_holds'][replay.owner_key_for('owner-a')]['held_count'] == 0
    assert invalidated == ['owner-a']

    # Repeat commit is idempotent: same conversation_id, no second upsert, no double decrement.
    upserts_before = conv_store.upsert_calls
    repeat = client.post('/v2/sync-local-files/held-audio/commit', json=payload)
    assert repeat.status_code == 200
    body2 = repeat.json()
    assert body2['status'] == 'already_committed'
    assert body2['conversation_id'] == cid
    assert conv_store.upsert_calls == upserts_before
    assert len(conv_store.rows) == 1
    assert store.tables['allowance_holds'][replay.owner_key_for('owner-a')]['held_count'] == 0


def test_live_lane_59_to_17_rejoin_deduplicates_renders_home_and_rejects_mixed_targets(monkeypatch):
    store = _FakeBatchStore()
    store.seed_job('live-1', _live_job('owner-a', capture_at=1797102750.0, conversation_id='conv-17'))
    store.seed_job('live-2', _live_job('owner-a', capture_at=1797102770.0, conversation_id='conv-17'))
    store.seed_job('live-other', _live_job('owner-a', capture_at=1797103000.0, conversation_id='conv-18'))
    artifacts = _FakeArtifacts({'live-1': b'wav1', 'live-2': b'wav2', 'live-other': b'wav3'})
    conv_store = _FakeConversationStore()
    # Seed the existing hidden empty batch_live_v1 conversation matching prod state.
    conv_store.seed(
        'owner-a',
        'conv-17',
        {
            'status': 'completed',
            'discarded': False,
            'deleted': None,
            'is_locked': False,
            'recording': True,
            'home_list_visible': False,
            'summary_output_present': False,
            'structured': {'title': ''},
            'transcript_segments': [
                {'id': 'old-0', 'text': 'Earlier live fragment.', 'start': 0.0, 'end': 2.0, 'speaker': 'SPEAKER_00'}
            ],
            'started_at': datetime(2026, 12, 12, 19, 9, 40, tzinfo=timezone.utc),
        },
    )
    invalidated: list[str] = []
    uid_box = ['owner-a']
    client = _make_client(
        monkeypatch, uid_box=uid_box, store=store, artifacts=artifacts, conv_store=conv_store, invalidated=invalidated
    )

    # Listing surfaces record_origin=True and exact target_conversation_id for live-lane units.
    listed = client.get('/v2/sync-local-files/held-audio')
    assert listed.status_code == 200
    by_id = {u['segment_id']: u for u in listed.json()['units']}
    assert by_id['live-1']['record_origin'] is True
    assert by_id['live-1']['source_role'] == 'admission'
    assert by_id['live-1']['target_conversation_id'] == 'conv-17'

    # Mixing two distinct live-lane targets in one commit is rejected (400).
    mixed = client.post(
        '/v2/sync-local-files/held-audio/commit',
        json={
            'segment_ids': ['live-1', 'live-other'],
            'client_session_id': 'sess-mixed',
            'segments': [{'text': 'mixed', 'start': 0.0, 'end': 1.0}],
        },
    )
    assert mixed.status_code == 400

    # Rejoin live-1 into conv-17 with one overlapping fragment + one new fragment -> deduplicated!
    r1 = client.post(
        '/v2/sync-local-files/held-audio/commit',
        json={
            'segment_ids': ['live-1'],
            'client_session_id': 'sess-live-1',
            'segments': [
                {'text': 'Earlier live fragment.', 'start': 0.0, 'end': 2.0},  # duplicate of existing
                {'text': 'Recovered afternoon point one.', 'start': 2.5, 'end': 6.0},
            ],
        },
    )
    assert r1.status_code == 200
    assert r1.json()['conversation_id'] == 'conv-17'
    assert r1.json()['rejoined_existing'] is True
    assert r1.json()['home_visible'] is True
    assert r1.json()['segment_count'] == 2  # deduped from 3 -> 2

    conv17 = conv_store.rows[('owner-a', 'conv-17')]
    assert conv17['home_list_visible'] is True
    assert conv17['recording'] is False
    assert conv17['home_hidden'] is False
    assert conv17['structured']['title'] != ''
    assert [s['text'] for s in conv17['transcript_segments']] == [
        'Earlier live fragment.',
        'Recovered afternoon point one.',
    ]
    assert len(conv_store.rows) == 1  # no duplicate conversation created

    # Rejoin live-2 into the same conv-17: appends only new segment in order.
    r2 = client.post(
        '/v2/sync-local-files/held-audio/commit',
        json={
            'segment_ids': ['live-2'],
            'client_session_id': 'sess-live-2',
            'target_conversation_id': 'conv-17',
            'segments': [
                {'text': 'Recovered afternoon point one.', 'start': 2.5, 'end': 6.0},  # overlap duplicate
                {'text': 'Recovered afternoon point two.', 'start': 6.5, 'end': 9.0},
            ],
        },
    )
    assert r2.status_code == 200
    assert r2.json()['segment_count'] == 3
    saved = conv_store.rows[('owner-a', 'conv-17')]
    assert saved['recorded_end'] == saved['started_at'] + timedelta(seconds=9)
    assert saved['arrival_at'] == conv17['arrival_at']
    assert saved['structured'] == conv17['structured']
    assert [s['text'] for s in conv_store.rows[('owner-a', 'conv-17')]['transcript_segments']] == [
        'Earlier live fragment.',
        'Recovered afternoon point one.',
        'Recovered afternoon point two.',
    ]

    # Repeat commit on live-1 is idempotent.
    r1_again = client.post(
        '/v2/sync-local-files/held-audio/commit',
        json={
            'segment_ids': ['live-1'],
            'client_session_id': 'sess-live-1',
            'segments': [{'text': 'Recovered afternoon point one.', 'start': 2.5, 'end': 6.0}],
        },
    )
    assert r1_again.status_code == 200
    assert r1_again.json()['status'] == 'already_committed'
    assert r1_again.json()['conversation_id'] == 'conv-17'


def test_already_server_committed_unit_returns_409(monkeypatch):
    store = _FakeBatchStore()
    store.seed_job(
        'seg-done',
        {
            **_sync_job('owner-a', capture_at=1797100000.0),
            'state': 'committed',
            'conversation_id': 'srv-already-done',
        },
    )
    artifacts = _FakeArtifacts({})
    conv_store = _FakeConversationStore()
    invalidated: list[str] = []
    client = _make_client(
        monkeypatch,
        uid_box=['owner-a'],
        store=store,
        artifacts=artifacts,
        conv_store=conv_store,
        invalidated=invalidated,
    )

    resp = client.post(
        '/v2/sync-local-files/held-audio/commit',
        json={
            'segment_ids': ['seg-done'],
            'client_session_id': 'sess-dup',
            'segments': [{'text': 'Should not duplicate', 'start': 0.0, 'end': 1.0}],
        },
    )
    assert resp.status_code == 409
    assert resp.json()['detail']['code'] == 'already_processed_on_server'
    assert resp.json()['detail']['conversation_id'] == 'srv-already-done'
    assert conv_store.rows == {}


@pytest.mark.parametrize('same_conversation', [False, True])
def test_concurrent_settlement_requires_full_durable_linkage(monkeypatch, same_conversation):
    store = _FakeBatchStore()
    for i in range(2):
        store.seed_job(str(i), _sync_job('owner', capture_at=1000 + 20 * i))
    conversations = _FakeConversationStore()
    invalidated = []
    client = _make_client(
        monkeypatch,
        uid_box=['owner'],
        store=store,
        artifacts=_FakeArtifacts({}),
        conv_store=conversations,
        invalidated=invalidated,
    )
    payload = {
        'segment_ids': ['0', '1'],
        'client_session_id': 'stable',
        'segments': [{'text': 'test', 'start': 0.0, 'end': 1.0}],
    }
    hold_key = replay.owner_key_for('owner')
    original = deepcopy(store.tables['jobs']['1'])

    def competing_write(uid, data, **kwargs):
        conversations.upsert(uid, data, **kwargs)
        store.tables['jobs']['1'].update(
            state='privacy_blocked', local_replay_conversation_id=data['id'] if same_conversation else 'other'
        )
        store.tables['allowance_holds'][hold_key]['held_count'] = 1
        return True

    monkeypatch.setattr(replay.conversation_lifecycle, 'create_completed_conversation', competing_write)
    url = '/v2/sync-local-files/held-audio/commit'
    result = client.post(url, json=payload)
    if not same_conversation:
        assert result.status_code == 409
        assert 'committed_segment_ids' not in result.json()
        assert store.tables['jobs']['0']['state'] == 'allowance_held'
        assert store.tables['allowance_holds'][hold_key]['held_count'] == 1
        assert not invalidated
        # The competing write rolls back. Recovery must reuse the persisted conversation.
        store.tables['jobs']['1'] = original
        store.tables['allowance_holds'][hold_key]['held_count'] = 2
        monkeypatch.setattr(replay.conversation_lifecycle, 'create_completed_conversation', conversations.upsert)
        result = client.post(url, json=payload)
    assert result.status_code == 200
    cid = result.json()['conversation_id']
    assert result.json()['committed_segment_ids'] == ['0', '1']
    assert all(j['local_replay_conversation_id'] == cid for j in store.tables['jobs'].values())
    assert store.tables['allowance_holds'][hold_key]['held_count'] == 0
    assert client.post(url, json=payload).json()['status'] == 'already_committed'
    assert len(conversations.rows) == 1
    assert len(conversations.rows[('owner', cid)]['transcript_segments']) == 1


@pytest.mark.parametrize('state', ['soft_deleted', 'erased', 'refused_create'])
def test_replaying_a_lost_response_cannot_recreate_a_deleted_conversation(monkeypatch, state):
    store = _FakeBatchStore()
    store.seed_job('one', _sync_job('owner', capture_at=1000))
    conversations = _FakeConversationStore()
    target = replay.deterministic_conversation_id('owner', 'stable')
    if state == 'soft_deleted':
        conversations.seed('owner', target, {'deleted': True})
    client = _make_client(
        monkeypatch,
        uid_box=['owner'],
        store=store,
        artifacts=_FakeArtifacts({}),
        conv_store=conversations,
        invalidated=[],
    )
    monkeypatch.setattr(conversations_db, 'get_conversation', lambda *_a, **_kw: None)
    if state == 'erased':
        monkeypatch.setattr(
            replay.conversation_tombstones, 'is_deleted', lambda uid, cid: (uid, cid) == ('owner', target)
        )
    if state == 'refused_create':
        monkeypatch.setattr(replay.conversation_lifecycle, 'create_completed_conversation', Mock(return_value=False))
    result = client.post(
        '/v2/sync-local-files/held-audio/commit',
        json={
            'segment_ids': ['one'],
            'client_session_id': 'stable',
            'segments': [{'text': 'test', 'start': 0.0, 'end': 1.0}],
        },
    )
    assert result.status_code == (409 if state == 'refused_create' else 404)
    assert conversations.upsert_calls == 0
    assert store.tables['jobs']['one']['state'] == 'allowance_held'


def test_manifest_counts_only_bounded_anonymous_failures(monkeypatch):
    client = _make_client(
        monkeypatch,
        uid_box=['owner-a'],
        store=_FakeBatchStore(),
        artifacts=_FakeArtifacts({}),
        conv_store=_FakeConversationStore(),
        invalidated=[],
    )
    metric = replay_router._HELD_FAILURES
    reasons = ('empty', 'invalid', 'quarantined', 'interrupted')

    def counts():
        return {
            sample.labels['reason']: sample.value
            for sample in metric.collect()[0].samples
            if sample.name.endswith('_total')
        }

    before = counts()
    for value in ('1,2,3,4', '1,2,3,4,5', '10000,0,0,0', '-1,0,0,0', 'owner-a,0,0,0'):
        response = client.get('/v2/sync-local-files/held-audio', headers={'X-Omi-Held-Failures': value})
        assert response.status_code == 200
    assert counts() == {reason: before.get(reason, 0) + n for n, reason in enumerate(reasons, 1)}


def test_suppressed_rejoin_write_cannot_release_a_held_job(monkeypatch):
    store = _FakeBatchStore()
    store.seed_job('one', _live_job('owner', capture_at=1000, conversation_id='target'))
    conversations = _FakeConversationStore()
    conversations.seed('owner', 'target', {'status': 'completed', 'transcript_segments': []})
    client = _make_client(
        monkeypatch,
        uid_box=['owner'],
        store=store,
        artifacts=_FakeArtifacts({}),
        conv_store=conversations,
        invalidated=[],
    )
    # Firestore changed after the initial read, even if the visible fields match.
    conversations.rows['owner', 'target']['updated_at'] = datetime(2026, 12, 23, tzinfo=timezone.utc)
    result = client.post(
        '/v2/sync-local-files/held-audio/commit',
        json={
            'segment_ids': ['one'],
            'client_session_id': 'stable',
            'segments': [{'text': 'test', 'start': 0.0, 'end': 1.0}],
        },
    )
    assert result.status_code == 409
    assert store.tables['jobs']['one']['state'] == 'allowance_held'


def _commit_payload(segment_ids: list[str]) -> dict[str, Any]:
    return {
        'segment_ids': segment_ids,
        'client_session_id': 'stable',
        'segments': [{'text': 'test', 'start': 0.0, 'end': 1.0}],
    }


@pytest.mark.parametrize('gone', ['soft_deleted', 'erased', 'tombstoned'])
def test_retry_after_the_replay_conversation_is_deleted_is_not_already_committed(monkeypatch, gone):
    store = _FakeBatchStore()
    store.seed_job('one', _sync_job('owner', capture_at=1000))
    conversations = _FakeConversationStore()
    client = _make_client(
        monkeypatch,
        uid_box=['owner'],
        store=store,
        artifacts=_FakeArtifacts({}),
        conv_store=conversations,
        invalidated=[],
    )
    url = '/v2/sync-local-files/held-audio/commit'
    first = client.post(url, json=_commit_payload(['one']))
    assert first.status_code == 200
    cid = first.json()['conversation_id']
    assert client.post(url, json=_commit_payload(['one'])).json()['status'] == 'already_committed'

    if gone == 'soft_deleted':
        conversations.rows[('owner', cid)]['deleted'] = True
    elif gone == 'tombstoned':
        store.client.rows['users', 'owner', 'deleted_conversations', cid] = {}
    else:
        del conversations.rows[('owner', cid)]
    upserts = conversations.upsert_calls
    retry = client.post(url, json=_commit_payload(['one']))
    assert retry.status_code == 404
    assert conversations.upsert_calls == upserts


@pytest.mark.parametrize('gone', ['soft_deleted', 'erased'])
def test_deleted_live_target_retires_its_held_units_without_owner_cancel(monkeypatch, gone):
    from utils.batch_pipeline.owner_cancel import is_owner_cancelled

    store = _FakeBatchStore()
    store.seed_job('one', _live_job('owner', capture_at=1000, conversation_id='target'))
    store.seed_job('two', _live_job('owner', capture_at=1016, conversation_id='target'))
    store.seed_job('other', _live_job('owner', capture_at=2000, conversation_id='kept'))
    conversations = _FakeConversationStore()
    if gone == 'soft_deleted':
        conversations.seed('owner', 'target', {'deleted': True, 'status': 'completed'})
    invalidated: list[str] = []
    client = _make_client(
        monkeypatch,
        uid_box=['owner'],
        store=store,
        artifacts=_FakeArtifacts({}),
        conv_store=conversations,
        invalidated=invalidated,
    )
    result = client.post('/v2/sync-local-files/held-audio/commit', json=_commit_payload(['one', 'two']))

    assert result.status_code == 404
    assert conversations.upsert_calls == 0
    for seg in ('one', 'two'):
        job = store.tables['jobs'][seg]
        assert job['state'] == 'privacy_blocked'
        assert job['privacy_blocked_reason'] == 'conversation_deleted'
        assert 'owner_cancelled_at' not in job
        assert 'local_replay_conversation_id' not in job
        assert not is_owner_cancelled(job)
    assert store.tables['jobs']['other']['state'] == 'allowance_held'
    assert store.tables['allowance_holds'][replay.owner_key_for('owner')]['held_count'] == 1
    assert invalidated == ['owner']


def test_unknown_explicit_target_for_sync_units_keeps_them_held(monkeypatch):
    store = _FakeBatchStore()
    store.seed_job('one', _sync_job('owner', capture_at=1000))
    client = _make_client(
        monkeypatch,
        uid_box=['owner'],
        store=store,
        artifacts=_FakeArtifacts({}),
        conv_store=_FakeConversationStore(),
        invalidated=[],
    )
    payload = {**_commit_payload(['one']), 'target_conversation_id': 'missing'}
    assert client.post('/v2/sync-local-files/held-audio/commit', json=payload).status_code == 404
    assert store.tables['jobs']['one']['state'] == 'allowance_held'


@pytest.mark.parametrize(
    'changes, expected',
    [
        ({'retained_without_transcription_at': None}, 409),
        ({'retained_without_transcription_at': False}, 409),
        ({'retained_without_transcription_at': datetime.now(timezone.utc)}, 409),
        ({'status': 'in_progress'}, 409),
        (
            {
                'has_transcript_corrections': True,
                'transcript_segments': [{'text': 'corrected', 'original_text': 'test', 'start': 0, 'end': 1}],
            },
            409,
        ),
        ({'id': 'other'}, 404),
        ({'owner_uid': 'other'}, 404),
        ({'owner_id': 'other'}, 404),
    ],
)
def test_ineligible_rejoin_cannot_change_custody_or_run_lifecycle(monkeypatch, changes, expected):
    store = _FakeBatchStore()
    store.seed_job('one', _live_job('owner', capture_at=1000, conversation_id='target'))
    conversations = _FakeConversationStore()
    conversations.seed('owner', 'target', {'status': 'completed', **changes})
    invalidated = []
    client = _make_client(
        monkeypatch,
        uid_box=['owner'],
        store=store,
        artifacts=_FakeArtifacts({}),
        conv_store=conversations,
        invalidated=invalidated,
    )
    before = deepcopy((conversations.rows, store.tables))
    result = client.post('/v2/sync-local-files/held-audio/commit', json=_commit_payload(['one']))
    assert result.status_code == expected
    assert 'committed_segment_ids' not in result.json()
    assert (conversations.rows, store.tables) == before
    assert not invalidated and not conversations.upsert_calls


@pytest.mark.parametrize('target', ['', '.', '..', 'nested/child/id', '__reserved__', 'x' * 257])
def test_invalid_explicit_target_never_falls_through_to_create(monkeypatch, target):
    store = _FakeBatchStore()
    store.seed_job('one', _sync_job('owner', capture_at=1000))
    client = _make_client(
        monkeypatch,
        uid_box=['owner'],
        store=store,
        artifacts=_FakeArtifacts({}),
        conv_store=store.conversations,
        invalidated=[],
    )
    payload = {**_commit_payload(['one']), 'target_conversation_id': target}
    assert client.post('/v2/sync-local-files/held-audio/commit', json=payload).status_code == 400
    assert store.tables['jobs']['one']['state'] == 'allowance_held'
    assert not store.conversations.upsert_calls


_DEFERRED_PAGES = Path(__file__).resolve().parents[3] / 'backend-go/cmd/apid/testdata/held/deferred.json'


@pytest.mark.parametrize('case', json.loads(_DEFERRED_PAGES.read_text()), ids=lambda case: case['name'])
def test_deferred_manifest_matches_go(monkeypatch, case):
    now = 1800000000.0
    monkeypatch.setattr(replay, 'time', Mock(time=lambda: now))
    store = _FakeBatchStore()
    for i, age in enumerate([0] * case.get('marked', 0) + case.get('ages', [])):
        key = f'{i:03d}'
        job = _sync_job('owner', capture_at=100.0)
        if age is not None:
            job['local_replay_refused_at'] = now - age if type(age) is int else age
        store.seed_job(key, job)
        if age == 'foreign':
            store.tables['jobs'][key]['owner_id'] = 'other'
    before = deepcopy(store.tables)
    skipped = replay._DEFERRED._value.get()
    capped = replay._SCAN_LIMIT._value.get()
    cursor = None
    ids = []
    for _ in range(20):
        page = replay.list_held_units('owner', store=store, cursor=cursor, limit=case['limit'])
        ids.extend(row['segment_id'] for row in page['units'])
        cursor = page['next_cursor']
        if case['name'] != 'phone' or not page['units'] or cursor is None:
            break
    assert ids == case['ids'] and cursor == case['next']
    assert replay._DEFERRED._value.get() == skipped + case['skipped']
    assert replay._OLDEST._value.get() == now - 100
    assert replay._SCAN_LIMIT._value.get() == capped + case.get('capped', 0)
    assert store.tables == before


def test_deferred_pages_read_each_job_once(monkeypatch):
    now = 1800000000.0
    monkeypatch.setattr(replay, 'time', Mock(time=lambda: now))
    store = _FakeBatchStore()
    read = []
    original = store.allowance_page

    def counted(*args):
        page = original(*args)
        read.extend(page)
        return page

    monkeypatch.setattr(store, 'allowance_page', counted)
    for i in range(160):
        job = _sync_job('owner', capture_at=100.0)
        if i % 16 != 14:
            job['local_replay_refused_at'] = now
        store.seed_job(f'{i:03d}', job)
    cursor = None
    for _ in range(20):
        page = replay.list_held_units('owner', store=store, cursor=cursor, limit=2)
        cursor = page['next_cursor']
        if not page['units'] or not cursor:
            break
    assert read == list(store.tables['jobs'])


@pytest.mark.parametrize(
    'claim',
    [
        None,
        {},
        'bad',
        [None],
        [{}],
        [{'conversation_id': 'target'}],
        [{'conversation_id': 'target', 'start': 0, 'end': 1}],
    ],
)
def test_rejoin_refuses_malformed_claims(claim):
    assert replay._refusal_reason('target', {'claims': claim}) == 'claim'


def test_rejoin_accepts_only_well_formed_self_claims():
    start = datetime(2026, 12, 20, tzinfo=timezone.utc)
    own = {'conversation_id': 'target', 'start': start, 'end': start}
    assert replay._refusal_reason('target', {'claims': [own]}) is None
    assert replay._refusal_reason('target', {'claims': [own, {**own, 'conversation_id': 'another'}]}) == 'claim'
    assert replay._refusal_reason('target', {'claims': [{**own, 'end': start - timedelta(seconds=1)}]}) == 'claim'


def test_replay_metrics_survive_every_sync_scrape_profile():
    from prometheus_client import CollectorRegistry
    from scripts.check_prometheus_gmp_keep import REPO_ROOT, kept, load_profiles
    from utils.batch_pipeline.metrics import QueueMetrics

    queue = QueueMetrics(CollectorRegistry())
    metrics = (
        replay._DEFERRED,
        replay._OLDEST,
        replay._SCAN_LIMIT,
        replay._REFUSALS,
        queue.replay_units,
        queue.replay_age,
        queue.replay_observed,
        queue.replay_capped,
    )
    profiles = load_profiles(REPO_ROOT)
    assert len(profiles) == 3
    for metric in metrics:
        (family,) = metric.describe()
        name = family.name + ('_total' if family.type == 'counter' else '')
        for profile, rules in profiles.items():
            assert kept(rules, name), (profile, name)
