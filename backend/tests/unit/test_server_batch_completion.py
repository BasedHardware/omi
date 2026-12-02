"""Strict ordering and generation guards for the zero-preview terminal commit.

Rollback, real transforms and retry semantics are covered by the emulator
suite; StrictFirestore deliberately does not approximate those boundaries.
"""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import pytest

from database import conversation_finalization_jobs as jobs
from database import conversations_v3
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from utils.conversations import lifecycle
from utils.conversations.v3.finish_stamp import FINALIZATION_JOB_PATH, FINISH_STAMP_FIELD

UID, CID, JOB = 'owner', 'capture', 'job'
ROW = ('users', UID, 'conversations', CID)
JOB_ROW = (jobs.FINALIZATION_JOBS_COLLECTION, JOB)
NOW = datetime(2026, 11, 5, tzinfo=timezone.utc)


def capture():
    return {
        'id': CID,
        'status': 'processing',
        'record_lane_owner': 'batch_live_v1',
        'external_data': {'server_batch_only': True, 'recording_session_id': 'session'},
        'private_cloud_sync_enabled': True,
        'data_protection_level': 'standard',
        'finalization_job_id': JOB,
        'finalization_revision': 3,
        'transcript_segments': [],
    }


def job():
    return {
        'uid': UID,
        'conversation_id': CID,
        'status': 'leased',
        'dispatch_generation': 2,
        'lease_epoch': 4,
        'finalization_revision': 3,
        'fanout_status': 'pending',
    }


def complete(db, admitted=None, generation=2, epoch=4):
    return jobs._complete_server_batch_capture_txn(
        db.transaction(),
        db.collection(jobs.FINALIZATION_JOBS_COLLECTION).document(JOB),
        db.document('/'.join(ROW)),
        UID,
        CID,
        admitted or capture(),
        generation,
        epoch,
        NOW,
    )


@pytest.mark.parametrize('gate,seconds', [('on', 7200), ('off', 600)])
def test_atomic_terminal_preserves_relevance_and_replay_does_not_repeat_delta(monkeypatch, gate, seconds):
    monkeypatch.setenv('HOME_TRANSCRIPTION_PRESENTATION_GATE', gate)
    monkeypatch.setenv('HOME_TRANSCRIPTION_DEADLINE_SECONDS', str(seconds))
    prior = {'verdict': 'keep', 'decided_by': 'user', 'reason': 'restored', 'trigger': 'user_restore'}
    row = {**capture(), 'relevance_decision': prior}
    db = StrictFirestore({ROW: row, JOB_ROW: job()})
    delta = Mock()
    monkeypatch.setattr(jobs, '_record_projection_delta', delta)
    assert complete(db) == 'completed'
    assert db.rows[ROW]['status'] == db.rows[JOB_ROW]['status'] == 'completed'
    assert db.rows[ROW]['relevance_decision'] == prior
    assert db.rows[ROW]['transcript_segments'] == []
    assert db.rows[ROW]['home_transcription_pending_at'] == NOW
    deadline = NOW + timedelta(seconds=seconds)
    assert db.rows[ROW]['home_transcription_deadline_at'] == deadline
    terminal = db.rows[JOB_ROW]
    assert terminal['fanout_status'] == 'completed'
    assert terminal['fanout_lease_epoch'] == 4
    assert terminal['terminal_outcome'] == 'success'
    assert terminal['finalization_outcome'] == 'server_batch_capture'
    assert terminal['fanout_key'] == 'conversation:capture:finalization:3'
    assert complete(db) == 'completed'
    assert not db.transactions[-1].has_written
    assert db.rows[ROW]['home_transcription_deadline_at'] == deadline
    delta.assert_called_once_with(db.transactions[0], None, job(), leased=-1, completed=1, success=1)
    assert jobs._mark_finalization_completed_txn(
        db.transaction(), db.collection(jobs.FINALIZATION_JOBS_COLLECTION).document(JOB), 2, 4, NOW
    )  # Existing outer worker acknowledgement remains an idempotent no-op.
    assert not db.transactions[-1].has_written


@pytest.mark.parametrize(
    'recording,trigger,manual',
    [
        (True, 'client_finalize', True),
        (True, 'capture_end', False),
        (True, None, False),
        (False, 'client_finalize', False),
    ],
)
def test_zero_preview_terminal_preserves_explicit_v3_end_as_inert_provenance(recording, trigger, manual):
    row = {**capture(), 'recording': recording, 'finished_at': NOW, 'record_audio_closed': True}
    leased = {**job(), 'force_process': True}
    if trigger is not None:
        leased['processing_trigger'] = trigger
    db = StrictFirestore({ROW: row, JOB_ROW: leased})

    from config.record_audio import require_record_audio_barrier

    with pytest.raises(ValueError, match='barrier not closed'):
        require_record_audio_barrier(db.rows[ROW])
    result = complete(db, row)
    # SCA-4489: the transaction reports its committed server manual-end marker privately; the public
    # complete_server_batch_capture still answers 'completed'.
    expected = 'completed_manual_end' if db.rows[ROW].get('v3_manual_end_requested') is True else 'completed'
    assert result == expected
    assert require_record_audio_barrier(db.rows[ROW])['finished_at'] == NOW
    assert db.rows[ROW].get('v3_native_manual_stop') == (
        {'job_id': JOB, 'revision': 3, 'finished_at': NOW} if manual else None
    )
    assert 'v3_manual_end' not in db.rows[ROW]
    assert 'v3_pending' not in db.rows[ROW]
    assert complete(db, row) == expected
    assert not db.transactions[-1].has_written


def test_terminal_stamps_relevance_from_current_snapshot():
    db = StrictFirestore({ROW: capture(), JOB_ROW: job()})
    assert complete(db) == 'completed'
    decision = db.rows[ROW]['relevance_decision']
    assert decision['verdict'] == 'keep'
    assert decision['trigger'] == 'lifecycle_terminal'


@pytest.mark.parametrize('generation,epoch', [(1, 4), (2, 3), (3, 5)])
@pytest.mark.parametrize('terminal', [False, True])
def test_old_generation_or_lease_cannot_write_or_replay(generation, epoch, terminal):
    db = StrictFirestore({ROW: capture(), JOB_ROW: job()})
    if terminal:
        assert complete(db) == 'completed'
    before = deepcopy(db.rows)
    assert complete(db, generation=generation, epoch=epoch) == 'lease_conflict'
    assert db.rows == before
    assert not db.transactions[-1].has_written


@pytest.mark.parametrize(
    'change',
    [
        {'private_cloud_sync_enabled': False},
        {'uses_custom_stt': True},
        {'deleted': True},
        {'discarded': True},
        {'is_locked': True},
        {'data_protection_level': 'e2ee'},
        {'record_lane_owner': 'legacy_final_pass_v1'},
        {'external_data': {'server_batch_only': False}},
        {'external_data': {'server_batch_only': True, 'recording_session_id': 'successor'}},
        {'server_batch_only': True},
        {'finalization_job_id': 'successor'},
        {'finalization_revision': 4},
        {'status': 'in_progress'},
        {'status': 'completed'},
    ],
)
def test_current_capture_guard_fences_without_completing_conversation(monkeypatch, change):
    row = {**capture(), **change}
    db = StrictFirestore({ROW: row, JOB_ROW: job()})
    delta = Mock()
    monkeypatch.setattr(jobs, '_record_projection_delta', delta)
    assert complete(db) == 'fenced'
    assert db.rows[ROW] == row
    assert db.rows[JOB_ROW]['terminal_outcome'] == 'stale'
    assert db.rows[JOB_ROW]['fanout_status'] == 'fenced'
    assert complete(db) == 'fenced'
    assert not db.transactions[-1].has_written
    delta.assert_called_once_with(db.transactions[0], None, job(), leased=-1, completed=1, stale=1)


@pytest.mark.parametrize(
    'change',
    [
        {'uid': 'other'},
        {'conversation_id': 'other'},
        {'finalization_revision': 5},
        {'finalization_revision': None},
    ],
)
def test_immutable_job_binding_guard(change):
    db = StrictFirestore({ROW: capture(), JOB_ROW: {**job(), **change}})
    assert complete(db) == 'fenced'
    assert db.rows[ROW]['status'] == 'processing'


@pytest.mark.parametrize('missing', [ROW, JOB_ROW])
def test_missing_owner_is_not_success(missing):
    rows = {ROW: capture(), JOB_ROW: job()}
    rows.pop(missing)
    db = StrictFirestore(rows)
    assert complete(db) == ('missing' if missing == JOB_ROW else 'fenced')
    assert ROW not in db.rows or db.rows[ROW]['status'] == 'processing'


@pytest.mark.parametrize(
    'change', [{'fanout_status': 'pending'}, {'finalization_outcome': 'fenced'}, {'status': 'dead_letter'}]
)
def test_other_terminal_is_not_a_server_batch_replay(change):
    db = StrictFirestore({ROW: capture(), JOB_ROW: job()})
    assert complete(db) == 'completed'
    db.rows[JOB_ROW].update(change)
    before = deepcopy(db.rows)
    assert complete(db) != 'completed'
    assert db.rows == before


def test_lifecycle_effects_run_after_commit_and_on_same_generation_replay(monkeypatch):
    db = StrictFirestore({ROW: capture(), JOB_ROW: job()})
    monkeypatch.setattr(jobs.firestore, 'transactional', lambda fn: fn)
    calls = []

    def observe(name):
        def effect(*args, **kwargs):
            assert db.rows[ROW]['status'] == db.rows[JOB_ROW]['status'] == 'completed'
            calls.append(name)

        return effect

    monkeypatch.setattr(jobs, 'stop_quiet_check_for_conversation', observe('quiet'))
    monkeypatch.setattr(jobs, 'invalidate_people_stats_cache', observe('people'))
    monkeypatch.setattr(jobs.conversations_db, 'serving_for', lambda *args: True)
    monkeypatch.setattr(jobs.conversations_db, 'sync_conversation_search_index_public', observe('search'))
    for _ in range(2):
        assert (
            lifecycle.complete_server_batch_capture(UID, CID, capture(), JOB, 2, 4, firestore_client=db) == 'completed'
        )
    assert calls == ['quiet', 'people', 'search'] * 2


@pytest.mark.parametrize('failure', ['fenced', 'abort'])
def test_failed_transaction_publishes_no_effects(monkeypatch, failure):
    db = StrictFirestore({ROW: {**capture(), 'discarded': True}, JOB_ROW: job()})

    def transactional(fn):
        def run(*args, **kwargs):
            if failure == 'abort':
                raise RuntimeError('before commit')
            return fn(*args, **kwargs)

        return run

    monkeypatch.setattr(jobs.firestore, 'transactional', transactional)
    effects = Mock()
    monkeypatch.setattr(jobs, 'stop_quiet_check_for_conversation', effects)
    monkeypatch.setattr(jobs, 'invalidate_people_stats_cache', effects)
    monkeypatch.setattr(jobs.conversations_db, 'sync_conversation_search_index_public', effects)
    if failure == 'abort':
        with pytest.raises(RuntimeError, match='before commit'):
            lifecycle.complete_server_batch_capture(UID, CID, capture(), JOB, 2, 4, firestore_client=db)
    else:
        assert lifecycle.complete_server_batch_capture(UID, CID, capture(), JOB, 2, 4, firestore_client=db) == 'fenced'
    effects.assert_not_called()


def test_full_native_manual_promotion_is_bound_to_raw_receipts_and_the_current_seal():
    from database import batch_pipeline_native_finish as native_finish

    row = {
        **capture(),
        'status': 'completed',
        'recording': True,
        'finished_at': NOW,
        'record_audio_closed': True,
        'record_upload_revision': 7,
        'record_sealed_at': NOW.timestamp(),
        'record_projection_revision': 2,
        'v3_native_manual_stop': {'job_id': JOB, 'revision': 3, 'finished_at': NOW},
    }
    receipt = {'state': 'ready', 'conversation_id': CID}
    assert native_finish.receipts_match(CID, [receipt, receipt])
    for change in (
        {'conversation_id': 'redirected'},
        {'state': 'persisted'},
        {'state': 'quarantined'},
        {'disposition': 'superseded'},
        {'privacy_reason': 'conversation_deleted'},
        {'size_rollover_outputs': [{'conversation_id': CID}]},
    ):
        assert not native_finish.receipts_match(CID, [receipt, {**receipt, **change}])

    ready = native_finish.ready_patch(row, 7, NOW.timestamp(), NOW.timestamp())
    assert ready == {
        'v3_manual_end': True,
        'v3_native_manual_ready_revision': 7,
        'v3_native_manual_ready_proof': {'seal': NOW.timestamp(), 'intent': row['v3_native_manual_stop']},
        'v3_pending': True,
        'v3_pending_since': NOW,
    }
    for change in (
        ready,
        {'deleted': True},
        {'sync_merged_into': 'another'},
        {'data_protection_level': 'private'},
        {'uses_custom_stt': True},
        {'record_upload_revision': 8},
        {'record_sealed_at': NOW.timestamp() + 1},
        {'record_upload_sessions': {'pending': True}},
        {'record_audio_partial': {'generation': 1}},
        {'record_upload_failed': True},
        {'finished_at': NOW + timedelta(seconds=1)},
        {'finalization_revision': 4},
        {'v3_native_manual_stop': None},
    ):
        assert native_finish.ready_patch({**row, **change}, 7, NOW.timestamp(), NOW.timestamp()) is None


def test_native_manual_upload_proof_uses_admission_fields_not_current_row():
    from database import batch_pipeline_native_finish as native_finish

    assert native_finish.upload_revision({'v3_native_manual_input_revision': 7}) == 7
    assert native_finish.upload_revision({'record_input_upload_revision': 7}) is None
    assert (
        native_finish.upload_revision({'v3_native_manual_input_revision': 1, 'record_input_upload_revision': True})
        is None
    )
    assert native_finish.upload_revision({'record_upload_revision': 7}) is None
    assert (
        native_finish.upload_revision({'record_input_upload_revision': 7, 'v3_native_manual_input_revision': 8}) is None
    )


def _v3_finish(trigger, *, job_fields=None, **row):
    db = StrictFirestore(
        {
            ROW: {**capture(), 'recording': True, **row},
            JOB_ROW: {**job(), 'processing_trigger': trigger, **(job_fields or {})},
        }
    )
    result = complete(db, {**capture(), 'recording': True, **row})
    expected = 'completed_manual_end' if db.rows[ROW].get('v3_manual_end_requested') is True else 'completed'
    assert result == expected
    return db.rows[ROW]


def test_user_finish_of_audio_only_v3_recording_stores_the_request_not_the_cut():
    requested = NOW - timedelta(seconds=45)
    row = _v3_finish('client_finalize', job_fields={'created_at': requested, 'updated_at': NOW})
    assert row['v3_manual_end_requested'] is True
    assert row[FINISH_STAMP_FIELD] == {'at': requested, 'path': FINALIZATION_JOB_PATH}
    # Admission promotes it once the recording will land as one transcript; here it must stay inert.
    assert 'v3_manual_end' not in row and 'v3_pending' not in row


def test_server_batch_manual_end_proof_is_observed_after_commit(monkeypatch):
    db = StrictFirestore(
        {
            ROW: {**capture(), 'recording': True},
            JOB_ROW: {**job(), 'processing_trigger': 'client_finalize'},
        }
    )
    monkeypatch.setattr(jobs.firestore, 'transactional', lambda fn: fn)
    monkeypatch.setattr(jobs, 'stop_quiet_check_for_conversation', lambda *args, **kwargs: None)
    monkeypatch.setattr(jobs, 'invalidate_people_stats_cache', lambda *args, **kwargs: None)
    monkeypatch.setattr(jobs.conversations_db, 'serving_for', lambda *args: False)

    def assert_committed(uid, cid):
        assert db.rows[ROW]['status'] == 'completed'
        assert db.rows[ROW]['v3_manual_end_requested'] is True

    observe = Mock(side_effect=assert_committed)
    from utils.conversations.v3 import finish_home_sli

    monkeypatch.setattr(finish_home_sli, 'observe_legacy_manual_end', observe)

    assert (
        lifecycle.complete_server_batch_capture(
            UID, CID, {**capture(), 'recording': True}, JOB, 2, 4, firestore_client=db
        )
        == 'completed'
    )
    observe.assert_called_once_with(UID, CID)


@pytest.mark.parametrize('trigger', ['capture_end', 'server_recovery', None])
def test_natural_end_stores_no_manual_end_request(trigger):
    row = _v3_finish(trigger, job_fields={'created_at': NOW})
    assert 'v3_manual_end_requested' not in row and 'v3_manual_end' not in row
    assert FINISH_STAMP_FIELD not in row


@pytest.mark.parametrize(
    'job_fields',
    [
        {},
        {'created_at': '2026-11-05T00:00:00Z'},
        {'created_at': NOW.replace(tzinfo=None)},
        {'created_at': NOW + timedelta(seconds=1)},
        {'created_at': NOW - timedelta(hours=3)},
    ],
)
def test_manual_end_still_works_when_job_creation_time_cannot_anchor_latency(job_fields):
    row = _v3_finish('client_finalize', job_fields=job_fields)
    assert row['v3_manual_end_requested'] is True
    assert FINISH_STAMP_FIELD not in row


def test_replayed_finalization_does_not_write_or_replace_its_original_finish_stamp():
    stored = {**capture(), 'recording': True}
    requested = NOW - timedelta(seconds=45)
    db = StrictFirestore(
        {ROW: stored, JOB_ROW: {**job(), 'created_at': requested, 'processing_trigger': 'client_finalize'}}
    )
    assert complete(db, stored) == 'completed_manual_end'
    db.rows[JOB_ROW]['updated_at'] = NOW + timedelta(seconds=10)
    assert complete(db, stored) == 'completed_manual_end'
    assert not db.transactions[-1].has_written
    assert db.rows[ROW][FINISH_STAMP_FIELD] == {'at': requested, 'path': FINALIZATION_JOB_PATH}


def test_a_legacy_force_process_job_counts_as_a_user_finish():
    stored = {**capture(), 'recording': True}
    db = StrictFirestore({ROW: stored, JOB_ROW: {**job(), 'force_process': True}})
    assert complete(db, stored) == 'completed_manual_end'
    assert db.rows[ROW]['v3_manual_end_requested'] is True


def test_legacy_capture_stores_no_manual_end_request():
    db = StrictFirestore({ROW: capture(), JOB_ROW: {**job(), 'processing_trigger': 'client_finalize'}})
    assert complete(db) == 'completed'
    assert 'v3_manual_end_requested' not in db.rows[ROW]


def test_manual_end_kill_switch(monkeypatch):
    monkeypatch.setenv('CONVERSATIONS_V3_BATCH_MANUAL_END', 'off')
    assert 'v3_manual_end_requested' not in _v3_finish('client_finalize')


@pytest.mark.parametrize(
    'row,expected',
    [
        ({'recording': True, 'v3_manual_end_requested': True, 'finished_at': NOW}, True),
        # The cut is materialised from finished_at; without it the marker would be inert.
        ({'recording': True, 'v3_manual_end_requested': True}, False),
        ({'recording': True, 'finished_at': NOW}, False),
        (
            {
                'recording': True,
                'v3_manual_end_requested': True,
                'finished_at': NOW,
                'v3_native_manual_stop': {'job_id': JOB, 'revision': 3, 'finished_at': NOW},
            },
            False,
        ),
        ({'recording': True, 'v3_manual_end_requested': True, 'finished_at': NOW, 'v3_manual_end': True}, False),
        ({'recording': True, 'v3_manual_end_requested': True, 'finished_at': NOW, 'deleted': True}, False),
        ({'recording': True, 'v3_manual_end_requested': True, 'finished_at': NOW, 'discarded': True}, False),
        ({'v3_manual_end_requested': True, 'finished_at': NOW}, False),
    ],
)
def test_promotion_writes_the_cut_once_and_marks_nothing_pending(monkeypatch, row, expected):
    db = StrictFirestore({ROW: dict(row)})
    monkeypatch.setattr(conversations_v3.firestore, 'transactional', lambda fn: fn)
    assert conversations_v3.promote_manual_end(UID, CID, firestore_client=db) is expected
    assert bool(db.rows[ROW].get('v3_manual_end')) is (expected or bool(row.get('v3_manual_end')))
    assert 'v3_pending' not in db.rows[ROW]


def test_promotion_after_speech_landed_leaves_the_recording_pending(monkeypatch):
    db = StrictFirestore(
        {ROW: {'recording': True, 'v3_manual_end_requested': True, 'finished_at': NOW, 'v3_speech_landed_at': NOW}}
    )
    monkeypatch.setattr(conversations_v3.firestore, 'transactional', lambda fn: fn)
    assert conversations_v3.promote_manual_end(UID, CID, firestore_client=db) is True
    # Its reconcile may already have run without the cut; pending hands it to the sweep.
    assert db.rows[ROW]['v3_manual_end'] is True and db.rows[ROW]['v3_pending'] is True


@pytest.mark.parametrize('mode,stamped', [(None, True), ('off', False)])
def test_capture_close_stamps_settled_not_summarized_and_honours_the_kill_switch(monkeypatch, mode, stamped):
    if mode is None:
        monkeypatch.delenv('CONVERSATION_TERMINAL_FAMILY_MODE', raising=False)
    else:
        monkeypatch.setenv('CONVERSATION_TERMINAL_FAMILY_MODE', mode)
    db = StrictFirestore({ROW: capture(), JOB_ROW: job()})
    monkeypatch.setattr(jobs, '_record_projection_delta', Mock())
    assert complete(db) == 'completed'
    assert ('terminal_family_at' in db.rows[ROW]) is stamped
    assert 'terminal_family' not in db.rows[ROW]
    if stamped:
        assert db.rows[ROW]['terminal_family_at'] == NOW


def test_capture_close_keeps_an_existing_settle_time(monkeypatch):
    monkeypatch.delenv('CONVERSATION_TERMINAL_FAMILY_MODE', raising=False)
    earlier = NOW - timedelta(hours=1)
    db = StrictFirestore({ROW: {**capture(), 'terminal_family_at': earlier}, JOB_ROW: job()})
    monkeypatch.setattr(jobs, '_record_projection_delta', Mock())
    assert complete(db, admitted={**capture(), 'terminal_family_at': earlier}) == 'completed'
    assert db.rows[ROW]['terminal_family_at'] == earlier


@pytest.mark.parametrize('stamped', [False, True])
def test_discarded_fanout_close_stamps_once_without_a_family(monkeypatch, stamped):
    monkeypatch.delenv('CONVERSATION_TERMINAL_FAMILY_MODE', raising=False)
    earlier = NOW - timedelta(hours=1)
    row = {**capture(), 'discarded': True, **({'terminal_family_at': earlier} if stamped else {})}
    db = StrictFirestore({ROW: row, JOB_ROW: {**job(), 'fanout_status': 'leased'}})
    assert jobs._complete_discarded_server_batch_fanout_txn(
        db.transaction(),
        db.collection(jobs.FINALIZATION_JOBS_COLLECTION).document(JOB),
        db.document('/'.join(ROW)),
        2,
        4,
        NOW,
    )
    assert db.rows[ROW]['status'] == 'completed'
    assert db.rows[ROW]['terminal_family_at'] == (earlier if stamped else NOW)
    assert 'terminal_family' not in db.rows[ROW]
