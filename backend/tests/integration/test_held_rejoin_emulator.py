"""Run only with a loopback Firestore emulator and synthetic held units."""

from datetime import datetime, timedelta, timezone
import os
from uuid import uuid4
from unittest.mock import Mock

from fastapi import FastAPI
from fastapi.testclient import TestClient

import pytest

from database import conversations, home_feed, review_store
from database._client import get_firestore_client
from database.batch_pipeline_privacy import BatchPrivacyBlocked, privacy_owner_key
from database.batch_pipeline_store import FirestoreStore
from database import conversations_v3 as builder
from routers import held_local_replay as routes
from tests.integration.test_conversations_v3_fewer_requests_firestore import Arm, DAY, recording
from utils.conversations.recorded_time import conversation_span
from utils.sync import held_local_replay as replay

pytestmark = pytest.mark.skipif(
    not os.getenv('FIRESTORE_EMULATOR_HOST', '').startswith(('127.0.0.1:', 'localhost:')),
    reason='requires loopback Firestore emulator',
)


@pytest.fixture
def held():
    client = get_firestore_client()
    uid = uuid4().hex
    store = FirestoreStore('batch_pipeline_test_' + uid, firestore_client=client)
    user = client.collection('users').document(uid)
    user.set({'data_protection_level': 'standard', 'private_cloud_sync_enabled': True})
    cid = replay.deterministic_conversation_id(uid, 'session')
    target = user.collection('conversations').document(cid)
    tombstone = user.collection('deleted_conversations').document(cid)
    target.set(
        conversations.encode_conversation_for_write(
            uid,
            {
                'id': cid,
                'status': 'completed',
                'recording': True,
                'home_hidden': True,
                'data_protection_level': 'standard',
                'transcript_segments': [],
                'structured': {'custom': 'keep'},
                'starred': True,
                'custom': {'untouched': 1},
            },
        )
    )
    job = client.collection(store.namespace + '_jobs').document('one')
    job.set({'segment_id': 'one', 'owner_id': uid, 'state': 'allowance_held'})
    hold = client.collection(store.namespace + '_allowance_holds').document(replay.owner_key_for(uid))
    hold.set({'held_count': 1, 'active': True, 'owner_id': uid})
    invalidations = []

    def commit(*, explicit=True, end=1):
        return replay.commit_held_local_transcript(
            uid,
            segment_ids=['one'],
            client_session_id='session',
            target_conversation_id=cid if explicit else None,
            segments=[{'text': 'synthetic', 'start': 0, 'end': end}],
            store=store,
            invalidate_cache=invalidations.append,
        )

    return commit, target, tombstone, job, hold, invalidations


@pytest.mark.parametrize(
    'race', ['erase', 'retry', 'tombstone', 'soft_delete', 'edit', 'null', 'false', 'in_progress', 'owner', 'account']
)
def test_rejoin_race(held, monkeypatch, race):
    commit, target, tombstone, job, hold, invalidations = held
    if race == 'retry':
        # A previous standalone create saved the receipt but failed before releasing the unit.
        target.update({'local_replay_unit_ids': ['one']})
    original = replay.dedupe_and_merge_segments
    after = []

    def concurrent_edit(*args):
        batch = get_firestore_client().batch()
        if race in ('erase', 'retry'):
            batch.delete(target)
            batch.create(tombstone, {'erased': True})
        elif race == 'tombstone':
            batch.create(tombstone, {'erased': True})
        elif race == 'owner':
            batch.update(job, {'owner_id': 'other'})
        elif race == 'account':
            batch.set(
                get_firestore_client().collection('account_deletions').document(target.parent.parent.id),
                {'wipe_status': 'pending'},
            )
        else:
            batch.update(
                target,
                {
                    'soft_delete': {'deleted': True},
                    'edit': {'starred': False},
                    'null': {'retained_without_transcription_at': None},
                    'false': {'retained_without_transcription_at': False},
                    'in_progress': {'status': 'in_progress'},
                }[race],
            )
        batch.commit()
        after.append(target.get())
        return original(*args)

    monkeypatch.setattr(replay, 'dedupe_and_merge_segments', concurrent_edit)
    with pytest.raises((replay.HeldUnitNotFound, replay.HeldUnitConflict)):
        commit(explicit=race != 'retry')
    assert target.get().update_time == after[0].update_time
    assert target.get().to_dict() == after[0].to_dict()
    assert tombstone.get().exists == (race in ('erase', 'retry', 'tombstone'))
    assert 'local_replay_conversation_id' not in job.get().to_dict()
    assert hold.get().get('held_count') == 1
    assert not invalidations


@pytest.mark.parametrize('level', ['standard', 'enhanced'])
def test_rejoin_control_and_lost_response(held, level):
    commit, target, tombstone, job, hold, invalidations = held
    uid = target.parent.parent.id
    job.update({'projection_binding': {'record_origin': True, 'owner_id': uid}, 'conversation_id': target.id})
    target.update({'data_protection_level': level, 'home_hidden_reason': None})
    token = get_firestore_client().collection('batch_pipeline_privacy').document(privacy_owner_key(uid))
    before = token.get()
    assert before.get('memo_token')
    assert commit(explicit=False).outcome == 'committed'
    assert token.get().update_time == before.update_time
    saved = target.get()
    row = saved.to_dict()
    assert row['home_list_visible'] and not row['recording']
    assert row['custom'] == {'untouched': 1} and row['starred'] and row['structured']['custom'] == 'keep'
    assert row['local_replay_unit_ids'] == ['one']
    assert job.get().get('local_replay_conversation_id') == target.id
    assert hold.get().get('held_count') == 0
    assert isinstance(row['transcript_segments'], str if level == 'enhanced' else bytes)
    assert len(conversations.decode_transcript_segments_verified(uid, row['transcript_segments'], True)) == 1
    assert commit().outcome == 'already_committed'
    assert target.get().update_time == saved.update_time
    batch = get_firestore_client().batch()
    batch.delete(target)
    batch.create(tombstone, {'erased': True})
    batch.commit()
    with pytest.raises(replay.HeldUnitNotFound):
        commit()
    assert not target.get().exists and tombstone.get().exists
    assert len(invalidations) == 1


@pytest.mark.parametrize(
    'change',
    [
        {'retained_without_transcription_at': None},
        {'retained_without_transcription_at': False},
        {'local_replay_unit_ids': []},
        {'status': 'in_progress'},
    ],
)
def test_stale_job_receipt_is_not_an_acknowledgement(held, change):
    commit, target, _, job, hold, invalidations = held
    job.update({'state': 'privacy_blocked', 'local_replay_conversation_id': target.id})
    target.update({'local_replay_unit_ids': ['one'], **change})
    prior = target.get()
    with pytest.raises(replay.HeldUnitConflict):
        commit()
    assert target.get().update_time == prior.update_time
    assert hold.get().get('held_count') == 1 and not invalidations


def test_privacy_refusal_at_flush_rolls_back_rejoin_and_receipts(held):
    commit, target, _, job, hold, invalidations = held
    job.update({'privacy_generation': 99})
    before = [ref.get().update_time for ref in (target, job, hold)]
    with pytest.raises(BatchPrivacyBlocked):
        commit()
    assert [ref.get().update_time for ref in (target, job, hold)] == before
    assert not invalidations


def test_corrected_overlap_preserves_original_and_held_job(held):
    commit, target, _, job, hold, invalidations = held
    uid = target.parent.parent.id
    original = {'id': 'old', 'start': 0, 'end': 1, 'text': 'synthetic'}
    entry = {
        'segment_index': 0,
        'segment_id': 'old',
        'start': 0,
        'kind': 'transcript',
        'before': 'synthetic',
        'after': 'corrected',
        'undone': False,
    }
    target.update(
        {
            **conversations.encode_conversation_for_write(uid, {'transcript_segments': [original]}),
            'has_transcript_corrections': True,
            'transcript_correction_overlay': review_store.encode_doc(uid, {'source': [entry]}),
        }
    )
    projected = conversations.get_conversation(uid, target.id)
    assert projected['transcript_segments'][0]['text'] == 'corrected'
    before = [ref.get().update_time for ref in (target, job, hold)]
    with pytest.raises(replay.HeldUnitConflict):
        commit()
    assert [ref.get().update_time for ref in (target, job, hold)] == before
    assert job.get().get('state') == 'allowance_held'
    assert 'local_replay_conversation_id' not in job.get().to_dict()
    assert 'local_replay_unit_ids' not in target.get().to_dict()
    assert not invalidations


def _compact_card(uid):
    client = get_firestore_client()
    for _ in range(5):
        if home_feed.prepare(uid, firestore_client=client)['ready']:
            break
    (card,) = home_feed.feed(uid, firestore_client=client)['items']
    return card


def test_compact_home_keeps_existing_summary_after_rejoin(held):
    commit, target, *_ = held
    uid = target.parent.parent.id
    structured = {'title': 'Project notes', 'overview': 'The team agreed on dates.', 'custom': 'keep'}
    target.update(
        {
            'started_at': datetime(2026, 12, 22, tzinfo=timezone.utc),
            'structured': structured,
            'record_projection_revision': 'ready',
        }
    )
    assert commit().outcome == 'committed'
    saved = target.get().to_dict()
    assert saved['structured'] == structured
    card = _compact_card(uid)
    assert card['title'] == structured['title']
    assert card['preview'] == structured['overview']
    assert card['summary_available']
    assert saved['home_content_invalidated'] is False


def test_extended_recording_reaches_home_in_same_commit_as_receipts(held):
    commit, target, _, job, hold, _ = held
    uid = target.parent.parent.id
    start = datetime(2026, 12, 22, tzinfo=timezone.utc)
    arrival = start + timedelta(hours=2)
    target.update(
        {
            'started_at': start,
            'recorded_start': start,
            'recorded_end': start + timedelta(seconds=2),
            'arrival_at': arrival,
            'clock': 'live_capture',
            'record_projection_revision': 'ready',
            **conversations.encode_conversation_for_write(
                uid, {'transcript_segments': [{'id': 'first', 'text': 'earlier', 'start': 0, 'end': 2}]}
            ),
        }
    )
    job.update({'capture_at': start.timestamp(), 'duration_seconds': 80})
    assert commit(end=75).outcome == 'committed'
    saved = target.get()
    assert saved.update_time == job.get().update_time == hold.get().update_time
    span = conversation_span(saved.to_dict())
    assert span.recorded_start == start
    assert span.recorded_end == start + timedelta(seconds=75)
    assert span.arrival_at == arrival and span.clock == 'live_capture'
    assert _compact_card(uid)['finished_at'] == span.recorded_end


_CLAIM = {'conversation_id': 'another', 'start': DAY, 'end': DAY + timedelta(seconds=5)}


@pytest.mark.parametrize(
    'change,reason',
    [
        ({'claims': [_CLAIM]}, 'claim'),
        ({'claims': [{}]}, 'claim'),
        ({'claims': None}, 'claim'),
        ({'deleted_spans': [_CLAIM]}, 'cut'),
        ({'send_blocked_spans': [_CLAIM]}, 'cut'),
        ({'v3_backfill_deleted_copies': ['another']}, 'cut'),
        ({'v3_claims_transferred_to': 'another'}, 'transferred'),
        ({'v3_audio_purge_pending': True}, 'erasure'),
        ({'v3_audio_erased': True}, 'erasure'),
        ({'v3_recording_text_erased': True}, 'erasure'),
    ],
)
@pytest.mark.parametrize('is_recording', [True, False])
def test_rejoin_refuses_shared_or_unavailable_target(held, change, reason, is_recording):
    commit, target, _, job, hold, invalidations = held
    target.update({'recording': is_recording, **change})
    before = target.get(), job.get(), hold.get()
    counter = replay._REFUSAL_COUNTERS[reason]
    prior = counter._value.get()
    for attempt in (1, 2):
        with pytest.raises(replay.HeldUnitConflict, match='replay_not_persisted'):
            commit(explicit=is_recording)
        assert counter._value.get() == prior + attempt
        assert target.get().update_time == before[0].update_time
        assert hold.get().update_time == before[2].update_time
        current = job.get().to_dict()
        assert isinstance(current.pop('local_replay_refused_at'), float)
        assert current == before[1].to_dict()
        assert not invalidations
        if attempt == 1:
            marked = job.get().update_time
        else:
            assert job.get().update_time == marked


@pytest.mark.parametrize(
    'field,value,reason',
    [
        ('claims', [_CLAIM], 'claim'),
        ('deleted_spans', [_CLAIM], 'cut'),
        ('send_blocked_spans', [_CLAIM], 'cut'),
        ('v3_backfill_deleted_copies', ['another'], 'cut'),
        ('v3_claims_transferred_to', 'another', 'transferred'),
        ('v3_audio_purge_pending', True, 'erasure'),
        ('v3_audio_erased', True, 'erasure'),
        ('v3_recording_text_erased', True, 'erasure'),
    ],
)
def test_target_changes_after_preparation(held, field, value, reason, monkeypatch):
    commit, target, _, job, hold, invalidations = held
    prepare = replay._prepare_rejoin
    changed = []

    def race(*args, **kwargs):
        plan = prepare(*args, **kwargs)
        target.update({field: value})
        changed.append(target.get())
        return plan

    monkeypatch.setattr(replay, '_prepare_rejoin', race)
    before = job.get().to_dict()
    allowance = hold.get().update_time
    counter = replay._REFUSAL_COUNTERS[reason]
    prior = counter._value.get()
    with pytest.raises(replay.HeldUnitConflict, match='replay_not_persisted'):
        commit()
    # The ordinary revision conflict does not set the retry mark or this counter.
    assert counter._value.get() == prior + 1
    assert target.get().update_time == changed[0].update_time
    assert target.get().to_dict() == changed[0].to_dict()
    current = job.get().to_dict()
    assert isinstance(current.pop('local_replay_refused_at'), float)
    assert current == before and current['state'] == 'allowance_held'
    assert hold.get().update_time == allowance and not invalidations


def test_refusal_cannot_mark_a_job_that_has_left_the_hold(held, monkeypatch):
    commit, target, _, job, hold, invalidations = held
    target.update({'claims': [_CLAIM]})
    original = replay.defer_held_offer

    def race(*args):
        job.update({'state': 'ready'})
        original(*args)

    monkeypatch.setattr(replay, 'defer_held_offer', race)
    with pytest.raises(replay.HeldUnitConflict):
        commit()
    assert job.get().get('state') == 'ready'
    assert 'local_replay_refused_at' not in job.get().to_dict()
    assert not invalidations


@pytest.mark.parametrize('marker', ['tombstone', 'deleted', 'v3_owner_deleted'])
def test_target_deletion_precedes_claim_conflict(held, marker):
    commit, target, tombstone, job, _, _ = held
    target.update({'claims': [_CLAIM]})
    if marker == 'tombstone':
        tombstone.set({'erased': True})
    else:
        target.update({marker: True})
    with pytest.raises(replay.HeldUnitNotFound):
        commit()
    assert 'local_replay_refused_at' not in job.get().to_dict()


def test_exact_receipt_survives_later_claim(held):
    commit, target, _, job, _, _ = held
    assert commit().outcome == 'committed'
    target.update({'claims': [_CLAIM]})
    assert commit().outcome == 'already_committed'
    assert 'local_replay_refused_at' not in job.get().to_dict()


def test_phone_retries_only_the_submitted_group_after_a_day(held, monkeypatch):
    _, target, _, job, hold, _ = held
    uid = target.parent.parent.id
    store = FirestoreStore(job.parent.id.removesuffix('_jobs'), firestore_client=get_firestore_client())
    target.update({'claims': [_CLAIM]})
    hold.update({'held_count': 3})
    refs = [job, job.parent.document('two'), job.parent.document('three')]
    for i, ref in enumerate(refs):
        ref.set(
            {
                'segment_id': ref.id,
                'owner_id': uid,
                'owner_key': replay.owner_key_for(uid),
                'state': 'allowance_held',
                'capture_at': 100.0 + i,
                'duration_seconds': 1.0,
                'priority': 0,
                'audio_uri': 'synthetic',
                'conversation_id': target.id,
                'expires_at': DAY + timedelta(days=45),
                'projection_binding': {'record_origin': True, 'owner_id': uid},
            }
        )
    before = [ref.get().to_dict() for ref in refs]
    versions = [ref.get().update_time for ref in (target, hold, refs[2])]
    clock = Mock()
    clock.time.return_value = 1800000000.0
    monkeypatch.setattr(replay, 'time', clock)
    monkeypatch.setattr(routes, '_namespace', lambda: store.namespace)
    monkeypatch.setattr(routes, '_store', lambda _: store)
    artifacts = Mock()
    artifacts.fetch_audio.return_value = b'synthetic'
    monkeypatch.setattr(routes, '_artifacts', lambda _: artifacts)
    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[routes.held_replay_uid] = lambda: uid
    url = '/v2/sync-local-files/held-audio'
    with TestClient(app) as client:

        def listed():
            return [unit['segment_id'] for unit in replay.list_held_units(uid, store=store)['units']]

        assert listed() == ['one', 'two', 'three']
        for key in ('one', 'two'):
            assert client.get(f'{url}/{key}/audio').content == b'synthetic'
        result = client.post(
            url + '/commit',
            json={
                'client_session_id': 'held-live-synthetic',
                'segment_ids': ['one', 'two'],
                'segments': [{'text': 'synthetic', 'start': 0, 'end': 1}],
            },
        )
        assert result.status_code == 409 and result.json() == {'detail': {'code': 'replay_not_persisted'}}
        assert listed() == ['three']
        for ref, prior in zip(refs[:2], before):
            assert ref.get().to_dict() == {**prior, 'local_replay_refused_at': clock.time()}
        assert [ref.get().update_time for ref in (target, hold, refs[2])] == versions
        clock.time.return_value += 86399
        assert listed() == ['three']
        clock.time.return_value += 1
        assert listed() == ['one', 'two', 'three']


@pytest.mark.asyncio
@pytest.mark.parametrize('race', [False, True])
async def test_pending_source_has_one_conversation_after_rejoin(held, monkeypatch, race):
    monkeypatch.setenv('OMI_V3_OUTLINE_POLICY', 'off')
    monkeypatch.setenv('LLM_GATEWAY_BACKGROUND_OUTLINE_FLEX', 'off')
    monkeypatch.setenv('CONVERSATIONS_V3_TASKS_URL', 'https://tasks.example.test')
    monkeypatch.setenv('FIRST_WEEK_SUMMARY_GUARANTEE_ENABLED', 'false')
    commit, target, _, job, _, _ = held
    user = target.parent.parent
    user.update({'time_zone': 'UTC', 'ai_user_profile': {'profile_text': 'Synthetic.'}})
    target.set(conversations.encode_conversation_for_write(user.id, recording(target.id, DAY, 30, home_hidden=True)))
    job.update({'projection_binding': {'record_origin': True, 'owner_id': user.id}, 'conversation_id': target.id})
    arm = Arm(get_firestore_client(), user, '')
    if race:
        original = builder.commit_projection

        def concurrent(uid, token, recordings, existing, rows, *args, **kwargs):
            assert target.id in recordings and len(rows) == 1
            assert commit(explicit=False).outcome == 'committed'
            return original(uid, token, recordings, existing, rows, *args, **kwargs)

        with monkeypatch.context() as patch:
            patch.setattr(builder, 'commit_projection', concurrent)
            assert (await arm.run(patch))['result'] == 'raced'
    else:
        assert commit(explicit=False).outcome == 'committed'
    assert (await arm.run(monkeypatch))['result'] == 'committed'
    (only,) = arm.coll.stream()
    row = only.to_dict()
    assert only.id == target.id and row['home_list_visible']
    assert not row['v3_pending'] and not row['claims']


def test_deferred_sample_publishes_only_complete_held_counts(held, monkeypatch):
    from prometheus_client import CollectorRegistry
    from database import batch_pipeline_store
    from utils.batch_pipeline.metrics import QueueMetrics

    _, _, _, job, _, _ = held
    store = FirestoreStore(job.parent.id.removesuffix('_jobs'), firestore_client=get_firestore_client())
    now = 1800000000.0
    registry = CollectorRegistry()
    metrics = QueueMetrics(registry)
    metrics._timeliness_visible = True
    metrics._timeliness_expires = float('inf')

    def sample():
        metrics._refresh_deferred_replay(store, now, 60)
        return tuple(
            registry.get_sample_value('omi_batch_timeliness_held_replay_' + name)
            for name in ('units', 'oldest_age_seconds', 'observed_at_seconds', 'sample_capped_total')
        )

    assert sample() == (0, 0, now, 0)
    for name, age, mark, state in (
        ('one', 50, now, 'allowance_held'),
        ('two', 100, now + 60, 'allowance_held'),
        ('expired', 200, now - 86400, 'allowance_held'),
        ('released', 300, now, 'ready'),
        ('future', 400, now + 61, 'allowance_held'),
    ):
        job.parent.document(name).set({'state': state, 'capture_at': now - age, 'local_replay_refused_at': mark})
    assert sample() == (2, 100, now, 0)
    with monkeypatch.context() as patch:
        patch.setattr(batch_pipeline_store, 'REPLAY_SAMPLE_LIMIT', 1)
        assert sample() == (None, None, None, 1)
    job.update({'capture_at': float('nan')})
    assert sample() == (None, None, None, 1)
    job.update({'capture_at': now - 500})
    assert sample() == (2, 500, now, 1)
