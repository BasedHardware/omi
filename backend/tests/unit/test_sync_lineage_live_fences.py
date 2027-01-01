"""Late live speech stays on the original recording across Finish and sync races."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from functools import partial
from unittest.mock import MagicMock

import pytest

from database import conversation_finalization_jobs as jobs
from database import conversations as db
from models.conversation_enums import ConversationStatus
from routers.listen import transcripts
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestoreSnapshot
from tests.unit.test_manual_speaker_assignments import read, world
from tests.unit.test_sync_cross_job_assignment import chunk, intake
from utils.conversations.v3 import triggers
from utils.enrichment import tail_refresh, tail_repair
from utils.sync import processing_hold
from utils.sync.assignment import auto_mergeable


@pytest.mark.parametrize('flag', ['', 'off'])
def test_live_speech_after_sync_fences_an_older_processor(world, monkeypatch, flag):
    monkeypatch.setenv('SYNC_LINEAGE_RESOLVE_ENABLED', flag)
    monkeypatch.setenv('SYNC_LINEAGE_RESOLVE_UID_ALLOWLIST', '')
    store, path, segments = world
    store.rows[path].update(sync_live_target=True, sync_content_revision=1, data_protection_level='standard')
    stale = deepcopy(store.rows[path])
    fresh = dict(segments[0], id='fresh', text='A distinct later synthetic sentence.', start=10, end=12)
    db.update_conversation_segments('u', 'c', [], live_segments=[fresh])
    expected_revision = 2
    assert store.rows[path]['sync_content_revision'] == expected_revision
    assert any(s['id'] == 'fresh' for s in read(world)['transcript_segments'])
    db.update_conversation_segments('u', 'c', [], live_segments=[fresh])
    assert store.rows[path]['sync_content_revision'] == expected_revision  # retry did not change speech
    monkeypatch.setattr(db, 'db', store)
    monkeypatch.setattr(db.firestore, 'transactional', lambda fn: fn)
    monkeypatch.setattr(db, '_sync_conversation_search_index', MagicMock())
    stale['status'] = 'completed'
    assert not db.persist_processing_result_with_lifecycle('u', stale)
    assert any(s['id'] == 'fresh' for s in read(world)['transcript_segments'])


NOW = datetime(2026, 12, 26, tzinfo=timezone.utc)


@pytest.fixture
def capture(world, monkeypatch):
    store, path, segments = world
    store.rows[path].update(
        started_at=NOW,
        created_at=NOW,
        finished_at=NOW + timedelta(seconds=2),
        source='omi',
        client_device_id='pendant',
        data_protection_level='standard',
    )
    monkeypatch.setattr(db, 'db', store)
    monkeypatch.setattr(db, '_sync_conversation_search_index', MagicMock())
    monkeypatch.setattr(transcripts.enrichment, 'owns_runtime', lambda: True)
    monkeypatch.setattr(transcripts.enrichment.users_db, 'first_week_stamp_for', lambda *_: None)
    monkeypatch.setattr(transcripts.enrichment, 'dispatch_binding', lambda **kw: None)
    return store, path, dict(segments[1], id='tail', start=2, end=3, text='New speech during processing.')


def flush(*segments):
    return db.update_conversation_segments(
        'u',
        'c',
        [],
        live_segments=list(segments),
        stage_tail_rewrite=partial(transcripts._stage_tail_rewrite, 'u', 'c'),
    )


def test_normal_flush_before_admission_has_no_extra_write_or_sync_ownership(world, capture):
    store, path, fresh = capture
    flush(fresh)
    assert read(world)['transcript_segments'][-1]['text'].endswith(fresh['text'])
    assert not store.rows[path].get('sync_content_revision')
    assert not store.rows[path].get('sync_live_target')
    assert not auto_mergeable(store.rows[path])
    assert [key for tx in store.transactions for key, _ in tx.updates + tx.sets] == [path]


@pytest.mark.parametrize('synced', [False, True])
def test_live_speech_fences_running_job_and_replays_latest_once(world, capture, synced):
    store, path, fresh = capture
    if synced:
        intake(store, chunk('upload', NOW.timestamp() + 15), target_id='c')
    job = store.collection(jobs.FINALIZATION_JOBS_COLLECTION).document('job')
    store.rows[job.path] = dict(
        uid='u',
        conversation_id='c',
        status='leased',
        dispatch_generation=1,
        lease_epoch=2,
        finalization_revision=1,
        fanout_status='pending',
        worker_claim_count=1,
        lease_counts_worker_attempt=True,
    )
    store.rows[path].update(status='processing', finalization_job_id='job', finalization_revision=1)
    stale = deepcopy(store.rows[path])
    before = stale.get('sync_content_revision')
    flush(fresh)
    revision = (before or 0) + 1
    assert store.rows[path]['sync_content_revision'] == revision
    assert store.rows[path]['sync_live_target'] and not auto_mergeable(store.rows[path])
    flush(fresh)
    assert store.rows[path]['sync_content_revision'] == revision
    stale['status'] = 'completed'
    assert not db.persist_processing_result_with_lifecycle('u', stale)
    assert store.rows[path]['status'] == 'processing'
    assert jobs.defer_sync_revision_fence('job', 1, 2, before, firestore_client=store)
    assert not jobs.defer_sync_revision_fence('job', 1, 2, before, firestore_client=store)
    assert store.rows[job.path]['sync_revision_redispatch_count'] == 1
    assert store.rows[job.path]['worker_claim_count'] == 0
    assert all(key[0] != transcripts.enrichment.COLLECTION for key in store.rows)
    current = read(world)
    assert any(s['text'].endswith(fresh['text']) for s in current['transcript_segments'])
    assert db.persist_processing_result_with_lifecycle('u', dict(current, status='completed'))


@pytest.mark.parametrize('checkpoint', [False, True])
def test_completed_tail_and_refresh_commit_together_even_if_wake_fails(world, capture, monkeypatch, checkpoint):
    store, path, fresh = capture
    store.rows[path]['status'] = 'completed'
    if checkpoint:
        store.rows[path]['end_checkpoint_at'] = NOW + timedelta(seconds=5)
    wake = MagicMock(side_effect=TimeoutError())
    monkeypatch.setattr(transcripts.FirestoreEnrichmentOutbox, '_can_wake', lambda *a, **kw: True)
    monkeypatch.setattr(transcripts.FirestoreEnrichmentOutbox, 'wake', wake)
    key = (transcripts.enrichment.COLLECTION, transcripts.enrichment.key('u', 'c'))
    flush(fresh)
    wake.assert_called_once()
    assert store.rows[key]['summary_lane'] == 'live'
    assert store.rows[key]['due_at'] == store.rows[key]['latest_pending_at'] + 10
    assert store.rows[key]['version'] == 1
    assert store.rows[path]['sync_content_revision'] == 1
    assert store.rows[path].get('end_tail_revision') == (1 if checkpoint else None)
    assert not auto_mergeable(store.rows[path])
    assert read(world)['transcript_segments'][-1]['text'].endswith(fresh['text'])
    assert any(tx.sets and tx.sets[0][0] == key and tx.updates[0][0] == path for tx in store.transactions)
    flush(fresh)
    assert store.rows[key]['version'] == 1
    assert store.rows[path]['sync_content_revision'] == 1
    wake.assert_called_once()
    flush(dict(fresh, id='more', start=3, end=4, text='A second tail.'))
    assert store.rows[key]['version'] == 2
    assert store.rows[path]['sync_content_revision'] == 2
    wake.assert_called_once()


def test_short_tail_on_synced_target_refreshes_once_after_automatic_completion(world, capture):
    store, path, fresh = capture
    intake(store, chunk('upload', NOW.timestamp() + 15), target_id='c')
    row = store.rows[path]
    row['status'] = 'completed'
    row[processing_hold.FIELD] = processing_hold.completion_patch(row, processing_hold.content_snapshot(row))
    flush(fresh)
    flush(fresh)
    obligation = store.rows[(transcripts.enrichment.COLLECTION, transcripts.enrichment.key('u', 'c'))]
    assert obligation['version'] == 1
    current = read(world)
    assert processing_hold.admission(current, obligation, now=obligation['due_at']) == ('ready', None)
    current[processing_hold.FIELD] = processing_hold.completion_patch(
        current, processing_hold.content_snapshot(current)
    )
    assert processing_hold.admission(current, obligation, now=obligation['due_at'] + 1) == ('unchanged', None)
    store.rows[path][processing_hold.FIELD] = current[processing_hold.FIELD]
    flush(dict(fresh, id='later', start=4, end=5))
    assert processing_hold.admission(read(world), obligation, now=obligation['due_at'] + 601) == ('late_cap', None)


@pytest.mark.parametrize('checkpoint', [False, True])
@pytest.mark.parametrize('failure', [TimeoutError, RuntimeError])
def test_staging_failure_saves_speech_and_recovers_one_refresh(world, capture, monkeypatch, checkpoint, failure):
    store, path, fresh = capture
    store.rows[path].update(status='completed', summary_output_present=True)
    if checkpoint:
        store.rows[path]['end_checkpoint_at'] = NOW + timedelta(seconds=5)
    ref = tail_repair.marker(store, 'u', 'c')
    key = (transcripts.enrichment.COLLECTION, transcripts.enrichment.key('u', 'c'))
    metric = MagicMock()
    monkeypatch.setattr(tail_repair, 'REPAIRS', metric)
    fail = MagicMock(side_effect=failure())
    with monkeypatch.context() as patch:
        patch.setattr(transcripts.FirestoreEnrichmentOutbox, 'enqueue', fail)
        flush(fresh)
        initial = store.rows[path][tail_refresh.PENDING]
        flush(fresh)
        assert fail.call_count == 1
        flush(dict(fresh, id='more', start=3, end=4, text='A second tail.'))
        assert fail.call_count == 2
        assert key not in store.rows
        assert store.rows[path]['sync_content_revision'] == 2
        pending = deepcopy(store.rows[ref.path])
        assert pending['uid'] == 'u' and pending[tail_refresh.PENDING] == initial
        assert set(pending) == {
            'uid',
            'conversation_id',
            'finalization_owner_epoch',
            tail_refresh.PENDING,
            tail_repair.RETRY_AT,
            tail_repair.LATEST_AT,
        }
        assert any(tx.sets and tx.sets[0][0] == ref.path and tx.updates[0][0] == path for tx in store.transactions)
        words = ' '.join(s['text'] for s in read(world)['transcript_segments'])
        assert words.count(fresh['text']) == words.count('A second tail.') == 1
        now = pending[tail_repair.RETRY_AT] + 300
        with pytest.raises(failure):
            tail_repair.repair(store, ref, now)
        assert store.rows[ref.path] == pending
        assert metric.labels.return_value.inc.call_count == 2
    wake = MagicMock(side_effect=TimeoutError())
    monkeypatch.setattr(transcripts.FirestoreEnrichmentOutbox, '_can_wake', lambda *a, **kw: True)
    monkeypatch.setattr(transcripts.FirestoreEnrichmentOutbox, 'wake', wake)
    assert tail_repair.repair(store, ref, now)
    assert tail_repair.repair(store, ref, now)
    wake.assert_called_once()
    assert [call.kwargs['outcome'] for call in metric.labels.call_args_list] == ['pending', 'pending', 'recovered']
    assert ref.path not in store.rows and not store.rows[path][tail_refresh.PENDING]
    assert store.rows[key]['version'] == 1 and tail_refresh.pending(store.rows[key])
    assert store.rows[key]['latest_pending_at'] == pending[tail_repair.RETRY_AT]


@pytest.mark.parametrize(
    'case', ['missing', 'deleted', 'merged', 'tombstone', 'account', 'go', 'epoch', 'private', 'v3']
)
def test_repair_cannot_cross_owner_or_privacy_fences(capture, monkeypatch, case):
    store, path, fresh = capture
    store.rows[path]['status'] = 'completed'
    ref = tail_repair.marker(store, 'u', 'c')
    with monkeypatch.context() as patch:
        patch.setattr(transcripts.FirestoreEnrichmentOutbox, 'enqueue', MagicMock(side_effect=TimeoutError()))
        flush(fresh)
    now = store.rows[ref.path][tail_repair.RETRY_AT] + 1
    if case == 'missing':
        del store.rows[path]
    elif case == 'tombstone':
        store.rows['users', 'u', 'deleted_conversations', 'c'] = {}
    elif case == 'account':
        store.rows['account_deletions', 'u'] = {'wipe_status': 'deleting'}
    else:
        store.rows[path].update(
            {
                'deleted': {'deleted': True},
                'merged': {'sync_merged_into': 'other'},
                'private': {'processing_state': 'local_pending'},
                'go': {'finalization_owner_epoch': 2, 'finalization_engine': 'go'},
                'epoch': {'finalization_owner_epoch': 2, 'finalization_engine': 'python'},
                'v3': {'v3_derived': True},
            }[case]
        )
    assert tail_repair.repair(store, ref, now)
    assert all(k[0] != transcripts.enrichment.COLLECTION for k in store.rows)


@pytest.mark.parametrize('case', ['account', 'tombstone', 'permission', 'missing', 'deleted', 'go', 'epoch'])
def test_second_transaction_rechecks_authority_before_any_fallback_write(capture, monkeypatch, case):
    from database.conversation_effect_fence import ConversationEffectFenced

    store, path, fresh = capture
    store.rows[path]['status'] = 'completed'

    def refuse(*args, **kwargs):
        if case == 'permission':
            raise PermissionError()
        if case == 'account':
            store.rows['account_deletions', 'u'] = {'wipe_status': 'deleting'}
        elif case == 'tombstone':
            store.rows['users', 'u', 'deleted_conversations', 'c'] = {}
            store.rows[path]['status'] = 'processing'
        elif case == 'missing':
            del store.rows[path]
        elif case == 'deleted':
            store.rows[path]['deleted'] = True
        else:
            store.rows[path].update(finalization_owner_epoch=2, finalization_engine='go' if case == 'go' else 'python')
        raise TimeoutError()

    monkeypatch.setattr(transcripts.FirestoreEnrichmentOutbox, 'enqueue', refuse)
    with pytest.raises(PermissionError if case == 'permission' else ConversationEffectFenced):
        flush(fresh)
    assert not any(tx.updates or tx.sets for tx in store.transactions)
    assert all(k[0] != transcripts.enrichment.COLLECTION for k in store.rows)


def test_lost_commit_ack_replays_speech_once_without_a_repair_marker(world, capture, monkeypatch):
    store, path, fresh = capture
    store.rows[path]['status'] = 'completed'
    run = db.run_preloaded_transactional

    def lose_ack(client, operation, *args):
        result = run(client, operation, *args)
        if not args:
            raise TimeoutError()
        return result

    monkeypatch.setattr(db, 'run_preloaded_transactional', lose_ack)
    flush(fresh)
    key = (transcripts.enrichment.COLLECTION, transcripts.enrichment.key('u', 'c'))
    assert store.rows[key]['version'] == store.rows[path]['sync_content_revision'] == 1
    assert tail_repair.marker(store, 'u', 'c').path not in store.rows
    assert ' '.join(s['text'] for s in read(world)['transcript_segments']).count(fresh['text']) == 1


@pytest.mark.parametrize('newer', ['enqueue', 'save'])
def test_pending_refresh_superseded_by_new_speech_or_successful_save(world, capture, monkeypatch, newer):
    store, path, fresh = capture
    store.rows[path].update(status='completed', summary_output_present=True)
    ref = tail_repair.marker(store, 'u', 'c')
    key = (transcripts.enrichment.COLLECTION, transcripts.enrichment.key('u', 'c'))
    with monkeypatch.context() as patch:
        patch.setattr(transcripts.FirestoreEnrichmentOutbox, 'enqueue', MagicMock(side_effect=TimeoutError()))
        flush(fresh)
    now = store.rows[ref.path][tail_repair.RETRY_AT] + 1
    if newer == 'enqueue':
        flush(dict(fresh, id='more', start=3, end=4, text='A second tail.'))
    else:
        store.rows[key] = {'lease_until': now + 60, 'version': 2}
        assert not tail_repair.repair(store, ref, now)
        assert db.persist_processing_result_with_lifecycle(
            'u', dict(read(world), structured={'overview': 'All speech'})
        )
    assert tail_repair.repair(store, ref, now + 120)
    assert store.rows[key]['version'] == (1 if newer == 'enqueue' else 2)
    assert ref.path not in store.rows and not store.rows[path][tail_refresh.PENDING]


@pytest.mark.parametrize('existing', [False, True])
def test_pending_refresh_preserves_first_summary_deadline(capture, monkeypatch, existing):
    from types import SimpleNamespace

    store, path, fresh = capture
    store.rows[path]['status'] = 'completed'
    key = (transcripts.enrichment.COLLECTION, transcripts.enrichment.key('u', 'c'))
    ref = tail_repair.marker(store, 'u', 'c')
    first = NOW.timestamp()
    now = first
    monkeypatch.setattr(transcripts, 'time', SimpleNamespace(time=lambda: now))
    if existing:
        flush(fresh)
        row = store.rows[key]
        deadline = row['summary_deadline_at']
        row['tail_starts'] = [now - i for i in range(12)]
    with monkeypatch.context() as patch:
        patch.setattr(transcripts.FirestoreEnrichmentOutbox, 'enqueue', MagicMock(side_effect=TimeoutError()))
        if existing:
            now += 100
        flush(dict(fresh, id='more', start=3, end=4, text='A second tail.'))
        now += 180
        flush(dict(fresh, id='last', start=4, end=5, text='More speech.'))
    assert tail_repair.repair(store, ref, now + 300)
    row = store.rows[key]
    assert row['first_pending_at'] == first
    if existing:
        assert row['summary_deadline_at'] == deadline
    assert row['due_at'] <= row['summary_deadline_at'] <= first + 120
    assert tail_refresh.admit(row, now + 300) is None


@pytest.mark.parametrize('day', [True, False])
def test_old_pending_marker_preserves_lease_and_newer_tail_limits(capture, monkeypatch, day):
    store, path, fresh = capture
    store.rows[path].update(status='completed', summary_output_present=True)
    key = (transcripts.enrichment.COLLECTION, transcripts.enrichment.key('u', 'c'))
    ref = tail_repair.marker(store, 'u', 'c')
    flush(fresh)
    with monkeypatch.context() as patch:
        patch.setattr(transcripts.FirestoreEnrichmentOutbox, 'enqueue', MagicMock(side_effect=TimeoutError()))
        flush(dict(fresh, id='more', start=3, end=4, text='A second tail.'))
    now = store.rows[ref.path][tail_repair.RETRY_AT] + 3 * 86400
    starts = [now - 5000 + i * 400 for i in range(12)] if day else [now - 1000 + i * 50 for i in range(6)]
    cap = starts[0] + (86400 if day else 1800)
    row = store.rows[key]
    row.update(tail_starts=starts, latest_pending_at=now - 1, lease_until=now + 700, due_at=cap)
    before = deepcopy(row)
    assert not tail_repair.repair(store, ref, now)
    assert store.rows[key] == before
    assert tail_repair.repair(store, ref, now + 701)
    row = store.rows[key]
    assert row['tail_starts'] == starts and row['latest_pending_at'] == now - 1
    assert row['due_at'] == cap
    assert tail_refresh.admit(row, now + 701).deferred
    assert row['due_at'] == cap


@pytest.mark.parametrize('checkpoint', [False, True])
@pytest.mark.parametrize('synced', [False, True])
@pytest.mark.parametrize(
    'extra',
    [
        {'record_lane_owner': 'batch_live_v1'},
        {'recording': True, 'record_lane_owner': 'batch_live_v1'},
        {'v3_derived': True},
        {'deleted': True},
        {'sync_merged_into': 'other'},
        {'finalization_engine': 'go', 'finalization_owner_epoch': 1},
    ],
)
def test_no_new_ownership_for_other_lanes(capture, monkeypatch, extra, checkpoint, synced):
    store, path, fresh = capture
    monkeypatch.setattr(triggers, 'changed', MagicMock())
    row = store.rows[path]
    row.update(status='completed', **extra)
    if checkpoint:
        row['end_checkpoint_at'] = NOW + timedelta(seconds=5)
    if synced:
        row.update(sync_live_target=True, sync_content_revision=3)
    flush(fresh)
    assert store.rows[path].get('sync_content_revision') == (3 if synced else None)
    assert bool(store.rows[path].get('sync_live_target')) is synced
    assert 'end_tail_revision' not in store.rows[path]
    assert all(key[0] != transcripts.enrichment.COLLECTION for key in store.rows)


@pytest.mark.parametrize('checkpoint', [False, True])
def test_recording_retains_checkpoint_marker_without_python_notes(capture, monkeypatch, checkpoint):
    store, path, fresh = capture
    monkeypatch.setattr(triggers, 'changed', MagicMock())
    store.rows[path].update(status='completed', recording=True)
    if checkpoint:
        store.rows[path]['end_checkpoint_at'] = NOW + timedelta(seconds=5)
    flush(fresh)
    assert store.rows[path].get('sync_content_revision') == (1 if checkpoint else None)
    assert store.rows[path].get('end_tail_revision') == (1 if checkpoint else None)
    assert not store.rows[path].get('sync_live_target')
    assert all(key[0] != transcripts.enrichment.COLLECTION for key in store.rows)


@pytest.mark.parametrize('changed', [True, False])
def test_inline_admission_reports_the_claimed_version_without_storing_the_report(capture, monkeypatch, changed):
    store, path, fresh = capture
    if changed:
        flush(fresh)
    monkeypatch.setattr(StrictFirestoreSnapshot, 'update_time', NOW + timedelta(seconds=int(changed)), raising=False)
    report = {'source_updated_at': NOW}
    assert db.claim_conversation_status(
        'u',
        'c',
        ConversationStatus.in_progress,
        ConversationStatus.processing,
        extra_updates={db.CLIENT_PROCESSING_BIND_REPORT_KEY: report},
    )
    assert report['source_changed'] is changed
    assert db.CLIENT_PROCESSING_BIND_REPORT_KEY not in store.rows[path]


def test_replaying_pre_end_words_with_post_end_speech_does_not_trigger_a_rewrite(capture):
    store, path, fresh = capture
    flush(fresh)
    store.rows[path].update(status='completed', end_checkpoint_at=NOW + timedelta(seconds=4))
    flush(fresh, dict(fresh, id='new', start=5, end=6, text='After the checkpoint.'))
    assert store.rows[path]['sync_content_revision'] == 1
    assert not store.rows[path].get('end_tail_revision')
    assert all(key[0] != transcripts.enrichment.COLLECTION for key in store.rows)


def test_metadata_write_during_processing_does_not_spend_a_retry(world, capture):
    store, path, _ = capture
    store.rows[path].update(status='processing', sync_live_target=True, sync_content_revision=4)
    db.update_conversation_segments(
        'u',
        'c',
        [dict(world[2][0], translations=[])],
        segment_update_fields=('translations',),
    )
    assert store.rows[path]['sync_content_revision'] == 4


@pytest.mark.parametrize(
    'blocked',
    [
        {'discarded': True},
        {'is_locked': True},
        {'processing_state': 'local_pending'},
        {'listen_finalization_requires_byok': True},
        {'terminal_no_derived_effects': True},
    ],
)
def test_finalized_speech_does_not_dispatch_blocked_rows(capture, blocked):
    store, path, fresh = capture
    store.rows[path].update(status='completed', **blocked)
    flush(fresh)
    assert all(key[0] != transcripts.enrichment.COLLECTION for key in store.rows)


@pytest.mark.parametrize(
    'span,spacing,duration,starts_expected,saves_expected',
    [
        (1800, 5, 0.25, 1, 1),
        (1800, 11, 0.25, 2, 2),
        (1800, 15, 8, 2, 1),
        (1800, 30, 8, 3, 3),
        (7200, 60, 8, 4, 4),
        (7200, 360, 8, 7, 7),
    ],
)
def test_completed_live_stream_refreshes_latest_once_after_quiet(
    world, capture, monkeypatch, span, spacing, duration, starts_expected, saves_expected
):
    """Run actual writes, lease decisions, revision fences and acks on a simulated clock."""
    from collections import deque
    from types import SimpleNamespace

    from database.outbox import Outcome
    from database.outbox_firestore import FirestoreEnrichmentOutbox
    from utils.enrichment.admission import SyncConversationPersistenceFenced
    from utils.enrichment.consumer import EnrichmentConsumer

    store, path, fresh = capture
    store.rows[path].update(status='completed', summary_output_present=True)
    key = transcripts.enrichment.key('u', 'c')
    obligation = (transcripts.enrichment.COLLECTION, key)
    arrivals = deque(range(0, span, spacing))
    tasks, starts, saves = deque(), [], []
    origin = NOW.timestamp()

    def mutate(row_id, operation, **kwargs):
        assert row_id == key
        new, result = operation(deepcopy(store.rows.get(obligation)))
        assert new is not None
        store.rows[obligation] = new
        return result

    worker = FirestoreEnrichmentOutbox(
        store, privacy_blocked=lambda *_: False, create_wake=lambda _, token, due: tasks.append((due - origin, token))
    )
    monkeypatch.setenv('ENRICHMENT_MAX_AGE_HOURS', '0')
    monkeypatch.setenv('DEMAND_PROCESSING_ENABLED', 'false')
    monkeypatch.setattr(transcripts.enrichment, 'mutate_row', mutate)
    monkeypatch.setattr(transcripts, 'FirestoreEnrichmentOutbox', lambda client: worker)
    monkeypatch.setattr(transcripts, 'time', SimpleNamespace(time=lambda: origin + now))
    monkeypatch.setattr(db, 'get_conversation_raw_snapshot', lambda *a, **kw: read(world))

    def speak():
        nonlocal now
        now = arrivals.popleft()
        segment = dict(fresh, id=f'seg-{now}', text=f'Word {now}.', start=now + 2, end=now + 2 + spacing)
        flush(segment)
        if now % 5 == 0:
            flush(segment)  # replay the same delivery
        assert store.rows[path]['sync_content_revision'] == 1 + now // spacing

    def summarize(uid, cid, language):
        starts.append(now)
        assert consumer.run_push(key, token, now=origin + now).outcome == Outcome.BUSY
        snapshot = read(world)
        finish = now + duration
        while arrivals and arrivals[0] <= finish:
            speak()
        snapshot['structured'] = {'overview': 'Synthetic notes'}
        if not db.persist_processing_result_with_lifecycle(uid, snapshot):
            raise SyncConversationPersistenceFenced('late speech')
        saves.append(snapshot['sync_content_revision'])
        return snapshot

    consumer = EnrichmentConsumer(worker, process=summarize)
    while arrivals or tasks:
        if arrivals and (not tasks or arrivals[0] <= tasks[0][0]):
            speak()
        else:
            now, token = tasks.popleft()
            result = consumer.run_push(key, token, now=origin + now)
            assert result.outcome in (Outcome.DONE, Outcome.DISCARDED, Outcome.DEFERRED)
            assert consumer.run_push(key, token, now=origin + now).outcome == Outcome.STALE
    words = range(0, span, spacing)
    text = ' '.join(segment['text'] for segment in read(world)['transcript_segments'])
    assert all(text.count(f'Word {at}.') == 1 for at in words)
    assert (len(starts), len(saves)) == (starts_expected, saves_expected)
    assert saves.count(len(words)) == 1 and store.rows[obligation]['dormant']
    assert all(b - a >= duration for a, b in zip(starts, starts[1:]))


@pytest.mark.parametrize('action', ['reprocess', 'merge'])
async def test_user_request_uses_latest_words_immediately_during_tail_cap(world, capture, monkeypatch, action):
    from importlib import import_module
    from fastapi import BackgroundTasks
    from database import conversation_merge_jobs, processing_attention, review_overlay_merge
    from routers import conversations as route
    from utils.conversations import merge_conversations as merge
    from utils.enrichment import tail_refresh
    from utils import notification_dispatch

    store, path, fresh = capture
    store.rows[path].update(status='completed', language='en', structured={'overview': 'First summary'})
    flush(fresh)
    debt = store.rows[(transcripts.enrichment.COLLECTION, transcripts.enrichment.key('u', 'c'))]
    now = debt['latest_pending_at']
    debt['tail_starts'] = [now - 5000 + i * 400 for i in range(12)]
    assert tail_refresh.admit(debt, now + 600).window == '24h'
    cap_until = debt['due_at']
    assert cap_until == now - 5000 + 86400

    def get_row(uid, cid, **kwargs):
        row = read((store, (*path[:-1], cid), []))
        # StrictFirestore leaves the Firestore DELETE_FIELD sentinel on this cleared projection.
        row.pop('client_processing', None)
        return row

    seen = []

    def summarize(uid, language, conversation, **kwargs):
        seen.append(conversation.id)
        assert fresh['text'] in ' '.join(s.text for s in conversation.transcript_segments)
        conversation.structured.overview = 'Updated summary'
        conversation.status = ConversationStatus.completed
        assert db.persist_processing_result_with_lifecycle(uid, conversation.model_dump())
        if kwargs.get('speaker_receipt_observer'):
            kwargs['speaker_receipt_observer'](True)
        return conversation

    monkeypatch.setattr(route, '_get_valid_conversation_by_id', get_row)
    if action == 'reprocess':
        monkeypatch.setattr(processing_attention, 'db', store)
        monkeypatch.setattr(route, 'process_conversation', summarize)
        target = route.reprocess_conversation(conversation_id='c', uid='u', source='omi').id
    else:
        store.rows[(*path[:-1], 'other')] = dict(
            id='other',
            status='completed',
            language='en',
            source='omi',
            created_at=NOW,
            started_at=NOW + timedelta(seconds=10),
            finished_at=NOW + timedelta(seconds=11),
            transcript_segments=[dict(fresh, id='other-word', start=0, end=1, text='Second recording.')],
        )
        monkeypatch.setattr(conversation_merge_jobs, 'get_firestore_client', lambda: store)
        monkeypatch.setattr(db, 'get_conversation', get_row)
        monkeypatch.setattr(
            db,
            'upsert_conversation_with_lifecycle',
            lambda uid, row: store.rows.update({(*path[:-1], row['id']): db.encode_conversation_for_write(uid, row)}),
        )
        monkeypatch.setattr(
            import_module('utils.conversations.process_conversation'), 'process_conversation', summarize
        )
        monkeypatch.setattr(merge, '_collect_all_photos', lambda *_: [])
        monkeypatch.setattr(merge, '_copy_audio_chunks_for_merge', lambda *a, **kw: [])
        monkeypatch.setattr(merge, '_keep_touched_tasks', lambda *_: [])
        monkeypatch.setattr(merge, 'canonical_intake_is_fenced', lambda: False)
        monkeypatch.setattr(merge, '_delete_conversation_and_related_data', lambda *a, **kw: None)
        monkeypatch.setattr(merge.conversation_tombstones, 'is_deleted', lambda *a, **kw: False)
        monkeypatch.setattr(route.lifecycle_service.merge_jobs, 'regional_pack_paths', lambda *a, **kw: set())
        monkeypatch.setattr(review_overlay_merge, 'transfer', lambda *a, **kw: False)
        monkeypatch.setattr(notification_dispatch, 'dispatch_merge_completed', lambda *_: None)
        tasks = BackgroundTasks()
        response = route.merge_conversations(
            route.MergeConversationsRequest(conversation_ids=['c', 'other'], reprocess=True), tasks, 'u'
        )
        target = response.merged_conversation_id
        await tasks()
    assert seen == [target]
    saved = get_row('u', target)
    assert saved['status'] == 'completed'
    text = ' '.join(s['text'] for s in saved['transcript_segments'])
    assert text.count(fresh['text']) == 1
    if action == 'merge':
        assert 'Second recording.' in text
    assert debt['due_at'] == cap_until
