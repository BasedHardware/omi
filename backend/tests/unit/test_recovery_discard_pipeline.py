"""Encoded recovery reads through worker termination and next-tick verification."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
import importlib
import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from google.cloud.firestore_v1._helpers import DocumentExtractorForUpdate

from database import conversations as conversations_db, conversation_finalization_jobs as jobs_db
from database import redis_db
from models.structured import Structured
from routers import conversation_finalization as worker
from services import conversation_selfheal as selfheal
from tests.unit.fixtures.strict_firestore_transaction import (
    StrictFirestore,
    StrictFirestoreDocument,
    StrictFirestoreTransaction,
)
from utils import encryption
from utils.conversations import finalizer, lifecycle, transcribing_hold
from utils.conversations.processing_trigger import ProcessingTrigger
from utils.conversations.recovery import raw_transcript_bytes
from utils.conversations.terminal_relevance import valid_decision

pc = importlib.import_module('utils.conversations.process_conversation')
UID, CID, JOB = 'recovery-user', 'recovery-conversation', 'recovery-job'
CONVERSATION_PATH = ('users', UID, 'conversations', CID)
JOB_PATH = (jobs_db.FINALIZATION_JOBS_COLLECTION, JOB)
NOW = datetime(2026, 9, 30, tzinfo=timezone.utc)


async def _inline(_executor, function, *args, **kwargs):
    return function(*args, **kwargs)


@pytest.fixture
def pipeline(monkeypatch):
    store = StrictFirestore()
    occasion = SimpleNamespace(reason=None)
    # Explicitly isolated unless a test supplies an episode. StrictFirestore is
    # not a query engine; never let this fixture reach real credentials.
    monkeypatch.setattr(pc, 'occasion_retention', lambda *a: occasion.reason)
    # Keep the fixture's reference ownership and read-before-write enforcement.
    # This boundary also needs Firestore's merge=True document-set semantics.
    original_set = StrictFirestoreTransaction.set
    original_update = StrictFirestoreTransaction.update
    writes = []

    def merge_set(transaction, ref, data, *, merge=False):
        writes.append((ref.path, deepcopy(data)))
        payload = {**store.rows.get(ref.path, {}), **data} if merge else data
        original_set(transaction, ref, payload)

    def record_update(transaction, ref, data):
        # This observer tracks processor result writes. Fenced terminal repair
        # already used update (and was never part of the legacy set observer).
        if data.get('terminal_family') == 'success':
            writes.append((ref.path, deepcopy(DocumentExtractorForUpdate(data).set_fields)))
        original_update(transaction, ref, data)

    monkeypatch.setattr(StrictFirestoreTransaction, 'update', record_update)
    monkeypatch.setattr(StrictFirestoreTransaction, 'set', merge_set)
    monkeypatch.setattr(StrictFirestoreDocument, 'id', property(lambda ref: ref.path[-1]), raising=False)
    monkeypatch.setattr(conversations_db, 'db', store)
    monkeypatch.setattr(conversations_db, 'get_firestore_client', lambda: store)
    monkeypatch.setattr(jobs_db, 'get_firestore_client', lambda: store)
    monkeypatch.setattr(jobs_db, '_now', lambda: NOW)
    monkeypatch.setattr(jobs_db, '_record_projection_delta', lambda *args, **kwargs: None)
    monkeypatch.setattr(conversations_db, '_sync_conversation_search_index', lambda *args: None)
    monkeypatch.setattr(conversations_db, '_delete_conversation_search_index', lambda *args: None)
    monkeypatch.setattr(redis_db, 'get_user_data_protection_level', lambda uid: 'enhanced')
    monkeypatch.setattr(lifecycle, 'observe_completed_conversation_shape', lambda *args: None)
    monkeypatch.setenv('LISTEN_FINALIZATION_RECOVERY_MINIMUM_TERMINAL_ENABLED', 'true')
    monkeypatch.setattr(worker, 'run_blocking', _inline)
    monkeypatch.setattr(finalizer, 'run_blocking', _inline)
    monkeypatch.setattr(worker, 'try_acquire_job_run_lock', lambda key: 'lock')
    monkeypatch.setattr(worker, 'release_job_run_lock', lambda *args: None)
    monkeypatch.setattr(worker, 'should_skip_background_account_mutation', lambda *args, **kwargs: False)
    monkeypatch.setattr(finalizer, 'get_cached_user_geolocation', lambda uid: None)
    monkeypatch.setattr(finalizer, '_maybe_start_shadow', lambda *args: None)
    monkeypatch.setattr(pc, 'is_release_probe_uid', lambda uid: False)
    monkeypatch.setattr(pc, '_enrich_meeting_context', lambda *args: None)
    monkeypatch.setattr(pc, 'resolve_speakers_for_processing', lambda *args, **kwargs: False)
    monkeypatch.setattr(pc.notification_db, 'get_user_time_zone', lambda uid: 'UTC')
    monkeypatch.setattr(pc.users_db, 'get_user_language_preference', lambda uid: 'en')
    monkeypatch.setattr(pc.redis_db, 'get_user_preferred_app', lambda uid: None)
    monkeypatch.setattr(pc, 'conversation_known_spellings', lambda *_: '')
    monkeypatch.setattr(pc, 'has_structural_wake_word_marker', lambda text: False)
    monkeypatch.setattr(pc, '_calendar_overlap_retains_conversation', lambda *args: False)
    monkeypatch.setattr(pc, 'conversation_transcripts_for_llm', lambda *args: ('', '', {}))
    # Restored rows may attempt structuring; a minimum must still terminalize
    # visibly, rather than persisting an incoherent discard/keep combination.
    paid_notes = MagicMock(return_value=Structured())
    monkeypatch.setattr(pc, 'get_conversation_notes', paid_notes)
    monkeypatch.setattr(pc, 'get_conversation_notes', paid_notes)
    monkeypatch.setattr(pc, '_fetch_dedup_candidates_for_query', lambda *args: [])
    decisions = []
    decide = pc.decide_relevance

    def observe_decision(**kwargs):
        result = decide(**kwargs)
        decisions.append(result)
        return result

    monkeypatch.setattr(pc, 'decide_relevance', observe_decision)
    # Any escaped derived effect is a regression, including on a raced edit.
    for name in ('extract_memories', 'trigger_external_integrations', 'smart_merge_step'):
        monkeypatch.setattr(finalizer, name, MagicMock(side_effect=AssertionError('derived effect escaped')))

    return SimpleNamespace(store=store, writes=writes, paid_notes=paid_notes, decisions=decisions, occasion=occasion)


def _seed(pipeline, *, level='enhanced', transcript=None, **overrides):
    row = {
        'id': CID,
        'status': 'processing',
        'source': 'omi',
        'language': 'en',
        'created_at': NOW - timedelta(days=30),
        'started_at': NOW - timedelta(days=30),
        'finished_at': NOW - timedelta(days=30),
        'structured': {'title': '', 'overview': ''},
        'transcript_segments': transcript or [],
        'has_photos': False,
        'audio_files': [{'id': 'audio-1', 'uid': UID, 'conversation_id': CID, 'chunk_timestamps': [], 'duration': 1}],
        'discarded': False,
        'finalization_job_id': JOB,
        'finalization_revision': 1,
        **overrides,
    }
    encoded = conversations_db.encode_conversation_for_write(UID, row, level=level)
    encoded['data_protection_level'] = level
    pipeline.store.rows[CONVERSATION_PATH] = encoded
    pipeline.store.rows[JOB_PATH] = {
        'uid': UID,
        'conversation_id': CID,
        'status': 'queued',
        'dispatch_generation': 1,
        'finalization_revision': 1,
        'processing_trigger': 'server_recovery',
        'created_at': NOW,
        'selfheal_transcript_bytes': raw_transcript_bytes(encoded),
        'selfheal_audio_file_ids': ['audio-1'],
    }
    return encoded['transcript_segments']


async def _run_and_verify(pipeline):
    async def payload():
        return {'job_id': JOB, 'dispatch_generation': 1}

    response = await worker.run_listen_finalization_job(SimpleNamespace(json=payload), task_retry_count=0)
    assert response.status_code == 200
    counters = {'verified': 0, 'refused': 0, 'errors': 0, 'skipped': 0}
    remaining = selfheal._verify_pending_attempts(
        [{'uid': UID, 'conversation_id': CID, 'job_id': JOB}],
        firestore_client=pipeline.store,
        conversation_reader=conversations_db.get_conversation_raw_snapshot,
        counters=counters,
        now=NOW,
    )
    assert remaining == []
    return json.loads(response.body), counters


@pytest.mark.asyncio
async def test_speaker_obligation_settles_after_canonical_persistence(pipeline, monkeypatch):
    observed = []

    def resolve(uid, conversation, *, on_persist):
        assert pipeline.store.rows[CONVERSATION_PATH]['status'] == 'processing'

        def settled(current):
            observed.append((current, pipeline.store.rows[CONVERSATION_PATH]['status']))

        on_persist(settled)
        return True

    monkeypatch.setattr(pc, 'resolve_speakers_for_processing', resolve)
    _seed(pipeline, transcript=[{'text': 'hmm', 'start': 0, 'end': 1, 'speaker': 'SPEAKER_00', 'is_user': False}])
    await _run_and_verify(pipeline)
    assert observed == [(True, 'completed')]


@pytest.mark.asyncio
@pytest.mark.parametrize('level', ['enhanced', 'standard'])
@pytest.mark.parametrize('text', ['', 'hmm'])
async def test_decoded_rule_discard_completes_and_verifies_without_rewriting_blob(pipeline, monkeypatch, level, text):
    # Rollback must retain the existing explicit-discard and encrypted-blob contract.
    monkeypatch.setenv('NOTES_SHORT_CLIP_FLOOR', 'off')
    transcript = [{'text': text, 'start': 0, 'end': 1, 'speaker': 'SPEAKER_00', 'is_user': False}] if text else []
    blob = _seed(pipeline, level=level, transcript=transcript, finalization_status='queued')
    response, counters = await _run_and_verify(pipeline)
    row, job = pipeline.store.rows[CONVERSATION_PATH], pipeline.store.rows[JOB_PATH]
    assert response == {'status': 'done'}
    assert row['status'] == job['status'] == 'completed'
    assert row['discarded'] is True
    assert row['finalization_status'] == 'completed'
    assert row['relevance_decision']['trigger'] == 'server_recovery'
    assert row['relevance_decision']['verdict'] == 'discard'
    assert row['transcript_segments'] == blob
    assert row['transcript_segments_compressed'] is True
    assert row['data_protection_level'] == level
    assert counters == {'verified': 1, 'refused': 0, 'errors': 0, 'skipped': 0}
    pipeline.paid_notes.assert_not_called()
    for path, data in pipeline.writes:
        if path == CONVERSATION_PATH:
            assert 'transcript_segments' not in data
            assert 'transcript_segments_compressed' not in data
            assert 'data_protection_level' not in data


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ('stored_title', 'stored_gist'),
    [('', ''), ('Discussion notes', ''), ('Discussion 3', ''), ('Discussion notes', '  ')],
)
async def test_short_contentful_recovery_keeps_minimum_instead_of_creating_attention(
    pipeline, monkeypatch, capsys, stored_title, stored_gist
):
    text = 'Call mom before five.'

    async def no_merge(*args, **kwargs):
        return False

    monkeypatch.setattr(finalizer, 'smart_merge_step', no_merge)
    _seed(
        pipeline,
        transcript=[{'id': 'seg-short', 'text': text, 'start': 0, 'end': 1, 'speaker': 'SPEAKER_00', 'is_user': True}],
        structured={'title': stored_title, 'overview': '', 'gist': stored_gist},
    )
    monkeypatch.setattr(pc, 'conversation_transcripts_for_llm', lambda *_: (text, text, {}))

    response, counters = await _run_and_verify(pipeline)
    row, job = pipeline.store.rows[CONVERSATION_PATH], pipeline.store.rows[JOB_PATH]

    assert response == {'status': 'done'}
    assert row['status'] == job['status'] == 'completed'
    assert row['discarded'] is False
    assert row['structured']['title'] == text
    assert row['structured']['overview'] == ''
    assert row['terminal_no_derived_effects'] is True
    assert not any('processing_attention_items' in path for path in pipeline.store.rows)
    assert counters == {'verified': 1, 'refused': 0, 'errors': 0, 'skipped': 0}
    pipeline.paid_notes.assert_not_called()
    event = next(json.loads(line) for line in capsys.readouterr().out.splitlines() if 'kept_minimum' in line)
    assert event == {
        'event': 'selfheal_guard',
        'outcome': 'kept_minimum',
        'reason': 'content_below_floor',
        'transcript_words': 4,
        'content_floor_words': 12,
    }


@pytest.mark.asyncio
async def test_short_contentful_recovery_preserves_capture_appended_after_read(pipeline, monkeypatch):
    text = 'Call mom before five.'

    async def no_merge(*args, **kwargs):
        return False

    monkeypatch.setattr(finalizer, 'smart_merge_step', no_merge)
    _seed(
        pipeline,
        transcript=[{'id': 'seg-short', 'text': text, 'start': 0, 'end': 1, 'speaker': 'SPEAKER_00', 'is_user': True}],
    )
    monkeypatch.setattr(pc, 'conversation_transcripts_for_llm', lambda *_: (text, text, {}))

    persist = lifecycle.persist_processed_conversation

    def append_capture_before_persist(uid, data, **kwargs):
        row = pipeline.store.rows[CONVERSATION_PATH]
        row['audio_files'].append(
            {'id': 'later-audio', 'uid': UID, 'conversation_id': CID, 'chunk_timestamps': [], 'duration': 1}
        )
        segments = conversations_db.decode_transcript_segments_verified(
            UID, row['transcript_segments'], bool(row.get('transcript_segments_compressed'))
        )
        segments[0]['audio_alignment'] = 'unplaced'
        late_transcript = conversations_db.encode_conversation_for_write(
            UID, {'transcript_segments': segments}, level=row['data_protection_level']
        )
        row.update(late_transcript)
        return persist(uid, data, **kwargs)

    monkeypatch.setattr(lifecycle, 'persist_processed_conversation', append_capture_before_persist)
    response, counters = await _run_and_verify(pipeline)

    row = pipeline.store.rows[CONVERSATION_PATH]
    assert response == {'status': 'done'}
    assert row['status'] == pipeline.store.rows[JOB_PATH]['status'] == 'completed'
    assert row['audio_files'][-1]['id'] == 'later-audio'
    segments = conversations_db.decode_transcript_segments_verified(
        UID, row['transcript_segments'], bool(row.get('transcript_segments_compressed'))
    )
    assert segments[0]['audio_alignment'] == 'unplaced'
    assert row['relevance_decision']['trigger'] == 'server_recovery'
    assert row['relevance_decision']['verdict'] == 'keep'
    assert row['relevance_decision']['reason'] == 'content_below_floor'
    assert row['terminal_no_derived_effects'] is True
    assert counters == {'verified': 1, 'refused': 0, 'errors': 0, 'skipped': 0}
    conversation_writes = [data for path, data in pipeline.writes if path == CONVERSATION_PATH]
    assert conversation_writes
    for data in conversation_writes:
        for field in (
            'transcript_segments',
            'transcript_segments_compressed',
            'audio_files',
            'speaker_resolution',
            'data_protection_level',
        ):
            assert field not in data


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'corruption', ['encrypted_garbage', 'non_list_json', 'invalid_utf8', 'standard_garbage', 'plaintext_payload']
)
async def test_decode_failure_preserves_blob_and_uses_existing_terminal_path(pipeline, corruption, capsys):
    import zlib

    _seed(pipeline, level='standard' if corruption == 'standard_garbage' else 'enhanced')
    if corruption == 'non_list_json':
        blob = encryption.encrypt(zlib.compress(b'{"not": "segments"}').hex(), UID)
    elif corruption == 'invalid_utf8':
        blob = encryption.encrypt(zlib.compress(b'\xff').hex(), UID)
    elif corruption == 'standard_garbage':
        blob = b'invalid compressed transcript' * 10
    elif corruption == 'plaintext_payload':
        blob = zlib.compress(b'[]').hex()  # parseable decrypt fallback still failed authentication
    else:
        blob = 'unreadable encrypted transcript' * 10
    row = pipeline.store.rows[CONVERSATION_PATH]
    row['transcript_segments'] = blob
    pipeline.store.rows[JOB_PATH]['selfheal_transcript_bytes'] = raw_transcript_bytes(row)
    response, counters = await _run_and_verify(pipeline)
    assert response == {'status': 'dead_letter'}
    assert row['transcript_segments'] == blob
    assert row['status'] == 'completed' and row['discarded'] is False
    assert valid_decision(row['relevance_decision'])
    assert row['relevance_decision']['verdict'] == 'keep'
    assert pipeline.store.rows[JOB_PATH]['last_failure_code'] == 'recovery_structure_unavailable'
    assert counters['verified'] == 0 and counters['refused'] == 1
    output = capsys.readouterr().out
    assert 'verify_not_rich' not in output
    assert '"structure_reason": "transcript_decode_failed"' in output
    pipeline.paid_notes.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'protection',
    [
        {'user_title': 'My recording'},
        {'structured': {'title': 'Existing generated title'}},
        {'structured': {'overview': 'Saved notes'}},
        {'structured': {'sections': [{'title': 'Saved section'}]}},
        {'structured': {'action_items': [{'description': 'Saved task'}]}},
        {'structured': {'events': [{'title': 'Saved event'}]}},
        {'sync_relevance_user_kept': True},
    ],
)
async def test_post_read_protection_refuses_discard_transactionally(pipeline, monkeypatch, protection, capsys):
    blob = _seed(pipeline)
    persist = lifecycle.persist_processed_conversation

    def raced_persist(uid, data, **kwargs):
        pipeline.store.rows[CONVERSATION_PATH].update(deepcopy(protection))
        return persist(uid, data, **kwargs)

    monkeypatch.setattr(lifecycle, 'persist_processed_conversation', raced_persist)
    response, counters = await _run_and_verify(pipeline)
    row = pipeline.store.rows[CONVERSATION_PATH]
    assert response == {'status': 'dead_letter'}
    assert row['status'] == 'completed' and row['discarded'] is False
    assert row['transcript_segments'] == blob
    assert valid_decision(row['relevance_decision'])
    assert row['relevance_decision']['verdict'] == 'keep'
    for key, value in protection.items():
        if key == 'structured':
            # Protected content survives; an untitled row also gains the
            # dead-letter's deterministic title (never a retry marker, since it
            # already holds saved content).
            assert all(row['structured'][field] == saved for field, saved in value.items())
            assert row['structured']['title'].strip()
        else:
            assert row[key] == value
    assert 'summary_retryable' not in row
    assert counters['verified'] == 0 and counters['refused'] == 1
    events = capsys.readouterr().out
    assert '"reason": "dead_letter"' in events and 'verify_not_rich' not in events
    assert not any(path == CONVERSATION_PATH for path, _ in pipeline.writes)


@pytest.mark.asyncio
async def test_placeholder_title_does_not_block_a_rule_discard(pipeline, monkeypatch):
    """A placeholder label is not content, so the discard commits."""
    monkeypatch.setenv('NOTES_SHORT_CLIP_FLOOR', 'off')
    _seed(pipeline, transcript=[], structured={'title': 'Discussion notes', 'overview': ''})
    response, counters = await _run_and_verify(pipeline)
    row = pipeline.store.rows[CONVERSATION_PATH]
    assert response == {'status': 'done'}
    assert row['discarded'] is True
    assert counters['refused'] == 0


@pytest.mark.asyncio
async def test_gist_blocks_a_rule_discard(pipeline, monkeypatch):
    """A discard writes the empty discard structure, so a gist must refuse it."""
    monkeypatch.setenv('NOTES_SHORT_CLIP_FLOOR', 'off')
    _seed(pipeline, transcript=[], structured={'title': 'Discussion notes', 'gist': 'Pilot budget approval'})
    response, counters = await _run_and_verify(pipeline)
    row = pipeline.store.rows[CONVERSATION_PATH]
    assert response == {'status': 'dead_letter'}
    assert row['discarded'] is False
    assert row['structured']['gist'] == 'Pilot budget approval'
    assert counters['refused'] == 1


def _batch_stub(pipeline, monkeypatch, **overrides):
    """The 2026-11-18 stuck shape: a batch-owned capture stamped with the placeholder title."""
    register = MagicMock(return_value=True)
    monkeypatch.setattr(finalizer, 'reserve_recording', lambda uid, data: data.get('record_lane_owner'))
    monkeypatch.setattr(finalizer, 'register_recording', register)
    monkeypatch.setattr(jobs_db, 'stop_quiet_check_for_conversation', lambda *args, **kwargs: None)
    monkeypatch.setattr(jobs_db, 'invalidate_people_stats_cache', lambda *args: None)
    monkeypatch.setenv('NOTES_SHORT_CLIP_FLOOR', 'off')
    _seed(
        pipeline,
        transcript=[],
        structured={'title': 'Discussion notes', 'overview': ''},
        record_lane_owner='batch_live_v1',
        record_audio_closed=True,
        private_cloud_sync_enabled=True,
        has_content=True,
        **overrides,
    )
    return register


@pytest.mark.asyncio
async def test_server_batch_stub_hands_off_to_batch_and_verifies(pipeline, monkeypatch):
    """Admitted zero-preview stub: registration, batch handoff terminal, then a clean verification."""
    start = (NOW - timedelta(days=30)).timestamp()
    register = _batch_stub(
        pipeline,
        monkeypatch,
        external_data={'server_batch_only': True},
        server_batch_audio_received=True,
        server_batch_audio_start=start,
        server_batch_audio_end=start + 120,
        finalization_status='queued',
    )
    response, counters = await _run_and_verify(pipeline)
    row, job = pipeline.store.rows[CONVERSATION_PATH], pipeline.store.rows[JOB_PATH]

    assert response == {'status': 'done'}
    assert row['status'] == job['status'] == 'completed'
    assert job['finalization_outcome'] == 'server_batch_capture'
    assert row['finalization_status'] == 'completed'
    assert row['discarded'] is False and row['home_transcription_pending_at'] == NOW
    wire = transcribing_hold.project({**row, 'structured': {}, 'transcript_segments': []}, now=NOW)
    assert wire['status'] == 'processing' and wire['structured']['title'] == 'Transcribing…'
    register.assert_called_once()
    assert counters == {'verified': 1, 'refused': 0, 'errors': 0, 'skipped': 0}
    pipeline.paid_notes.assert_not_called()


@pytest.mark.asyncio
async def test_batch_owned_empty_preview_is_kept_and_registered_not_discarded(pipeline, monkeypatch, capsys):
    """An empty live preview proves nothing about retained batch audio."""
    register = _batch_stub(pipeline, monkeypatch)
    response, counters = await _run_and_verify(pipeline)
    row = pipeline.store.rows[CONVERSATION_PATH]

    assert response == {'status': 'done'}
    assert row['status'] == 'completed'
    assert row['discarded'] is False
    assert row['relevance_decision']['reason'] == 'batch_audio_owed'
    assert row['structured']['title_provenance'] == 'server_minimum'
    assert row['terminal_no_derived_effects'] is True
    register.assert_called_once()
    assert counters == {'verified': 1, 'refused': 0, 'errors': 0, 'skipped': 0}
    pipeline.paid_notes.assert_not_called()
    assert any('"reason": "batch_audio_owed"' in line for line in capsys.readouterr().out.splitlines())


@pytest.mark.asyncio
async def test_restore_before_finalizer_read_never_decides_discard(pipeline, capsys):
    blob = _seed(pipeline, sync_relevance_user_kept=True)
    response, counters = await _run_and_verify(pipeline)
    row = pipeline.store.rows[CONVERSATION_PATH]
    assert response == {'status': 'dead_letter'}  # kept minimum, existing terminal policy
    assert row['discarded'] is False and row['sync_relevance_user_kept'] is True
    assert row['transcript_segments'] == blob
    assert valid_decision(row['relevance_decision'])
    assert row['relevance_decision']['verdict'] == 'keep'
    assert pipeline.decisions and all(not decision.discard for decision in pipeline.decisions)
    assert counters['refused'] == 1 and 'verify_not_rich' not in capsys.readouterr().out


@pytest.mark.asyncio
async def test_title_added_while_job_is_queued_remains_visible(pipeline, capsys):
    blob = _seed(pipeline, user_title='Title added after admission')
    response, counters = await _run_and_verify(pipeline)
    row = pipeline.store.rows[CONVERSATION_PATH]
    assert response == {'status': 'dead_letter'}
    assert row['status'] == 'completed' and row['discarded'] is False
    assert row['user_title'] == 'Title added after admission'
    assert row['transcript_segments'] == blob
    assert valid_decision(row['relevance_decision'])
    assert row['relevance_decision']['verdict'] == 'keep'
    assert counters['refused'] == 1 and 'verify_not_rich' not in capsys.readouterr().out


@pytest.mark.asyncio
async def test_blob_corrupted_after_read_cannot_commit_discard(pipeline, monkeypatch, capsys):
    _seed(pipeline)
    persist = lifecycle.persist_processed_conversation
    corrupted = 'corrupt after processing read' * 10

    def raced_persist(uid, data, **kwargs):
        pipeline.store.rows[CONVERSATION_PATH]['transcript_segments'] = corrupted
        return persist(uid, data, **kwargs)

    monkeypatch.setattr(lifecycle, 'persist_processed_conversation', raced_persist)
    response, counters = await _run_and_verify(pipeline)
    row = pipeline.store.rows[CONVERSATION_PATH]
    assert response == {'status': 'dead_letter'}
    assert row['status'] == 'completed' and row['discarded'] is False
    assert row['transcript_segments'] == corrupted
    assert valid_decision(row['relevance_decision'])
    assert row['relevance_decision']['verdict'] == 'keep'
    assert counters['refused'] == 1 and 'verify_not_rich' not in capsys.readouterr().out


def test_decode_status_is_opt_in_and_not_written(pipeline):
    _seed(pipeline)
    assert '_recovery_transcript_decoded' not in conversations_db.get_conversation(UID, CID)
    checked = conversations_db.get_conversation(UID, CID, include_transcript_decode_status=True)
    assert checked['_recovery_transcript_decoded'] is True
    assert checked['transcript_segments'] == []
    assert '_recovery_transcript_decoded' not in pipeline.store.rows[CONVERSATION_PATH]


@pytest.mark.asyncio
@pytest.mark.parametrize('sealed_native', [False, True], ids=['ordinary', 'sealed-native'])
async def test_capture_end_strictly_decodes_only_sealed_native_candidates(pipeline, monkeypatch, sealed_native):
    _seed(
        pipeline,
        record_lane_owner='batch_live_v1' if sealed_native else None,
        record_audio_closed=sealed_native,
        private_cloud_sync_enabled=True,
    )
    monkeypatch.setattr(finalizer, 'reserve_recording', lambda *_: None)

    disposition, data, conversation = await finalizer._load_admitted_conversation(
        UID, CID, JOB, 1, 1, ProcessingTrigger.CAPTURE_END
    )

    assert disposition is None
    assert conversation.transcript_segments == []
    assert data.get('_recovery_transcript_decoded') is (True if sealed_native else None)


@pytest.mark.asyncio
async def test_rule_discard_keeps_stored_speaker_metadata_with_its_transcript(pipeline, monkeypatch):
    """Resolution runs before relevance; a discard that keeps the stored
    transcript must also keep the speaker metadata describing it."""
    from models.conversation import ConversationSpeakers

    # Exercise the discard arm under rollback; default-on minimums are kept instead.
    monkeypatch.setenv('NOTES_SHORT_CLIP_FLOOR', 'off')
    stored = {'status': 'capture', 'version': 1, 'participant_speaker_ids': [7]}
    transcript = [{'text': 'hmm', 'start': 0, 'end': 1, 'speaker': 'SPEAKER_07', 'speaker_id': 7, 'is_user': False}]

    def resolve(uid, conversation, **kwargs):
        conversation.speaker_resolution = ConversationSpeakers(
            status='resolved', participant_speaker_ids=[7, 100, 101, 102]
        )
        return False

    monkeypatch.setattr(pc, 'resolve_speakers_for_processing', resolve)
    _seed(pipeline, transcript=transcript, speaker_resolution=stored)
    response, counters = await _run_and_verify(pipeline)
    row = pipeline.store.rows[CONVERSATION_PATH]
    assert response == {'status': 'done'}
    assert row['discarded'] is True
    assert row['speaker_resolution'] == stored
    assert counters['verified'] == 1
    for path, data in pipeline.writes:
        if path == CONVERSATION_PATH:
            assert 'speaker_resolution' not in data


@pytest.mark.parametrize('level', ['enhanced', 'standard'])
@pytest.mark.parametrize('status', ['processing', 'failed'])
def test_kept_recovery_preserves_encoded_capture_and_later_audio(pipeline, level, status):
    # A model round-trip can normalize legacy fields without changing speech.
    # Recovery must enrich the row without replacing its durable capture.
    text = 'The synthetic release meeting agreed to ship the tested repair tomorrow.'
    transcript = [{'text': text, 'start': 0, 'end': 30, 'legacy_capture_metadata': list(range(100))}]
    speaker_metadata = {'status': 'capture', 'version': 1, 'participant_speaker_ids': [7]}
    blob = _seed(
        pipeline,
        level=level,
        transcript=transcript,
        speaker_resolution=speaker_metadata,
        status=status,
        sync_relevance_user_kept=status == 'failed',
    )
    row = pipeline.store.rows[CONVERSATION_PATH]
    row['audio_files'].append({'id': 'later-audio'})
    stored_audio = deepcopy(row['audio_files'])
    payload = {
        'id': CID,
        'status': 'completed',
        'structured': {'title': 'Synthetic meeting', 'overview': 'A tested repair will ship tomorrow.'},
        'transcript_segments': [{'text': text, 'start': 0, 'end': 30}],
        'audio_files': [{'id': 'audio-1'}],
        'speaker_resolution': {'status': 'resolved', 'participant_speaker_ids': [99]},
        'relevance_decision': {'trigger': 'server_recovery', 'verdict': 'keep'},
    }
    assert lifecycle.persist_processed_conversation(UID, payload)
    row = pipeline.store.rows[CONVERSATION_PATH]
    assert row['status'] == 'completed' and row['terminal_family'] == 'success'
    assert row['transcript_segments'] == blob
    assert row['audio_files'] == stored_audio
    assert row['speaker_resolution'] == speaker_metadata
    assert row['data_protection_level'] == level
    assert row['structured']['overview']
    pipeline.store.rows[JOB_PATH]['status'] = 'completed'
    counters = {'verified': 0, 'refused': 0, 'errors': 0, 'skipped': 0}
    remaining = selfheal._verify_pending_attempts(
        [{'uid': UID, 'conversation_id': CID, 'job_id': JOB}],
        firestore_client=pipeline.store,
        conversation_reader=conversations_db.get_conversation_raw_snapshot,
        counters=counters,
        now=NOW,
    )
    assert remaining == [] and counters['verified'] == 1 and counters['refused'] == 0


@pytest.mark.asyncio
async def test_server_recovery_of_failed_row_is_fenced_before_processor_persist(pipeline, monkeypatch):
    _seed(pipeline, status='failed', discarded=True)
    process = MagicMock(side_effect=AssertionError('failed terminal must not re-enter processing'))
    monkeypatch.setattr(finalizer, 'process_conversation', process)

    async def payload():
        return {'job_id': JOB, 'dispatch_generation': 1}

    response = await worker.run_listen_finalization_job(SimpleNamespace(json=payload), task_retry_count=0)
    assert response.status_code == 200
    assert pipeline.store.rows[CONVERSATION_PATH]['status'] == 'failed'
    assert pipeline.store.rows[CONVERSATION_PATH]['discarded'] is True
    process.assert_not_called()
    assert not any(path == CONVERSATION_PATH for path, _ in pipeline.writes)


@pytest.mark.parametrize(
    'trigger,has_audio,expected_calls',
    [
        ('server_recovery', True, 0),
        ('server_recovery', False, 0),
        ('capture_end', True, 1),
        ('user_reprocess', True, 0),
    ],
)
def test_recovery_does_not_regenerate_admitted_audio(pipeline, monkeypatch, trigger, has_audio, expected_calls):
    from models.conversation import Conversation
    from utils.conversations.processing_trigger import ProcessingTrigger
    from utils.conversations.relevance import RelevanceDecision

    restoring = trigger == 'user_reprocess'
    _seed(
        pipeline,
        private_cloud_sync_enabled=True,
        folder_id='existing-folder',
        status='failed' if restoring else 'processing',
        discarded=restoring,
    )
    if not has_audio:
        pipeline.store.rows[CONVERSATION_PATH]['audio_files'] = []
    conversation = Conversation(**conversations_db.get_conversation(UID, CID))
    trigger = ProcessingTrigger(trigger)

    def keep(*args, **kwargs):
        kwargs['relevance_observer'](RelevanceDecision('keep', 'rule', 'synthetic_keep', trigger))
        return Structured(title='Synthetic meeting', overview='Synthetic meeting notes'), False

    monkeypatch.setattr(pc, '_get_structured', keep)
    monkeypatch.setattr(pc, 'trigger_conversation_apps', lambda *args, **kwargs: None)
    monkeypatch.setattr(pc, '_extract_memories', lambda *args: None)
    monkeypatch.setattr(pc, 'submit_with_context', lambda *args, **kwargs: None)
    monkeypatch.setattr(pc.conversations_db, 'update_conversation', lambda *args: None)
    factory = MagicMock(return_value=[])
    monkeypatch.setattr(pc.conversations_db, 'create_audio_files_from_chunks', factory)
    effects = []
    result = pc.process_conversation(
        UID,
        'en',
        conversation,
        trigger=trigger,
        user_kept=restoring,
        recovery_transcript_decoded=True,
        defer_derived_effects=True,
        derived_effects_observer=effects.append,
    )
    assert result.status.value == 'completed'
    if restoring:
        stored = pipeline.store.rows[CONVERSATION_PATH]
        assert stored['sync_relevance_user_kept'] is True
        assert stored['status'] == 'completed' and stored['terminal_family'] == 'success'
    effects[0]()
    assert factory.call_count == expected_calls


@pytest.mark.asyncio
async def test_episode_member_recovery_retains_filler_without_paid_discard(pipeline):
    pipeline.occasion.reason = 'occasion_member'
    blob = _seed(
        pipeline, transcript=[{'text': 'hmm', 'start': 0, 'end': 1, 'speaker': 'SPEAKER_00', 'is_user': False}]
    )
    response, counters = await _run_and_verify(pipeline)
    row = pipeline.store.rows[CONVERSATION_PATH]
    assert response == {'status': 'done'}
    assert not row['discarded']
    assert row['transcript_segments'] == blob
    assert counters['verified'] == 1
    assert all(not decision.discard for decision in pipeline.decisions)
    pipeline.paid_notes.assert_not_called()
