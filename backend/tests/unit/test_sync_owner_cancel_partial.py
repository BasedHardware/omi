"""The owner deletes a recording whose upload is only partly in a conversation.

``already_processed`` is the final answer: the request is recorded and every waiting piece is
stopped and erased before it.
"""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
import struct
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from config.record_audio import record_identity
from config.sync_owner_cancel import owner_cancelled
from database.sync_ledger import batch_ledger_owes_held_units
from tests.unit.test_batch_pipeline_scheduler import MemoryStore, item
from tests.unit.test_sync_owner_cancel import (
    CONTENT,
    JOB,
    OTHER,
    OWNER,
    FakeEraser,
    _Blob,
    accepted,
    admit,
    assert_request_recorded,
    cancel,
    chain,
    park,
    publish,
    queue_of,
    recognise,
)
from utils.batch_pipeline import go_session, live_upload, owner_cancel, owner_cancel_erase
from utils.batch_pipeline import intake as batch_intake
from utils.batch_pipeline.capture_decode import decode_units
from utils.batch_pipeline.owner_cancel import Outcome
from utils.batch_pipeline.scheduler import Scheduler, owner_key
from utils.other import storage
from utils.sync import legacy_dark, wal_receipt_lookup

PARTIAL = {
    'status': 'partial',
    'job_id': JOB,
    'dispatch_protocol': 'batch_v1',
    'result': {
        'outcome': 'partial',
        'new_memories': ['conv-1'],
        'updated_memories': [],
        'errors': [],
        'failed_segments': 1,
        'held_segments': 1,
        'total_segments': 2,
    },
}


def ledger_of(store):
    return store.rows['content', f'{OWNER}/{CONTENT}']


def partly_published(segments=('a', 'b'), **kwargs):
    store = MemoryStore()
    admit(store, list(segments), **kwargs)
    publish(store, 'a', 'conv-1')
    return store


def waiting(store):
    pass


def allowance_held(store, *segments):
    held = {
        'state': 'allowance_held',
        'merge_pending': False,
        'token': '',
        'lease_until': 0.0,
        'allowance_held_at': 5.0,
    }
    segments = segments or ('b',)
    for segment in segments:
        store.rows['jobs', segment].update(held)
    ready = [key[1] for key, row in store.rows.items() if key[0] == 'jobs' and row['state'] == 'ready']
    queue_of(store).update(head=ready[0] if ready else '', tail=ready[-1] if ready else '')
    key = owner_key(OWNER)
    count = {'held_count': len(segments), 'active': True}
    store.rows['allowance_holds', key] = {'owner_key': key, 'owner_id': OWNER, **count}


def parked(store):
    park(store, 'b')
    queue_of(store).update(head='', tail='')


@pytest.mark.parametrize('ledger', [None, PARTIAL], ids=['processing', 'partial'])
@pytest.mark.parametrize('leave', [waiting, parked])
def test_waiting_pieces_are_stopped_and_erased_before_already_processed(leave, ledger):
    store = partly_published(ledger=deepcopy(ledger))
    leave(store)
    published = deepcopy((store.rows['jobs', 'a'], store.rows['results', 'a']))
    eraser = FakeEraser(store)

    result = cancel(store, eraser)

    assert result.outcome is Outcome.ALREADY_PROCESSED
    assert result.conversation_ids == ('conv-1',)
    assert_request_recorded(store)
    assert eraser.deleted_uris == ['gs://synthetic/b']
    assert ('jobs', 'b') not in store.rows
    # Text already in a conversation, and what its follow-ups read, stay as they were.
    assert (store.rows['jobs', 'a'], store.rows['results', 'a']) == published
    # The published unit is asked to close the upload, with the stopped one settled as empty.
    assert eraser.settled == [(('b',), ('a',))]
    assert store.rows['results', 'b']['projection_state'] == 'erased'
    assert chain(store) == []
    assert Scheduler(store).pull(201, 5) == []


@pytest.mark.parametrize('who', ['owner', 'waited', 'recorded before this field'])
def test_the_log_says_when_the_app_may_have_asked(caplog, who):
    store = MemoryStore()
    admit(store, ['a', 'b'])
    if who == 'waited':
        allowance_held(store, 'a')
    eraser = FakeEraser(store, fail_units=1)
    assert cancel(store, eraser).erasure == 'pending'
    if who == 'owner':  # It begins to wait after the request, which was somebody's.
        store.rows['jobs', 'b']['allowance_held_at'] = 5.0
    if who == 'recorded before this field':
        del store.rows['intakes', JOB][owner_cancel.WAITED_FIELD]
    with caplog.at_level('INFO'):
        for now in (400.0, 500.0):
            assert cancel(store, eraser, now=now).erasure == 'complete'
    erased = [record.getMessage() for record in caplog.records if ' asked_by=' in record.getMessage()]
    assert len(erased) == 1 and f'erasure=complete asked_by={"owner" if who == "owner" else "unknown"} ' in erased[0]


def test_an_upload_that_waited_for_the_allowance_is_erased_with_its_originals():
    """The phone was told that the server copy goes, and after its answer it does not ask again."""
    store = MemoryStore()
    admit(store, ['a', 'b'])
    store.rows['intakes', JOB]['raw_capture_paths'] = [path_of(T)]
    allowance_held(store, 'b')
    eraser = FakeEraser(store)
    result = cancel(store, eraser)
    assert (result.outcome, result.erasure) == (Outcome.CANCELLED, 'complete')
    assert not {('jobs', 'a'), ('jobs', 'b')} & set(store.rows)
    assert eraser.kept_archives == [()]
    hold = store.rows.get(('allowance_holds', owner_key(OWNER)), {})
    assert not hold.get('held_count') and not hold.get('active')
    assert 'expires_at' in store.rows['intakes', JOB]


def test_under_a_legal_hold_the_upload_is_stopped_and_erased_only_afterwards():
    store = MemoryStore()
    admit(store, ['a', 'b', 'c'])
    for segment, state in (('b', 'completed'), ('c', 'quarantine_held')):
        publish(store, segment, None, disposition='superseded', state=state)
    settled, eraser = deepcopy(store.rows['jobs', 'b']), FakeEraser(store)
    assert accepted(cancel(store, eraser, erase=False))
    assert store.rows['jobs', 'a']['state'] == store.rows['jobs', 'c']['state'] == 'privacy_blocked'
    assert store.rows['jobs', 'b'] == settled  # it ended without text, so there is nothing to stop
    assert accepted(cancel(store, eraser, erase=False, now=150.0))
    assert (eraser.deleted_uris, eraser.archive_calls, eraser.settled) == ([], [], [])

    assert cancel(store, eraser, now=200.0).erasure == 'complete'
    assert eraser.deleted_uris == ['gs://synthetic/a', 'gs://synthetic/b', 'gs://synthetic/c']


def test_under_a_legal_hold_an_upload_with_text_in_a_conversation_keeps_the_phone_asking():
    store = partly_published()
    eraser = FakeEraser(store)
    assert cancel(store, eraser, erase=False).outcome is Outcome.IN_PROGRESS
    assert store.rows['jobs', 'b']['state'] == 'privacy_blocked' and eraser.deleted_uris == []
    assert cancel(store, eraser, now=200.0).outcome is Outcome.ALREADY_PROCESSED
    assert eraser.deleted_uris == ['gs://synthetic/b']


def test_a_running_piece_records_the_request_and_never_answers_already_processed():
    store = partly_published(('a', 'b', 'c'))
    store.rows['jobs', 'c'].update(state='leased', token='worker', lease_until=220.0)
    eraser = FakeEraser(store)
    assert cancel(store, eraser).outcome is Outcome.IN_PROGRESS
    assert_request_recorded(store)
    assert eraser.deleted_uris == ['gs://synthetic/b'] and eraser.archive_calls == []
    assert eraser.settled == [(('b',), ())]  # the upload cannot close yet, so no published piece is asked to
    # Asked again while it still runs: the same answer, the first request time stays.
    assert cancel(store, eraser, now=150.0).outcome is Outcome.IN_PROGRESS
    assert_request_recorded(store)

    # It finishes. Assignment closed it without text, so the next request erases it.
    publish(store, 'c', None, disposition='superseded')
    result = cancel(store, eraser, now=200.0)
    assert result.outcome is Outcome.ALREADY_PROCESSED and result.conversation_ids == ('conv-1',)
    assert eraser.deleted_uris == ['gs://synthetic/b', 'gs://synthetic/c']
    assert eraser.archive_calls == []  # no recorded original paths: nothing says which ones are only theirs


def test_with_several_originals_nothing_is_sent_again_before_they_are_erased():
    """The same file gets the same original, so a later erasure would take the one of the new upload."""
    store = MemoryStore()
    admit(store, ['a', 'b'])
    store.rows['intakes', JOB].update(raw_capture_paths=[path_of(T), path_of(T + 60)], total_files=2)
    eraser = FakeEraser(store, fail_archives=1)
    assert cancel(store, eraser).outcome is Outcome.IN_PROGRESS
    assert owner_cancelled(ledger_of(store))
    assert (poll(store)['status'], poll(store)['reason_code']) == ('processing', 'batch_unit_held')
    assert eraser.archive_calls == []
    result = cancel(store, eraser, now=400.0)
    assert (result.outcome, result.erasure) == (Outcome.CANCELLED, 'complete')
    assert eraser.archive_calls == [(OWNER, JOB)]
    assert (poll(store)['status'], poll(store)['reason_code']) == ('failed', owner_cancel.REASON_CODE)


def left_alone(store, **kwargs):
    """The answer is 409, and nothing of the upload was stopped, erased or recorded."""
    before, eraser = deepcopy(store.rows), FakeEraser(store)
    assert cancel(store, eraser, **kwargs).outcome is Outcome.IN_PROGRESS
    assert (eraser.deleted_uris, eraser.archive_calls, eraser.settled) == ([], [], [])
    return store.rows == before


def of_files(names, *, reuse_key=None):
    """One upload with a file for each piece. The text of a is in a conversation."""
    store = partly_published(tuple(names))
    if reuse_key:
        recognise(store, 'a', reuse_key)
    starts = [T + 60 * index for index in range(len(names))]
    for segment, start in zip(names, starts):
        store.rows['jobs', segment].update(capture_at=float(start), duration_seconds=60.0)
    store.rows['intakes', JOB].update(raw_capture_paths=[path_of(start) for start in starts], total_files=len(names))
    return store


def of_three_files(*, reuse_key=None):
    """a has its text. b was deleted on the phone and c was not; the request does not say which one it was."""
    return of_files('abc', reuse_key=reuse_key)


@pytest.mark.parametrize('why', ['a would be added twice', 'c runs', 'legal hold', 'legal hold, no text yet'])
def test_a_recording_that_could_not_come_back_from_the_phone_is_left_to_finish(why):
    """The phone keeps c's file after such an answer, but it can neither send it again nor transcribe it."""
    store = of_three_files(reuse_key=None if why == 'a would be added twice' else 'file-a')
    if why == 'c runs':
        store.rows['jobs', 'c'].update(state='leased', token='worker', lease_until=220.0)
    if why == 'legal hold, no text yet':
        store = MemoryStore()
        admit(store, ['a', 'b', 'c'])
        store.rows['intakes', JOB]['total_files'] = 3
    for now in (100.0, 400.0):
        assert left_alone(store, now=now, erase='legal hold' not in why)
    # So the whole upload finishes, and the request ends with its conversations.
    for segment in 'abc':
        publish(store, segment, f'conv-{segment}')
    result = {'new_memories': ['conv-a', 'conv-b', 'conv-c'], 'updated_memories': [], 'errors': []}
    ledger_of(store).update(status='completed', result={**result, 'failed_segments': 0, 'total_segments': 3})
    last = cancel(store, now=900.0, erase='legal hold' not in why)
    assert (last.outcome, last.conversation_ids) == (Outcome.ALREADY_PROCESSED, ('conv-a', 'conv-b', 'conv-c'))


def test_a_recording_that_can_come_back_is_stopped_with_the_deleted_one():
    store = of_three_files(reuse_key='file-a')
    eraser = FakeEraser(store)
    assert cancel(store, eraser).outcome is Outcome.ALREADY_PROCESSED
    assert eraser.deleted_uris == ['gs://synthetic/b', 'gs://synthetic/c']
    assert (poll(store)['status'], poll(store)['reason_code']) == ('failed', owner_cancel.REASON_CODE)


def test_the_list_of_originals_alone_shows_that_an_upload_has_several_files():
    store = partly_published()
    store.rows['intakes', JOB].update(raw_capture_paths=[path_of(T), path_of(T + 60)], total_files=1)
    assert left_alone(store)


def test_a_repeated_request_leaves_the_same_content_of_a_later_upload_alone():
    """The first request found no receipt. Its erasure failed, and the same file came again under another upload."""
    store = MemoryStore()
    admit(store, ['a'])
    del store.rows['content', f'{OWNER}/{CONTENT}']
    eraser = FakeEraser(store, fail_units=1)
    assert accepted(cancel(store, eraser))
    later = {'status': 'processing', 'job_id': 'bp_later', 'dispatch_protocol': 'batch_v1', 'expires_at': 'some day'}
    store.rows['content', f'{OWNER}/{CONTENT}'] = dict(later)
    assert cancel(store, eraser, now=400.0).erasure == 'complete'
    assert ledger_of(store) == later


def test_a_recorded_request_goes_on_when_a_piece_waits_for_the_allowance_since():
    store = partly_published()
    eraser = FakeEraser(store, fail_units=1)
    assert cancel(store, eraser).outcome is Outcome.IN_PROGRESS
    store.rows['jobs', 'b']['allowance_held_at'] = 150.0
    assert cancel(store, eraser, now=400.0).outcome is Outcome.ALREADY_PROCESSED
    assert eraser.deleted_uris == ['gs://synthetic/b']


@pytest.mark.parametrize('with_text', [False, True])
def test_a_repeated_request_leaves_the_pieces_of_a_later_upload_alone(caplog, with_text):
    """A piece's id comes from its file, so the same file under a later upload has a piece of the same id."""
    store = MemoryStore()
    admit(store, ['a', 'b'])
    store.rows['intakes', JOB]['raw_capture_paths'] = [path_of(T)]
    del store.rows['content', f'{OWNER}/{CONTENT}']
    if with_text:
        publish(store, 'a', 'conv-1')
    eraser = FakeEraser(store, fail_archives=1)
    assert cancel(store, eraser).erasure != 'complete'
    assert ('jobs', 'b') not in store.rows
    store.rows.pop(('results', 'b'), None)
    admit(store, ['b'], job_id='bp_later')
    store.rows['jobs', 'b']['projection_binding'] = {'job_id': 'bp_later'}
    if with_text:  # Its piece with text came again as well.
        store.rows['jobs', 'a']['projection_binding'] = {'job_id': 'bp_later'}
    before, erased = deepcopy(store.rows), list(eraser.deleted_uris)
    with caplog.at_level('INFO'):
        result = cancel(store, eraser, now=400.0)
    assert ' erasure=pending ' in caplog.messages[-1]
    # Its originals are the later upload's too: they stay until its rows are gone, and the request stays open.
    assert result.outcome is (Outcome.IN_PROGRESS if with_text else Outcome.CANCELLED) and result.erasure != 'complete'
    assert (eraser.deleted_uris, eraser.archive_calls) == (erased, [])
    assert all(settled == ((), ()) for settled in eraser.settled[1:])
    later = {key: row for key, row in before.items() if key != ('intakes', JOB)}
    assert {key: store.rows[key] for key in later} == later
    for segment in 'ab':
        store.rows.pop(('jobs', segment), None), store.rows.pop(('results', segment), None)
    assert cancel(store, eraser, now=900.0).outcome is (Outcome.ALREADY_PROCESSED if with_text else Outcome.CANCELLED)
    assert eraser.archive_calls == [(OWNER, JOB)]


def test_a_first_request_never_takes_the_piece_of_a_later_upload():
    store = MemoryStore()
    admit(store, ['a'])
    del store.rows['content', f'{OWNER}/{CONTENT}']
    store.rows['jobs', 'a']['projection_binding'] = {'job_id': 'bp_later'}
    before, eraser = deepcopy(store.rows), FakeEraser(store)
    assert cancel(store, eraser).outcome is Outcome.NOT_CANCELLABLE
    assert store.rows == before and not eraser.archive_calls


@pytest.mark.parametrize('job_id', [None, '', JOB])
def test_a_receipt_without_another_upload_takes_the_request(job_id):
    store = partly_published(ledger={'status': 'processing', 'job_id': job_id})
    cancel(store)
    assert_request_recorded(store)


def test_an_older_upload_without_a_list_of_originals_may_have_several():
    store = MemoryStore()
    admit(store, ['a', 'b'])
    store.rows['intakes', JOB]['total_files'] = 2
    assert cancel(store, FakeEraser(store, fail_archives=1)).outcome is Outcome.IN_PROGRESS


def test_without_a_list_nothing_says_which_original_the_text_of_several_files_came_from():
    store = of_three_files(reuse_key='file-a')
    del store.rows['intakes', JOB]['raw_capture_paths']
    assert left_alone(store)


def test_a_running_piece_alone_ends_as_a_plain_cancellation():
    store = MemoryStore()
    admit(store, ['a'])
    store.rows['jobs', 'a'].update(state='leased', token='worker', lease_until=220.0)
    eraser = FakeEraser(store)
    assert accepted(cancel(store, eraser))
    assert (poll(store)['status'], poll(store)['reason_code']) == ('failed', owner_cancel.REASON_CODE)
    publish(store, 'a', None, disposition='superseded')
    ledger_of(store)['status'] = 'completed'
    result = cancel(store, eraser, now=200.0)
    assert (result.outcome, result.erasure) == (Outcome.CANCELLED, 'complete')
    assert ledger_of(store)['status'] == owner_cancel.LEDGER_STATUS
    assert ledger_of(store)['owner_cancel_requested_at'] == 100.0
    assert batch_intake.durable_status(store, OWNER, JOB)['status'] == 'failed'


def test_the_answer_follows_what_a_waiting_copy_turned_out_to_be():
    """An identical file may already have its text in a conversation. Here it had none."""
    store = MemoryStore()
    admit(store, ['a', 'b'])
    store.rows['jobs', 'a'].update(state='result_ready', source_alias={'segment_id': 'other'})
    store.rows['jobs', 'b'].update(state='leased', token='worker', lease_until=220.0)
    assert cancel(store).outcome is Outcome.IN_PROGRESS and poll(store)['status'] == 'processing'
    store.rows['jobs', 'a'].pop('source_alias')
    publish(store, 'a', None, disposition='superseded')
    assert accepted(cancel(store, now=150.0)) and poll(store)['status'] == 'failed'
    assert_request_recorded(store)  # with the time of the first request


def test_text_published_just_before_the_request_is_reported_not_erased():
    """The unit won the race: its receipt exists although its follow-ups still run."""
    store = MemoryStore()
    admit(store, ['a', 'b'])
    publish(store, 'a', 'conv-1', state='ready')
    result = cancel(store)
    assert result.outcome is Outcome.ALREADY_PROCESSED and result.conversation_ids == ('conv-1',)
    assert store.rows['results', 'a']['projection']['conversation_id'] == 'conv-1'


@pytest.mark.parametrize('failure', [{'fail_units': 1}, {'fail_archives': 1}])
def test_erasure_that_fails_half_way_keeps_the_phone_asking(failure):
    store = partly_published(('a', 'b', 'c'))
    store.rows['intakes', JOB]['raw_capture_paths'] = [f'raw-mobile-batch/{OWNER}/omi_opus_16000_1_10.bin/d.bin']
    eraser = FakeEraser(store, **failure)
    assert cancel(store, eraser).outcome is Outcome.IN_PROGRESS
    assert_request_recorded(store)
    assert Scheduler(store).pull(101, 5) == []  # Nothing transcribes meanwhile.

    result = cancel(store, eraser, now=400.0)
    assert result.outcome is Outcome.ALREADY_PROCESSED and result.conversation_ids == ('conv-1',)
    assert eraser.deleted_uris == ['gs://synthetic/b', 'gs://synthetic/c']
    assert_request_recorded(store)


def test_a_repeated_request_gives_the_same_answer_and_erases_nothing_more():
    store = partly_published()
    eraser = FakeEraser(store)
    first = cancel(store, eraser)
    rows, uris = deepcopy(store.rows), list(eraser.deleted_uris)
    assert uris == ['gs://synthetic/b']
    assert cancel(store, eraser, now=500.0) == first
    assert store.rows == rows and eraser.deleted_uris == uris


def test_the_answer_offers_every_conversation_a_long_piece_was_split_into():
    store = partly_published()
    parts = [{'conversation_id': 'conv-1'}, {'conversation_id': 'conv-2'}]
    store.rows['results', 'a']['projection']['size_rollover_outputs'] = parts
    store.rows['conversations', f'{OWNER}/conv-2'] = {'title': 'the rest'}
    assert cancel(store).conversation_ids == ('conv-1', 'conv-2')


def test_a_conversation_without_a_row_is_not_offered():
    store = partly_published()
    del store.rows['conversations', f'{OWNER}/conv-1']
    assert cancel(store).conversation_ids == ()


def test_a_piece_whose_rows_are_half_gone_is_not_waited_for():
    store = partly_published(('a', 'b', 'c'))
    publish(store, 'c', None, state='erased')
    assert cancel(store).outcome is Outcome.ALREADY_PROCESSED


def test_nothing_is_erased_while_a_later_piece_of_a_native_recording_still_runs():
    """It is committed only past an earlier piece whose row still says that it stopped."""
    store = partly_published(('a', 'b', 'c'))
    running = {'state': 'leased', 'token': 'worker', 'projection_binding': {'native_record': True}}
    store.rows['jobs', 'c'].update(running, lease_until=220.0)
    eraser = FakeEraser(store)
    assert cancel(store, eraser).outcome is Outcome.IN_PROGRESS
    assert store.rows['jobs', 'b']['state'] == 'privacy_blocked'
    assert (eraser.deleted_uris, eraser.settled) == ([], [((), ())])
    publish(store, 'c', None, disposition='superseded')
    assert cancel(store, eraser, now=200.0).outcome is Outcome.ALREADY_PROCESSED
    assert eraser.deleted_uris == ['gs://synthetic/b', 'gs://synthetic/c']


def test_the_answer_offers_the_conversation_the_text_was_merged_into():
    store = partly_published()
    store.rows['conversations', f'{OWNER}/conv-1'] = {'sync_merged_into': 'conv-2', 'deleted': True}
    store.rows['conversations', f'{OWNER}/conv-2'] = {'title': 'both'}
    assert cancel(store).conversation_ids == ('conv-2',)
    store.rows['conversations', f'{OWNER}/conv-2'] = {'deleted': True}
    assert cancel(store, now=500.0).conversation_ids == ()


T = 1_700_000_000


def path_of(start):
    return f'raw-mobile-batch/{OWNER}/omi_opus_16000_1_{start}.bin/digest.bin'


def with_originals(files, *spans, **clock):
    """An upload whose first piece is in a conversation. ``spans`` are its pieces: seconds after T, and length."""
    store = partly_published(tuple('abcdef'[: len(spans)]))
    store.rows['intakes', JOB].update(raw_capture_paths=[path_of(T + at) for at in files], total_files=len(files))
    for segment, (at, seconds) in zip('abcdef', spans):
        store.rows['jobs', segment].update(capture_at=float(T + at), duration_seconds=seconds)
    store.rows['jobs', 'a'].update(clock)
    recognise(store, 'a', 'file-a')
    return store


def test_the_decoder_joins_neighbouring_files_into_one_piece(tmp_path):
    """Why one published piece can stand for several originals."""
    paths = []
    for start in (T, T + 60, T + 120):
        file = tmp_path / f'audio_phone_pcm16_16000_1_fs160_{start}.bin'
        frame = b'\1\0' * 160
        file.write_bytes(b''.join(struct.pack('<I', len(frame)) + frame for _ in range(6000)))
        paths.append(str(file))
    assert [(unit.capture_at, unit.duration_seconds) for unit in decode_units(paths)] == [(float(T), 180.0)]


@pytest.mark.parametrize(
    'files, spans, kept',
    [
        pytest.param((0, 60, 120, 9000), [(0, 180.0), (9000, 60.0)], (0, 60, 120), id='joined files'),
        pytest.param((0, 1), [(0, 0.9), (1, 0.9)], (0,), id='files one second apart'),
        # A file name has whole seconds, so the first piece seems to end after the second file starts.
        pytest.param((0, 60), [(0, 60.4), (60, 60.0)], (0,), id='neighbours in pieces of their own'),
        pytest.param((0, 60, 60), [(0, 120.0), (60, 60.0)], (0, 60, 60), id='two files of one second'),
        pytest.param((0, 7200), [(3600, 900.0), (0, 3600.0), (7200, 60.0)], (0,), id='second half of a long file'),
        pytest.param((0, 60, 9000), [(90, 30.0), (0, 30.0), (9000, 60.0)], (0, 60), id='starts inside a file'),
        pytest.param((0, 3600), [(3600, 0.7), (0, 3600.0), (3600, 60.0)], (0, 3600), id='tail where a file starts'),
        pytest.param((0, 3000, 3600), [(3000, 1200.0), (0, 3600.0), (3600, 1400.0)], (0, 3000, 3600), id='overlap'),
    ],
)
def test_every_original_a_published_piece_may_have_come_from_is_kept(files, spans, kept):
    store = with_originals(files, *spans)
    eraser = FakeEraser(store)
    assert cancel(store, eraser).outcome is Outcome.ALREADY_PROCESSED
    assert eraser.kept_archives == [tuple(path_of(T + at) for at in kept)]
    # The intake is the link from an original without a label to its conversation.
    assert store.rows['intakes', JOB]['raw_capture_paths'] == [path_of(T + at) for at in kept]
    assert 'owner_cancel_spans' not in store.rows['intakes', JOB]


def test_a_whole_cancel_leaves_no_paths_of_erased_originals():
    store = MemoryStore()
    admit(store, ['a'])
    store.rows['intakes', JOB]['raw_capture_paths'] = [path_of(T)]
    assert cancel(store).outcome is Outcome.CANCELLED
    assert 'raw_capture_paths' not in store.rows['intakes', JOB]


@pytest.mark.parametrize(
    'clock',
    [{'capture_time_trust': 'untrusted'}, {'capture_clock_reset': True}, {'duration_seconds': None}, {'capture_at': 5}],
)
def test_nothing_is_called_finished_when_a_published_piece_does_not_say_where_it_was(clock):
    """The original of the deleted recording would stay, and nobody would ask for it again."""
    assert left_alone(with_originals((0, 60, 9000), (0, 120.0), (9000, 60.0), **clock))


def test_the_one_original_of_a_piece_without_a_clock_stays_with_its_text():
    store = with_originals((0,), (0, 60.0), (60, 60.0), capture_time_trust='untrusted')
    eraser = FakeEraser(store)
    assert cancel(store, eraser).outcome is Outcome.ALREADY_PROCESSED
    assert eraser.kept_archives == [(path_of(T),)] and eraser.deleted_uris == ['gs://synthetic/b']
    assert store.rows['intakes', JOB]['raw_capture_paths'] == [path_of(T)]


def test_originals_are_still_told_apart_when_erasure_finishes_on_a_later_request():
    """The first request erases the rows of the waiting piece before storage fails."""
    store = with_originals((0, 60), (0, 60.4), (60, 60.0))
    eraser = FakeEraser(store, fail_archives=1)
    assert cancel(store, eraser).outcome is Outcome.IN_PROGRESS
    assert ('jobs', 'b') not in store.rows
    assert cancel(store, eraser, now=400.0).outcome is Outcome.ALREADY_PROCESSED
    assert eraser.kept_archives == [(path_of(T),)]


def test_no_original_goes_once_nothing_says_where_the_published_piece_was():
    store = with_originals((0, 60), (0, 60.4), (60, 60.0))
    assert cancel(store, FakeEraser(store, fail_archives=1)).outcome is Outcome.IN_PROGRESS
    del store.rows['jobs', 'a']['capture_at'], store.rows['intakes', JOB]['owner_cancel_spans']
    eraser = FakeEraser(store)
    assert cancel(store, eraser, now=400.0).outcome is Outcome.IN_PROGRESS and eraser.archive_calls == []


@pytest.mark.parametrize('keep', [(), ('raw/kept',)])
def test_the_production_eraser_hands_the_kept_originals_to_storage(keep):
    calls = []
    eraser = owner_cancel_erase.FirestoreEraser(
        'batch_pipeline_prod',
        client=object(),
        delete_archives=lambda *args, keep, skip: calls.append((*args, keep)),
    )
    eraser.erase_archives(OWNER, 'bp_upload-1', ('raw/kept', 'raw/gone'), keep)
    assert calls == [(OWNER, 'upload-1', ('raw/kept', 'raw/gone'), keep)]


def foreign_piece(store):
    store.rows['jobs', 'b']['owner_id'] = OTHER


def foreign_content(store):
    ledger_of(store)['job_id'] = 'bp_another-upload'


@pytest.mark.parametrize('foreign', [foreign_piece, foreign_content])
def test_an_upload_that_is_not_wholly_its_own_is_left_alone(foreign):
    store = partly_published()
    foreign(store)
    before = deepcopy(store.rows)
    assert cancel(store).outcome is Outcome.NOT_CANCELLABLE
    assert store.rows == before


def test_archive_erasure_leaves_the_original_of_a_published_piece(monkeypatch):
    kept, erased = (_Blob(path_of(start), {'sync_job_id': 'upload-1'}) for start in (1, 2))
    listing = lambda *, prefix, versions: [b for b in (kept, erased) if b.name.startswith(prefix) and not b.deleted]
    bucket = SimpleNamespace(list_blobs=listing)
    monkeypatch.setattr(storage, '_get_storage_client', lambda: SimpleNamespace(bucket=lambda name: bucket))
    paths = (kept.name, erased.name)
    assert storage.delete_unlinked_upload_archives(OWNER, 'upload-1', paths, (kept.name,)) == 1
    assert kept.deleted is None and erased.deleted == erased.generation


def poll(store):
    return batch_intake.durable_status(store, OWNER, JOB)


def test_a_sibling_recording_keeps_its_file_until_everything_is_settled_then_uploads_again():
    """The route names only the upload; another recording in it was not deleted."""
    store = of_files('ab', reuse_key='file-a')
    eraser = FakeEraser(store, fail_units=1)
    assert cancel(store, eraser).outcome is Outcome.IN_PROGRESS
    held = poll(store)
    # ``completed`` would mark the sibling synced, ``failed`` would send it again too early.
    assert (held['status'], held['reason_code'], held['result']) == ('processing', 'batch_unit_held', None)

    assert cancel(store, eraser, now=400.0).outcome is Outcome.ALREADY_PROCESSED
    returned = poll(store)
    assert (returned['status'], returned['reason_code']) == ('failed', owner_cancel.REASON_CODE)


def in_days(days):
    return {'expires_at': datetime.now(timezone.utc) + timedelta(days=days)}


CHANGES = [
    ({}, 'both'),
    ({'segment_id': 'the-same-file-earlier'}, 'both'),  # a's text joined that piece
    (in_days(15), 'both'),
    (in_days(13), 'answer'),  # too late to stop b, whose phone may be offline; early enough to send it back
    (in_days(20 / 24), ''),
    ({'segment_id': 'somebody-else'}, ''),
    ({'expires_at': None}, ''),
    (None, ''),
]


def of_two_with_the_row_of_its_text(change):
    store = of_files('ab', reuse_key='file-a')
    store.rows['jobs', 'a']['source_alias'] = {'segment_id': 'the-same-file-earlier'}
    return store, lambda: (
        store.rows.pop(('projections', 'source-file-a'))
        if change is None
        else store.rows['projections', 'source-file-a'].update(change)
    )


@pytest.mark.parametrize('change, good_for', CHANGES)
def test_a_sibling_is_stopped_only_while_the_row_that_recognises_the_published_file_stands(change, good_for):
    """That row ends 45 days after the text was written, which a piece that waits longer outlives."""
    store, apply = of_two_with_the_row_of_its_text(change)
    apply()
    if good_for == 'both':
        assert cancel(store).outcome is Outcome.ALREADY_PROCESSED and poll(store)['status'] == 'failed'
    else:
        assert left_alone(store)


@pytest.mark.parametrize('change, good_for', CHANGES)
def test_a_stopped_sibling_goes_back_only_while_that_row_stands(change, good_for):
    store, apply = of_two_with_the_row_of_its_text(change)
    assert cancel(store).outcome is Outcome.ALREADY_PROCESSED
    apply()
    assert poll(store)['status'] == ('failed' if good_for else 'processing')


@pytest.mark.parametrize('reuse_key,disposition', [(None, None), ('file-a', 'superseded')])
def test_a_sibling_is_never_asked_to_send_text_the_server_would_add_twice(reuse_key, disposition):
    store = of_files('ab')
    publish(store, 'a', 'conv-1', reuse_key=reuse_key, disposition=disposition)
    assert left_alone(store)


def test_the_deleted_recording_itself_is_never_asked_for_again():
    store = partly_published()
    recognise(store, 'a', 'file-a')  # the upload had one file, and that one was deleted
    assert cancel(store).outcome is Outcome.ALREADY_PROCESSED
    assert (poll(store)['status'], poll(store)['reason_code']) == ('processing', 'batch_unit_held')


@pytest.mark.parametrize('switch, keys', [('true', ('file-a', None)), ('false', ('file-a', 'file-b'))])
def test_a_sibling_is_left_alone_unless_every_published_piece_would_be_recognised(monkeypatch, switch, keys):
    monkeypatch.setenv('BATCH_SOURCE_REUSE_ENABLED', switch)
    store = MemoryStore()
    admit(store, ['a', 'b', 'c'])
    for segment, key in zip('ab', keys):
        publish(store, segment, f'conv-{segment}', reuse_key=key)
    store.rows['intakes', JOB]['total_files'] = 3
    assert left_alone(store)


def test_later_recordings_of_the_owner_keep_moving():
    store = partly_published()
    assert Scheduler(store).enqueue(item('later', owner=OWNER, capture=50), 0)
    assert cancel(store).outcome is Outcome.ALREADY_PROCESSED
    assert chain(store) == ['later']
    assert [lease.item.segment_id for lease in Scheduler(store).pull(201, 5)] == ['later']


def test_an_operator_redrive_no_longer_finds_audio_owed_by_the_upload():
    store = partly_published(ledger=deepcopy(PARTIAL))
    assert batch_ledger_owes_held_units(ledger_of(store))
    cancel(store)
    assert not batch_ledger_owes_held_units(ledger_of(store))


# The receipt of an upload that was deleted while part of it was in a conversation: only the mark says so.
MARKED = {'status': 'processing', 'job_id': JOB, 'dispatch_protocol': 'batch_v1', 'owner_cancel_requested_at': 1.0}


@pytest.mark.asyncio
async def test_batch_admission_answers_marked_content_as_cancelled(monkeypatch):
    monkeypatch.setattr(batch_intake, 'durable_status', lambda *a: pytest.fail('not a live upload'))
    binding = {'conversation_id': None}
    response = await batch_intake._existing_upload_response(
        None, MARKED, OWNER, CONTENT, 'bp_new', ['one'], 'fresh', None, None, binding, None, False
    )
    assert response.status_code == 202
    assert json.loads(response.body)['reason_code'] == 'owner_cancelled'


@pytest.mark.asyncio
@pytest.mark.parametrize('mark, replays', [({}, 1), ({'owner_cancel_requested_at': 1.0}, 0)])
async def test_marked_content_is_not_replayed_as_a_record(monkeypatch, mark, replays):
    monkeypatch.setattr(batch_intake.go_session_intake, 'external_record_enabled', lambda *a, **k: True)
    previous = {'status': 'go_session_receipt', 'record_content_id': 'record', **mark}
    replay = AsyncMock(return_value='replayed')
    pin = SimpleNamespace(admits_go=True)
    await batch_intake._prior_record_replay(None, OWNER, None, previous, pin, True, replay, None)
    assert replay.await_count == replays


@pytest.mark.asyncio
async def test_a_late_live_upload_does_not_read_marked_content_as_custody(monkeypatch):
    monkeypatch.setattr(go_session, 'status', lambda *a: pytest.fail('marked content is not custody'))
    prior = {
        'engine': 'go',
        'status': 'go_session_receipt',
        'job_id': 'bp_go_' + 'a' * 64,
        'record_content_id': record_identity(OWNER, 'conv-1')[0],
        'privacy_generation': 0,
        'owner_cancel_requested_at': 1.0,
    }
    store = SimpleNamespace(run_read_only=lambda read: (prior, 0, None, False, None, None, False))
    response = await live_upload._external_replay(
        store, None, OWNER, 'conv-1', CONTENT, ['one'], 'omi', 'device', None, None, False
    )
    assert response.status_code == 503


def test_the_legacy_lane_classifies_marked_content_as_cancelled():
    assert legacy_dark.classify_ledger_row(MARKED) is legacy_dark.LegacyOwnership.OWNER_CANCELLED


def test_receipt_lookup_does_not_offer_a_marked_upload(monkeypatch):
    status = {'job_id': JOB, 'status': 'processing', 'total_files': 1, 'total_segments': 1, 'poll_after_ms': 0}
    monkeypatch.setattr(wal_receipt_lookup, 'admit_sync_job_poll', lambda uid: True)
    monkeypatch.setattr(wal_receipt_lookup, 'get_durable_job_status', lambda *a, **k: status)
    claims = [{'name': 'audio_omi_opus_16000_1_fs320_1700000000.bin', 'sha256': 'a' * 64, 'size': 1}]
    answers = []
    for row in ({**MARKED, 'owner_cancel_requested_at': None}, MARKED):
        monkeypatch.setattr(legacy_dark, 'read_ledger_row', lambda uid, content_id, row=row: row)
        answers.append(wal_receipt_lookup.accepted_wal_receipt(OWNER, claims).status_code)
    assert answers == [202, 204]
