"""Separate sync workers converge through the production atomic intake seam.

StrictFirestore checks read-before-write semantics. Its serialized runner below
models successful transaction commits, not Firestore contention/retry internals;
real contention still needs emulator verification (HANDOFF.md).
"""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
import threading
from unittest.mock import MagicMock

import pytest

from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from utils.sync.assignment import assign_in_transaction, needs_fragment_review
from utils.sync.absorption_metrics import record_assignment_metrics
from utils.sync.assignment_errors import (
    SyncAssignmentConflict,
    SyncAssignmentConflictReason,
    SyncAssignmentSuperseded,
)
from database.batch_pipeline_privacy import BatchPrivacyBlocked, assert_batch_write_allowed


@pytest.fixture(scope='module', autouse=True)
def load_dependencies():
    # Imports belong to fixture setup, not the fast-unit behavior timing budget.
    from database import conversations
    from models import conversation, conversation_enums, transcript_segment
    from utils.conversations import deterministic_minimum
    from tests.unit._sync_pipeline_fakes import _build_pipeline_fakes
    from tests.unit.test_conversation_discard_revival import _persist


def chunk(key, timestamp, text='A narrated explanation of this chapter.', device='pendant'):
    return {
        'id': key,
        'started_at': datetime.fromtimestamp(timestamp, timezone.utc),
        'finished_at': datetime.fromtimestamp(timestamp + 9.5, timezone.utc),
        'source': 'omi',
        'client_device_id': device,
        'discarded': False,
        'status': 'completed',
        'transcript_segments': [{'start': 0.0, 'end': 9.5, 'text': text, 'speaker_id': 0, 'is_user': False}],
    }


def intake(store, incoming, *, candidate_id=None, target_id=None):
    # Two independent clients share only their durable store, never a job lock.
    with store.lock:
        result = assign_in_transaction(
            store.transaction(),
            store.collection('users').document('u'),
            incoming,
            candidate_id=candidate_id,
            target_id=target_id,
            decode=deepcopy,
            encode=deepcopy,
            invalidate=lambda payload: None,
        )
        # Production consumes transient metric observations immediately after
        # the successful transaction, before rows can be reused or processed.
        record_assignment_metrics(result[0])
        return result


def conversations(store):
    return [value for key, value in store.rows.items() if key[2] == 'conversations' and not value.get('deleted')]


@pytest.mark.parametrize('has_live_candidate', [False, True])
def test_late_upload_skips_tombstoned_live_overlap_without_absorbing_it(has_live_candidate):
    store = StrictFirestore()
    tombstoned, _, _ = intake(store, chunk('blocked', 1000))
    store.rows[('users', 'u', 'deleted_conversations', 'blocked')] = {'deleted': True}
    if has_live_candidate:
        # Seed independently so the setup does not itself merge the windows.
        live = {**deepcopy(tombstoned), 'id': 'live', 'started_at': chunk('live', 1060)['started_at']}
        store.rows[('users', 'u', 'conversations', 'live')] = live
    before = deepcopy(store.rows[('users', 'u', 'conversations', 'blocked')])
    result, created, survivors = intake(
        store,
        chunk('late-upload', 1070, text='New speech belongs to the surviving conversation.'),
        candidate_id='live' if has_live_candidate else 'blocked',
    )
    assert result['id'] == ('live' if has_live_candidate else 'late-upload')
    assert created is not has_live_candidate
    assert survivors
    assert 'blocked' not in result['sync_merged_from']
    assert store.rows[('users', 'u', 'conversations', 'blocked')] == before


@pytest.mark.parametrize('explicit', [False, True])
def test_tombstoned_but_live_anchor_or_explicit_target_cannot_accept_speech(explicit):
    store = StrictFirestore()
    intake(store, chunk('blocked', 1000))
    store.rows[('users', 'u', 'deleted_conversations', 'blocked')] = {'deleted': True}
    before = deepcopy(store.rows)
    with pytest.raises(SyncAssignmentSuperseded):
        intake(store, chunk('new' if explicit else 'blocked', 1060), target_id='blocked' if explicit else None)
    assert store.rows == before


@pytest.mark.parametrize('second_refusal', [False, True])
def test_deleted_ancestry_replans_once_before_any_write(second_refusal):
    store = StrictFirestore()
    store.rows[('users', 'u')] = {'data_protection_level': 'standard'}
    row, _, _ = intake(store, chunk('canonical', 1000))
    store.rows[('users', 'u', 'conversations', 'canonical')]['sync_merged_from'] = ['deleted-source']
    store.rows[('users', 'u', 'deleted_conversations', 'deleted-source')] = {'deleted': True}
    if second_refusal:
        store.rows[('users', 'u', 'conversations', 'second')] = {
            **deepcopy(row),
            'id': 'second',
            'sync_merged_from': ['other-deleted-source'],
        }
        store.rows[('users', 'u', 'deleted_conversations', 'other-deleted-source')] = {'deleted': True}
    before = deepcopy(store.rows)
    transaction = store.transaction()
    plans = []

    def encode(planned):
        plans.append(planned['id'])
        assert_batch_write_allowed(
            store, transaction, 'u', conversation_ids=[planned['id'], *planned['sync_merged_from']]
        )
        return deepcopy(planned)

    def assign():
        return assign_in_transaction(
            transaction,
            store.collection('users').document('u'),
            chunk('new', 1060),
            candidate_id='second' if second_refusal else 'canonical',
            decode=deepcopy,
            encode=encode,
            invalidate=lambda payload: None,
        )

    assigned, created, survivors = assign()
    assert created and survivors
    assert assigned['id'] not in {'canonical', 'second'}
    assert assigned['sync_merged_from'] == []
    assert [part['text'] for part in assigned['transcript_segments']] == [
        chunk('new', 1060)['transcript_segments'][0]['text']
    ]
    assert (
        store.rows[('users', 'u', 'conversations', 'canonical')] == before[('users', 'u', 'conversations', 'canonical')]
    )
    if second_refusal:
        assert (
            store.rows[('users', 'u', 'conversations', 'second')] == before[('users', 'u', 'conversations', 'second')]
        )
    else:
        assert assigned['id'] == 'new'
    assert len(plans) == (3 if second_refusal else 2)


@pytest.mark.parametrize('reverse', [False, True])
def test_independent_chunk_speakers_survive_merge_and_retry(reverse):
    store = StrictFirestore()
    chunks = [chunk('a', 1000), chunk('b', 1060)]
    for item in chunks:
        item['transcript_segments'][0].update(speaker='SPEAKER_00', speaker_id_scope='sync:' + item['id'])
    for item in reversed(chunks) if reverse else chunks:
        result, _, _ = intake(store, item)
    by_scope = {s['speaker_id_scope']: s['speaker_id'] for s in result['transcript_segments']}
    assert len(set(by_scope.values())) == 2
    for item in chunks:
        result, _, survivors = intake(store, item)
        assert not survivors
        assert {s['speaker_id_scope']: s['speaker_id'] for s in result['transcript_segments']} == by_scope
    assert all(s['speaker'] == 'SPEAKER_00' for s in result['transcript_segments'])


def test_legacy_sync_survivor_gains_audio_aligned_scope_without_renumbering():
    store = StrictFirestore()
    first = chunk('old', 1000)
    first['transcript_segments'][0].update(id='old-segment', speaker='SPEAKER_04', speaker_id=4)
    intake(store, first)
    second = chunk('new', 1060)
    second['transcript_segments'][0].update(id='new-segment', speaker='SPEAKER_00', speaker_id_scope='sync:new')

    result, _, _ = intake(store, second)

    old = next(s for s in result['transcript_segments'] if s['id'] == 'old-segment')
    assert old['speaker_id'] == 4
    assert old['speaker_id_scope'] == 'legacy-conversation:old:4'
    assert {s['speaker_id'] for s in result['transcript_segments']} == {4, 5}


def test_sync_appended_to_live_target_does_not_reuse_live_speaker_id():
    store = StrictFirestore()
    live = chunk('live', 1000)
    live['transcript_segments'][0].update(speaker='SPEAKER_00', speaker_id=98)
    intake(store, live)
    wal = chunk('wal', 1060)
    wal['transcript_segments'][0].update(speaker='SPEAKER_00', speaker_id_scope='sync:content')
    result, _, _ = intake(store, wal, target_id='live')
    assert [s['speaker_id'] for s in result['transcript_segments']] == [98, 100]


def test_assignment_retains_each_source_track_receipt_when_chunks_coalesce():
    store = StrictFirestore()
    first = chunk('first', 1000)
    second = chunk('second', 1060)
    for item, root in ((first, 'root-a'), (second, 'root-b')):
        item['capture_evidence'] = {
            'version': 1,
            'capability': 'source_position',
            'coverage': 'mapped',
            'receipts': [
                {
                    'segment_id': item['id'],
                    'capture_root': root,
                    'clock_epoch': 0,
                    'source_start_frame': 0,
                    'source_end_frame': 100,
                }
            ],
        }
    intake(store, first)
    merged, _, _ = intake(store, second)
    assert {r['capture_root'] for r in merged['capture_evidence']['receipts']} == {'root-a', 'root-b'}
    retried, _, _ = intake(store, second)
    assert len(retried['capture_evidence']['receipts']) == 2


def test_two_jobs_with_stale_empty_lookup_converge():
    store = StrictFirestore()
    barrier = threading.Barrier(2)

    def job(incoming):
        candidate = None  # both lookups happened before either commit
        barrier.wait(timeout=5)
        return intake(store, incoming, candidate_id=candidate)

    with ThreadPoolExecutor(2) as pool:
        jobs = [pool.submit(job, chunk(str(i), 1000 + i * 60)) for i in range(2)]
        results = [job.result(timeout=5) for job in jobs]
    assert len(conversations(store)) == 1
    assert conversations(store)[0]['id'] in {'0', '1'}
    assert all(result[0]['id'] in {'0', '1'} for result in results)
    assert len(conversations(store)[0]['transcript_segments']) == 2


def test_seventy_minutes_of_identical_narration_is_one_recording():
    store = StrictFirestore()
    for i in range(70):
        intake(store, chunk(str(i), 1000 + 60 * i), candidate_id=None)
    rows = conversations(store)
    assert len(rows) == 1
    assert len(rows[0]['transcript_segments']) == 70
    assert rows[0]['sync_relevance'] == 'keep'
    assert rows[0]['discarded'] is False


def test_reverse_order_retry_and_deleted_target(monkeypatch):
    monkeypatch.setenv('SYNC_BACKFILL_ORDER', 'newest')
    store = StrictFirestore()
    later, _, _ = intake(store, chunk('later', 1060))
    earlier, _, _ = intake(store, chunk('earlier', 1000))
    assert earlier['id'] == later['id'] == 'later'
    assert earlier['sync_merged_from'] == []
    assert ('users', 'u', 'conversations', 'earlier') not in store.rows
    assert not store.rows[('users', 'u', 'conversations', 'later')].get('deleted')
    assert [s['start'] for s in earlier['transcript_segments']] == [0, 60]
    retried, created, survivors = intake(store, chunk('retry', 1060))
    assert not created and not survivors and len(retried['transcript_segments']) == 2
    store.rows[('users', 'u', 'conversations', earlier['id'])]['deleted'] = True
    replacement, created, _ = intake(store, chunk('replacement', 1120), target_id=earlier['id'])
    assert created and replacement['id'] != earlier['id']


def test_gap_and_known_devices_keep_independent_recordings():
    store = StrictFirestore()
    intake(store, chunk('a', 1000))
    intake(store, chunk('b', 1060, device='other'))
    intake(store, chunk('c', 2000))
    assert len(conversations(store)) == 3


@pytest.mark.parametrize('is_user,speaker_id', [(False, 0), (True, 1), (None, 99)])
def test_filler_is_preserved_and_promoted_regardless_of_speakers(is_user, speaker_id):
    store = StrictFirestore()
    short = chunk('filler', 1000, 'Mm-hmm. Ha ha ha.')
    short['transcript_segments'][0].update(is_user=is_user, speaker_id=speaker_id)
    review, _, _ = intake(store, short)
    assert review['sync_relevance'] == 'review'
    assert review['discarded'] is False
    assert review['transcript_segments'][0]['text'] == 'Mm-hmm. Ha ha ha.'
    promoted, created, _ = intake(store, chunk('meaningful', 1060, 'Please call the doctor tomorrow.'))
    assert not created and promoted['id'] == review['id']
    assert promoted['sync_relevance'] == 'keep'
    assert promoted['discarded'] is False
    assert promoted['relevance_decision']['verdict'] == 'keep'
    assert promoted['relevance_decision']['trigger'] == 'sync_intake'


@pytest.mark.parametrize('text', ['Help!', 'Yes', 'No', '嗯，请明天联系我', 'I love you', 'Mm 1234', '1234', ''])
def test_ambiguous_or_meaningful_content_fails_open(text):
    assert not needs_fragment_review(chunk('a', 1000, text)['transcript_segments'])


@pytest.mark.parametrize('text', ['Help!', 'No', 'Yes', 'Call me', '明天见', '1234'])
def test_subsecond_meaningful_speech_is_kept(text):
    short = chunk('short', 1000, text)
    short['transcript_segments'][0]['end'] = 0.24
    short['finished_at'] = datetime.fromtimestamp(1000.24, timezone.utc)
    result, _, _ = intake(StrictFirestore(), short)
    assert result['sync_relevance'] == 'keep'
    assert result['discarded'] is False
    assert result['relevance_decision']['verdict'] == 'keep'


def test_separated_fillers_wait_for_finalization_without_losing_transcript_or_audio():
    store = StrictFirestore()
    short = chunk('filler', 1000, 'Mm-hmm.')
    short['transcript_segments'][0]['end'] = 0.24
    short['transcript_segments'].append({'start': 65.0, 'end': 65.32, 'text': 'Hmm.', 'speaker_id': 0})
    short['finished_at'] = datetime.fromtimestamp(1065.32, timezone.utc)
    short['audio_files'] = [{'id': 'retained-audio'}]
    result, _, _ = intake(store, short)
    assert result['discarded'] is False
    assert len(result['transcript_segments']) == 2
    assert result['audio_files'] == short['audio_files']
    assert not result.get('deleted')


@pytest.mark.parametrize(
    'curation',
    [
        {'user_title': 'Saved note'},
        {'starred': True},
        {'folder_user_set': True},
        {'has_photos': True},
        {'sync_relevance_user_kept': True},
    ],
)
def test_curated_filler_is_not_automatically_hidden(curation):
    short = chunk('filler', 1000, 'Mm-hmm.')
    short.update(curation)
    result, _, _ = intake(StrictFirestore(), short)
    assert result['discarded'] is False


@pytest.mark.parametrize('metadata', [{'visibility': 'public'}, {'sync_live_target': True}])
def test_published_or_finished_live_filler_is_not_curation(metadata):
    short = chunk('filler', 1000, 'Mm-hmm.')
    short.update(metadata)
    result, _, _ = intake(StrictFirestore(), short)
    assert result['discarded'] is False


def test_explicitly_restored_fragment_stays_kept_when_live_target_gets_more_filler():
    store = StrictFirestore()
    intake(store, chunk('filler', 1000, 'Mm-hmm.'))
    stored = store.rows[('users', 'u', 'conversations', 'filler')]
    stored.update(discarded=False, sync_relevance='keep', sync_relevance_user_kept=True)
    result, _, _ = intake(store, chunk('more', 1060, 'Hmm.'), target_id='filler')
    assert result['discarded'] is False
    assert result['sync_relevance'] == 'keep'
    assert result['sync_relevance_user_kept'] is True


@pytest.fixture
def independent_job_pipeline():
    """Load the isolated coordinator in setup; the CPU gate measures behavior only."""
    from testing.import_isolation import AutoMockModule, load_module_fresh, stub_modules
    from tests.unit._sync_pipeline_fakes import _build_pipeline_fakes
    from models import conversation, conversation_enums, transcript_segment
    from utils.conversations import deterministic_minimum

    fakes = _build_pipeline_fakes()
    fakes.update(
        {
            'models.conversation': conversation,
            'models.conversation_enums': conversation_enums,
            'models.transcript_segment': transcript_segment,
            'utils.conversations.deterministic_minimum': deterministic_minimum,
        }
    )
    lifecycle = AutoMockModule('utils.conversations.lifecycle')
    fakes['utils.conversations.lifecycle'] = lifecycle
    bridge = AutoMockModule('utils.sync.bridge')
    bridge.finish_sync_bridges = lambda uid, cid: cid
    fakes['utils.sync.bridge'] = bridge
    with stub_modules(fakes):
        pipeline = load_module_fresh(
            'utils.sync.legacy_segment_core', Path(__file__).resolve().parents[2] / 'utils/sync/legacy_segment_core.py'
        )
        # The episodes intake attach is fail-open; the harness stand-in skips like
        # a user whose app never called the episodes API, keeping the overlay's
        # deferred service import out of this file's behavior timing budget.
        pipeline.schedule_synced_intake_attach = lambda uid, cid, row: None
        yield pipeline, transcript_segment, lifecycle


def test_real_process_segment_two_independent_job_responses(independent_job_pipeline, monkeypatch):
    # This case exercises the eager assignment/processing boundary; holds have their own consumer suite.
    monkeypatch.setenv('SYNC_PROCESSING_HOLD_ENABLED', 'false')
    pipeline, transcript_segment, lifecycle = independent_job_pipeline
    store = StrictFirestore()
    barrier = threading.Barrier(2)
    pipeline.get_syncing_file_temporal_signed_url = lambda path: path
    pipeline.get_prerecorded_service = lambda language: ('test', None, 'test')
    pipeline.prerecorded = lambda *a, **kw: ([{}], 'en')
    pipeline.postprocess_words = lambda *a: [
        transcript_segment.TranscriptSegment(
            text='This narrated chapter describes our history.',
            start=0,
            end=9.5,
            speaker='SPEAKER_00',
            is_user=False,
        )
    ]
    pipeline.identify_speakers_for_segments = lambda *a, **kw: None
    pipeline.get_timestamp_from_path = float
    pipeline.get_wav_duration = lambda path: 60

    def expose_failure(error, **kwargs):
        raise error

    pipeline.failure_from_exception = expose_failure

    def stale_lookup(*args):
        barrier.wait(timeout=5)
        return None

    pipeline.get_closest_conversation_to_timestamps = stale_lookup
    lifecycle.ingest_sync_conversation = lambda uid, incoming, **kw: intake(store, incoming, **kw)
    responses = [{'new_memories': set(), 'updated_memories': set()} for _ in range(2)]
    errors = [[], []]
    with ThreadPoolExecutor(2) as pool:
        jobs = [
            pool.submit(pipeline.process_segment, str(1000 + i * 60), 'u', responses[i], threading.Lock(), errors[i])
            for i in range(2)
        ]
        assert all(job.result(timeout=5) for job in jobs), errors
    assert errors == [[], []]
    assert len(conversations(store)) == 1
    assert len(conversations(store)[0]['transcript_segments']) == 2
    # Responses can name pre-bridge IDs; durable redirects converge to one row.
    assert len(conversations(store)) == 1

    pipeline.conversations_db.get_conversation = lambda *a, **_kwargs: {
        'status': 'completed',
        'sync_relevance': 'review',
        'transcript_segments': chunk('a', 1000, 'Mm-hmm')['transcript_segments'],
    }
    pipeline.process_conversation = MagicMock()
    pipeline._reprocess_conversation_after_update('u', 'a', 'en')
    pipeline.process_conversation.assert_called_once()  # Occasion-aware finalization owns the aggregate verdict.

    # Everything the rules cannot settle is assessed as a sync update, with
    # the stored restore marker the wire model does not carry.
    pipeline.conversations_db.get_conversation = lambda *a, **_kwargs: {
        'sync_relevance': 'keep',
        'sync_relevance_user_kept': True,
        'transcript_segments': chunk('a', 1000, 'Oh')['transcript_segments'],
    }
    pipeline.deserialize_conversation = MagicMock()
    pipeline._reprocess_conversation_after_update('u', 'a', 'en')
    kwargs = pipeline.process_conversation.call_args.kwargs
    assert kwargs['trigger'] is pipeline.ProcessingTrigger.SYNC_UPDATE
    assert kwargs['user_kept'] is True

    pipeline._reprocess_conversation_after_update = MagicMock()
    pipeline._reprocess_merged_conversations('u', {'_merged': {'new': 'en', 'old': 'en'}, 'new_memories': {'new'}})
    calls = pipeline._reprocess_conversation_after_update.call_args_list
    assert [tuple(call.args) for call in calls] == [('u', 'new', 'en'), ('u', 'old', 'en')]


@pytest.mark.parametrize('level', ['standard', 'enhanced'])
def test_firestore_adapter_roundtrips_encoded_transcripts(monkeypatch, level):
    from database import conversations as db

    store = StrictFirestore()
    monkeypatch.setattr(db, '_sync_conversation_search_index', lambda *a: None)
    first = chunk('first', 1000)
    first['data_protection_level'] = level
    second = chunk('second', 1060)
    second['data_protection_level'] = level
    result, created, _ = db.assign_sync_conversation('u', first, firestore_client=store)
    assert created
    result, created, _ = db.assign_sync_conversation('u', second, firestore_client=store)
    assert not created and result['id'] == 'first'
    raw = conversations(store)[0]
    assert isinstance(raw['transcript_segments'], str if level == 'enhanced' else bytes)
    decoded = db._decode_transcript_segments_strict('u', raw['transcript_segments'], True)
    assert len(decoded) == 2
    assert [segment['start'] for segment in decoded] == [0, 60]


def test_stale_processor_cannot_erase_new_chunks_or_remove_search_row(monkeypatch):
    from database import conversations as db
    from tests.unit.test_conversation_discard_revival import _persist

    sync = MagicMock()
    remove = MagicMock()
    monkeypatch.setattr(db, '_sync_conversation_search_index', sync)
    monkeypatch.setattr(db, '_delete_conversation_search_index', remove)
    persisted, ref = _persist(monkeypatch, {'sync_content_revision': 2, 'transcript_segments': ['retained']})
    assert not persisted and ref.written is None
    sync.assert_called_once()
    remove.assert_not_called()


def test_bridge_allocates_donor_clusters_without_colliding_with_survivor():
    store = StrictFirestore()
    a, b = chunk('a', 1000), chunk('b', 1240)
    for item in [a, b]:
        item['transcript_segments'][0].update(speaker='SPEAKER_00', speaker_id_scope='sync:' + item['id'])
        intake(store, item)
    result, _, _ = intake(store, chunk('bridge', 1120))
    mapped = {
        s.get('speaker_id_scope'): s['speaker_id'] for s in result['transcript_segments'] if s.get('speaker_id_scope')
    }
    assert mapped['sync:a'] != mapped['sync:b']
    replay, _, _ = intake(store, b)
    replay_mapped = {
        s.get('speaker_id_scope'): s['speaker_id'] for s in replay['transcript_segments'] if s.get('speaker_id_scope')
    }
    assert all(replay_mapped[key] == value for key, value in mapped.items())
    assert replay_mapped['legacy-conversation:a:0'] == mapped['sync:a']


def test_labeled_sync_row_receives_later_same_capture_chunk_without_becoming_a_donor():
    store = StrictFirestore()
    saved, _, _ = intake(store, chunk('manual', 1000))
    saved['manual_speaker_assignments'] = {
        'generation': 1,
        'speakers': {'0': {'generation': 1, 'person_id': 'new', 'is_user': False}},
    }
    store.rows[('users', 'u', 'conversations', 'manual')] = saved
    result, created, _ = intake(store, chunk('next', 1060))
    assert not created and result['id'] == 'manual'
    assert len(result['transcript_segments']) == 2
    assert all(segment.get('person_id') == 'new' for segment in result['transcript_segments'])
    assert not store.rows[('users', 'u', 'conversations', 'manual')].get('deleted')
    assert ('users', 'u', 'conversations', 'next') not in store.rows


@pytest.mark.parametrize('explicit', [False, True])
def test_labeled_donor_does_not_extend_or_bridge_survivor(explicit):
    store = StrictFirestore()
    intake(store, chunk('a', 1000))
    intake(store, chunk('b', 1240))
    for cid in ('a', 'b'):
        store.rows[('users', 'u', 'conversations', cid)]['manual_speaker_assignments'] = {
            'segments': {cid: {'generation': 1, 'person_id': cid, 'is_user': False}}
        }
    donor = deepcopy(store.rows[('users', 'u', 'conversations', 'b')])
    result, _, _ = intake(store, chunk('bridge', 1120), target_id='a' if explicit else None)
    assert result['id'] == 'a'
    assert result['finished_at'] == chunk('bridge', 1120)['finished_at']
    assert result['sync_merged_from'] == []
    assert store.rows[('users', 'u', 'conversations', 'b')] == donor


def test_labeled_retry_retarget_is_terminal_without_writes():
    from utils.sync.assignment_errors import SyncAssignmentSuperseded

    store = StrictFirestore()
    intake(store, chunk('a', 1000))
    intake(store, chunk('b', 1240))
    store.rows[('users', 'u', 'conversations', 'a')]['manual_speaker_assignments'] = {'generation': 1}
    before = deepcopy(store.rows)
    with pytest.raises(SyncAssignmentSuperseded, match='manual speaker'):
        intake(store, chunk('a', 1000), target_id='b')
    assert store.rows == before


@pytest.mark.parametrize('donor_start,target_start', [(1000, 1240), (1240, 1000)])
def test_unlabeled_explicit_target_excludes_labeled_donor_extent(donor_start, target_start):
    store = StrictFirestore()
    intake(store, chunk('donor', donor_start))
    intake(store, chunk('target', target_start))
    store.rows[('users', 'u', 'conversations', 'donor')]['manual_speaker_assignments'] = {'generation': 1}
    before = deepcopy(store.rows[('users', 'u', 'conversations', 'donor')])
    result, _, _ = intake(store, chunk('bridge', 1120), target_id='target')
    assert result['id'] == 'target'
    assert result['started_at'] == chunk('expected', min(target_start, 1120))['started_at']
    assert result['finished_at'] == chunk('expected', max(target_start, 1120))['finished_at']
    assert store.rows[('users', 'u', 'conversations', 'donor')] == before


def _smart_merge_pair(store):
    """A live survivor 'p' that absorbed live 'n' (database/smart_merge.py), as stored."""
    survivor = chunk('p', 1000, text='We should head out for dinner soon.')
    survivor['transcript_segments'].append(
        {'start': 600.0, 'end': 609.5, 'text': 'The pasta place is still open.', 'speaker_id': 1, 'is_user': False}
    )
    survivor['finished_at'] = datetime.fromtimestamp(1609.5, timezone.utc)
    survivor['smart_merge'] = {'role': 'survivor', 'revision': 1, 'refreshed_revision': 1}
    donor = chunk('n', 1600, text='The pasta place is still open.')
    donor.update(
        deleted=True,
        discarded=True,
        sync_merged_into='p',
        sync_content_revision=1,
        smart_merge={'role': 'donor', 'survivor_id': 'p'},
    )
    store.rows[('users', 'u', 'conversations', 'p')] = survivor
    store.rows[('users', 'u', 'conversations', 'n')] = donor


def test_late_repair_audio_for_a_smart_merge_donor_lands_in_the_survivor(monkeypatch):
    monkeypatch.setenv('SYNC_LINEAGE_RESOLVE_UID_ALLOWLIST', '')
    store = StrictFirestore()
    _smart_merge_pair(store)
    from tests.unit.test_sync_lineage_dedupe_replay import prove

    repeat = chunk('wal-repeat', 1600, text='The pasta place is still open.')
    prove(repeat, store.rows[('users', 'u', 'conversations', 'p')])
    result, created, survivors = intake(store, repeat, target_id='n')
    assert result['id'] == 'p' and not created and len(survivors) == 1  # receipt-only proof drops nothing
    assert result['sync_live_target'] is True
    fresh = chunk('wal-new', 1620, text='Let us order the mushroom one.')
    result, created, survivors = intake(store, fresh, target_id='n')
    assert result['id'] == 'p' and not created and len(survivors) == 1
    assert ('users', 'u', 'conversations', 'wal-new') not in store.rows


def test_repeated_late_repair_to_revisioned_smart_survivor_appends(monkeypatch):
    monkeypatch.setenv('SYNC_LINEAGE_RESOLVE_UID_ALLOWLIST', '')
    store = StrictFirestore()
    _smart_merge_pair(store)
    store.rows[('users', 'u', 'conversations', 'p')]['sync_content_revision'] = 1
    from tests.unit.test_sync_lineage_dedupe_replay import prove

    first = chunk('wal-repeat-1', 1600, text='The pasta place is still open.')
    second = chunk('wal-repeat-2', 1600, text='The pasta place is still open.')
    prove(first, store.rows[('users', 'u', 'conversations', 'p')])
    result, created, survivors = intake(store, first, target_id='n')
    assert result['id'] == 'p' and not created and len(survivors) == 1
    prove(second, store.rows[('users', 'u', 'conversations', 'p')])
    result, created, survivors = intake(store, second, target_id='n')
    assert result['id'] == 'p' and not created and len(survivors) == 1
    assert result['sync_live_target'] is True


def test_repair_audio_for_a_donor_whose_survivor_was_deleted_is_superseded():
    store = StrictFirestore()
    _smart_merge_pair(store)
    store.rows[('users', 'u', 'conversations', 'p')]['deleted'] = True
    with pytest.raises(SyncAssignmentSuperseded):
        intake(store, chunk('wal-late', 1620), target_id='n')


@pytest.mark.parametrize('start,joins', [(1620, True), (9000, False)])
def test_sync_bridge_donor_targets_follow_the_redirect_only_for_audio_of_that_time(start, joins):
    store = StrictFirestore()
    _smart_merge_pair(store)
    store.rows[('users', 'u', 'conversations', 'n')].pop('smart_merge')
    store.rows[('users', 'u', 'conversations', 'p')].pop('smart_merge')
    result, created, _ = intake(store, chunk('wal-other', start), target_id='n')
    assert (result['id'], created) == (('p', False) if joins else ('wal-other', True))


def _sealed_source(store):
    """A merge has copied this row's words, and replaces the row next."""
    source = chunk('source', 1000) | {'sync_content_revision': 1, 'status': 'merging', 'merge_job_id': 'job'}
    source |= {'transcript_corrections_moved_to': 'merged', 'record_lane_owner': 'batch_live_v1'}
    store.rows[('users', 'u', 'conversations', 'source')] = deepcopy(source)
    store.rows[('users', 'u', 'conversations', 'merged')] = chunk('merged', 1000)
    return source


@pytest.mark.parametrize(
    ('found', 'home'), [('target_id', 'merged'), ('candidate_id', 'late')], ids=['named by the phone', 'found by time']
)
def test_late_words_stay_out_of_a_conversation_a_merge_is_about_to_empty(found, home):
    """The merged conversation is final by then, so words for a source the phone names go there."""
    store = StrictFirestore()
    source = _sealed_source(store)
    upload = chunk('late', 1012)
    upload['transcript_segments'][0]['speaker_id_scope'] = 'sync:late'  # Every sync upload names its file.
    result, created, survivors = intake(store, deepcopy(upload), **{found: 'source'})
    assert created is (home == 'late') and result['id'] == home and len(survivors) == 1
    assert store.rows[('users', 'u', 'conversations', 'source')] == source
    said = deepcopy(store.rows[('users', 'u', 'conversations', home)]['transcript_segments'])
    assert len(said) == (2 if home == 'merged' else 1)
    # The worker stopped before it recorded the upload, and runs again.
    result, created, _ = intake(store, deepcopy(upload), **{found: 'source'})
    assert not created and result['id'] == home
    assert store.rows[('users', 'u', 'conversations', home)]['transcript_segments'] == said
    assert store.rows[('users', 'u', 'conversations', 'source')] == source


@pytest.mark.parametrize('fence', [{'_batch_redrive_target': True}, {'_batch_replace_live': {'start': 0, 'end': 9e9}}])
def test_a_recordings_own_batch_words_wait_while_a_merge_empties_it(fence):
    """Settling them as deleted would drop them for good."""
    store = StrictFirestore()
    source = _sealed_source(store)
    with pytest.raises(SyncAssignmentConflict) as refused:
        intake(store, chunk('late', 1012) | fence, target_id='source')
    assert refused.value.subtype == SyncAssignmentConflictReason.RECORD_FINALIZE_PENDING
    assert store.rows[('users', 'u', 'conversations', 'source')] == source


def _tombstone(store, conversation_id):
    store.rows[('users', 'u', 'deleted_conversations', conversation_id)] = {'conversation_id': conversation_id}


def test_reupload_never_recreates_a_hard_deleted_conversation_id():
    store = StrictFirestore()
    _tombstone(store, 'deleted')
    with pytest.raises(SyncAssignmentSuperseded):
        intake(store, chunk('deleted', 1000))
    assert conversations(store) == []


def test_hard_deleted_explicit_target_is_not_replaced_temporally():
    store = StrictFirestore()
    _tombstone(store, 'deleted-target')
    with pytest.raises(SyncAssignmentSuperseded):
        intake(store, chunk('wal', 1000), target_id='deleted-target')
    assert conversations(store) == []


def test_tombstone_of_another_id_still_creates_and_appends():
    store = StrictFirestore()
    _tombstone(store, 'unrelated')
    first, created, _ = intake(store, chunk('first', 1000))
    assert created and first['id'] == 'first'
    second, created, _ = intake(store, chunk('second', 1012))
    assert not created and second['id'] == 'first'


def test_adapter_retires_sync_merge_donors_and_terminal_target(monkeypatch):
    from database import conversations as db, conversation_quiet_checks as checks
    from google.cloud import firestore

    store = StrictFirestore()
    monkeypatch.setattr(db, '_sync_conversation_search_index', lambda *a: None)
    monkeypatch.setattr(db, '_delete_conversation_search_index', lambda *a: None)
    monkeypatch.setattr(db, 'invalidate_people_stats_cache', lambda *a: None)
    for cid, timestamp in [('a', 1000), ('b', 1240)]:
        incoming = chunk(cid, timestamp)
        incoming['data_protection_level'] = 'standard'
        db.assign_sync_conversation('u', incoming, firestore_client=store)
        store.rows[('conversation_finalization_jobs', checks.quiet_check_id('u', cid))] = {
            'kind': 'listen_quiet_check',
            'status': 'waiting_quiet',
            'dispatch_generation': 1,
            'reconcile_after_at': incoming['finished_at'],
        }
    bridge = chunk('bridge', 1120)
    bridge['data_protection_level'] = 'standard'
    result, _, _ = db.assign_sync_conversation('u', bridge, firestore_client=store)
    donor_ids = result['sync_merged_from']
    assert donor_ids
    for cid in [result['id'], *donor_ids]:
        job = store.rows[('conversation_finalization_jobs', checks.quiet_check_id('u', cid))]
        assert job['status'] == 'quiet_done'
        assert job['reconcile_after_at'] is firestore.DELETE_FIELD


def test_adapter_preserves_live_sync_target_quiet_check(monkeypatch):
    from database import conversations as db, conversation_quiet_checks as checks

    store = StrictFirestore()
    monkeypatch.setattr(db, '_sync_conversation_search_index', lambda *a: None)
    monkeypatch.setattr(db, 'invalidate_people_stats_cache', lambda *a: None)
    live = chunk('live', 1000)
    live.update(status='in_progress', data_protection_level='standard')
    store.rows[('users', 'u', 'conversations', 'live')] = live
    job_path = ('conversation_finalization_jobs', checks.quiet_check_id('u', 'live'))
    store.rows[job_path] = {'kind': 'listen_quiet_check', 'status': 'waiting_quiet', 'dispatch_generation': 1}
    incoming = chunk('sync', 1060)
    incoming['data_protection_level'] = 'standard'
    db.assign_sync_conversation('u', incoming, target_id='live', firestore_client=store)
    assert store.rows[job_path]['status'] == 'waiting_quiet'


@pytest.mark.parametrize('decided_by', ['model', 'jev', 'deterministic', 'rule'])
@pytest.mark.parametrize('initial_text', ['Mm-hmm.', 'We agreed to meet on Friday.'])
def test_meaningful_append_invalidates_automatic_discard_of_older_content(decided_by, initial_text):
    from utils.conversations.fragment_visibility import is_relevance_discarded

    store = StrictFirestore()
    first = chunk('filler', 1000, initial_text)
    initial, _, _ = intake(store, first)
    stored = store.rows[('users', 'u', 'conversations', initial['id'])]
    stored.update(
        discarded=True,
        relevance_decision=dict(
            verdict='discard',
            decided_by=decided_by,
            reason='filler_only' if decided_by == 'rule' else 'model_discard',
            arm='jev',
        ),
    )
    revision = stored['sync_content_revision']
    # A transport replay is not new content and must retain its assessed verdict.
    replay, _, _ = intake(store, first)
    if decided_by != 'rule':
        assert replay['relevance_decision'] == stored['relevance_decision']
        assert is_relevance_discarded(replay)
    promoted, _, _ = intake(store, chunk('meaningful', 1060, 'Please call the doctor tomorrow.'))
    assert promoted['sync_content_revision'] > revision
    assert promoted['sync_relevance'] == 'keep' and not promoted['discarded']
    assert promoted['relevance_decision'] is None
    assert not is_relevance_discarded(promoted)


def test_more_filler_does_not_invalidate_a_final_model_discard():
    from utils.conversations.fragment_visibility import is_relevance_discarded

    store = StrictFirestore()
    initial, _, _ = intake(store, chunk('filler', 1000, 'Mm-hmm.'))
    stored = store.rows[('users', 'u', 'conversations', initial['id'])]
    decision = dict(verdict='discard', decided_by='model', reason='model_discard')
    stored.update(discarded=True, relevance_decision=decision)
    expanded, _, _ = intake(store, chunk('more', 1060, 'Hmm.'))
    assert expanded['sync_relevance'] == 'review'
    assert expanded['relevance_decision'] == decision
    assert is_relevance_discarded(expanded)


def test_idle_contributors_keep_stored_mode_until_ordinary_speech_joins():
    store = StrictFirestore()
    marker = dict(mode='title_emoji_full_on_open', period='2026-11', opened_at=None)
    first = dict(chunk('original', 1000), _batch_idle_marker=marker)
    result, created, survivors = intake(store, first)
    assert created and survivors
    stored = dict(marker, conversation_id=result['id'])
    assert conversations(store)[0]['idle_backlog'] == stored
    later = dict(
        chunk('next', 1030, text='Second idle piece of speech.'), _batch_idle_marker={**marker, 'mode': 'full'}
    )
    _, _, survivors = intake(store, later)
    assert survivors and conversations(store)[0]['idle_backlog'] == stored
    assert conversations(store)[0]['deferred'] is True
    _, _, survivors = intake(store, chunk('ordinary', 1060, text='Ordinarily funded speech joined later.'))
    assert survivors and len(conversations(store)) == 1
    row = conversations(store)[0]
    assert not row.get('idle_backlog') and row['deferred'] is False
    assert len(row['transcript_segments']) == 3


def _mark_processed(store, conversation_id):
    store.rows[('users', 'u', 'conversations', conversation_id)]['summary_completed_at'] = 1.0


def test_new_audio_joins_the_processed_row_it_touches_when_an_earlier_one_is_out_of_reach():
    # One talk delivered out of order, each piece summarised before the next lands.
    store = StrictFirestore()
    intake(store, chunk('a', 1000))
    _mark_processed(store, 'a')
    intake(store, chunk('c', 1200))
    _mark_processed(store, 'c')
    # 'b' touches both processed rows: the earlier one takes it and 'c' keeps its notes.
    bridged, created, _ = intake(store, chunk('b', 1100))
    assert bridged['id'] == 'a' and not created
    # 'd' touches only 'c'. 'a' is reachable through 'c' but is 190 s from 'd'.
    joined, created, _ = intake(store, chunk('d', 1300))
    assert joined['id'] == 'c' and not created
    assert [s['start'] for s in joined['transcript_segments']] == [0, 100]
    rows = {row['id']: row for row in conversations(store)}
    assert set(rows) == {'a', 'c'}
    assert len(rows['a']['transcript_segments']) == 2
    assert not any(row.get('sync_merged_into') for row in store.rows.values())
    # A replay of the same input lands on the same row.
    replayed, created, survivors = intake(store, chunk('d', 1300))
    assert replayed['id'] == 'c' and not created and not survivors
    assert {row['id'] for row in conversations(store)} == {'a', 'c'}


def test_new_audio_between_two_processed_rows_still_joins_the_earlier_one():
    store = StrictFirestore()
    for key, at in (('a', 1000), ('c', 1200)):
        intake(store, chunk(key, at))
        _mark_processed(store, key)
    joined, created, _ = intake(store, chunk('b', 1100))
    assert joined['id'] == 'a' and not created
    assert {row['id'] for row in conversations(store)} == {'a', 'c'}


def test_new_audio_that_touches_no_processed_row_keeps_the_earliest_parent_choice():
    store = StrictFirestore()
    for key, at in (('a', 1000), ('c', 1200), ('u', 1400)):
        intake(store, chunk(key, at))
        _mark_processed(store, key)
    for key, at in (('v', 1300), ('b', 1100)):
        intake(store, chunk(key, at))
    # 'u' has no notes yet and sits between the new audio and the processed rows.
    del store.rows[('users', 'u', 'conversations', 'u')]['summary_completed_at']
    joined, created, _ = intake(store, chunk('e', 1500))
    # The earliest processed row stays the parent choice, so 'c' is excluded and keeps 'u' apart.
    assert joined['id'] == 'u' and not created
    rows = {row['id']: row for row in conversations(store)}
    assert [(key, len(row['transcript_segments'])) for key, row in sorted(rows.items())] == [
        ('a', 2),
        ('c', 2),
        ('u', 2),
    ]
    assert not any(row.get('sync_merged_into') for row in store.rows.values())


# SCA-9435: a conversation with saved phone audio keeps its own id, and new audio beside it is never refused.
SAVED = 'record_wal_device_original_v1'


def saved_neighbours():
    """An ordinary conversation, then one with saved phone audio, both within reach of audio at 1030."""
    store = StrictFirestore()
    row, _, _ = intake(store, chunk('seed', 1000))
    del store.rows[('users', 'u', 'conversations', 'seed')]
    for cid, at in (('plain', 1000), ('held', 1060)):
        times = {key: chunk(cid, at)[key] for key in ('started_at', 'finished_at')}
        segments = [{**row['transcript_segments'][0], 'id': f'{cid}-line', 'text': f'Words spoken in {cid}.'}]
        store.rows[('users', 'u', 'conversations', cid)] = {
            **deepcopy(row),
            **times,
            'id': cid,
            'transcript_segments': segments,
        }
    store.rows[('users', 'u', 'sync_assignment', 'recent')] = {
        'entries': [
            {
                **{key: chunk(cid, at)[key] for key in ('started_at', 'finished_at', 'source', 'client_device_id')},
                'id': cid,
                'is_locked': False,
            }
            for cid, at in (('plain', 1000), ('held', 1060))
        ]
    }
    return store


def test_new_audio_joins_a_conversation_with_saved_phone_audio():
    store = saved_neighbours()
    del store.rows[('users', 'u', 'conversations', 'plain')]
    store.rows[('users', 'u', 'conversations', 'held')][SAVED] = 1
    result, created, survivors = intake(store, chunk('late', 1075, text='More of the same talk.'), candidate_id='held')
    assert result['id'] == 'held' and not created and survivors
    assert store.rows[('users', 'u', 'conversations', 'held')][SAVED] == 1


@pytest.mark.parametrize('saved', [False, True])
def test_new_audio_between_conversations_never_absorbs_saved_phone_audio(saved):
    store = saved_neighbours()
    held = store.rows[('users', 'u', 'conversations', 'held')]
    if saved:
        held[SAVED] = 1
    before = deepcopy(held)
    result, created, survivors = intake(store, chunk('late', 1030, text='Said in between.'), candidate_id='plain')
    # Either way the audio lands in the earlier conversation. Without the mark the later one is absorbed too.
    assert result['id'] == 'plain' and not created and survivors
    assert (store.rows[('users', 'u', 'conversations', 'held')] == before) is saved
    assert ('held' in result['sync_merged_from']) is not saved


def test_a_neighbour_may_join_a_conversation_with_saved_phone_audio():
    store = saved_neighbours()
    store.rows[('users', 'u', 'conversations', 'held')][SAVED] = 1
    # The marked conversation keeps its id, so its archived audio stays within reach of a deletion.
    result, created, survivors = intake(store, chunk('late', 1030, text='Said in between.'), target_id='held')
    assert result['id'] == 'held' and not created and survivors
    assert 'plain' in result['sync_merged_from']


def test_a_retry_held_by_a_conversation_with_saved_phone_audio_returns_to_it():
    store = saved_neighbours()
    held = store.rows[('users', 'u', 'conversations', 'held')]
    held[SAVED] = 1
    plain = deepcopy(store.rows[('users', 'u', 'conversations', 'plain')])
    result, created, _ = intake(store, chunk('held', 1060, text='Words spoken in held.'), candidate_id='plain')
    assert result['id'] == 'held' and not created
    assert store.rows[('users', 'u', 'conversations', 'plain')] == plain
    assert len(store.rows[('users', 'u', 'conversations', 'held')]['transcript_segments']) == 1
