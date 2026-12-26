"""The owner deletes a recording whose upload is only partly in a conversation.

The phone forgets the request for good once it hears ``already_processed``, so the server must
have recorded it, stopped every waiting piece and erased them before it gives that answer.
"""

from copy import deepcopy
from types import SimpleNamespace

import pytest

from database.sync_ledger import batch_ledger_owes_held_units
from tests.unit.test_batch_pipeline_scheduler import MemoryStore, item
from tests.unit.test_sync_owner_cancel import (
    CONTENT,
    JOB,
    OWNER,
    FakeEraser,
    _Blob,
    admit,
    assert_request_recorded,
    cancel,
    chain,
    park,
    publish,
    queue_of,
)
from utils.batch_pipeline import intake as batch_intake
from utils.batch_pipeline import owner_cancel
from utils.batch_pipeline.owner_cancel import Outcome
from utils.batch_pipeline.scheduler import Scheduler, owner_key
from utils.other import storage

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


def allowance_held(store):
    store.rows['jobs', 'b'].update(state='allowance_held', merge_pending=False, token='', lease_until=0.0)
    queue_of(store).update(head='', tail='')
    key = owner_key(OWNER)
    store.rows['allowance_holds', key] = {'owner_key': key, 'owner_id': OWNER, 'held_count': 1, 'active': True}


def parked(store):
    park(store, 'b')
    queue_of(store).update(head='', tail='')


@pytest.mark.parametrize('ledger', [None, PARTIAL], ids=['processing', 'partial'])
@pytest.mark.parametrize('leave', [waiting, allowance_held, parked])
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
    if leave is allowance_held:
        hold = store.rows['allowance_holds', owner_key(OWNER)]
        assert (hold['held_count'], hold['active']) == (0, False)


def test_a_running_piece_records_the_request_and_never_answers_already_processed():
    store = partly_published(('a', 'b', 'c'))
    store.rows['jobs', 'c'].update(state='leased', token='worker', lease_until=220.0)
    eraser = FakeEraser(store)
    assert cancel(store, eraser).outcome is Outcome.IN_PROGRESS
    assert_request_recorded(store)
    assert eraser.deleted_uris == ['gs://synthetic/b'] and eraser.archive_calls == []
    # Asked again while it still runs: the same answer, the first request time stays.
    assert cancel(store, eraser, now=150.0).outcome is Outcome.IN_PROGRESS
    assert_request_recorded(store)

    # It finishes. Assignment closed it without text, so the next request erases it.
    publish(store, 'c', None, disposition='superseded')
    result = cancel(store, eraser, now=200.0)
    assert result.outcome is Outcome.ALREADY_PROCESSED and result.conversation_ids == ('conv-1',)
    assert eraser.deleted_uris == ['gs://synthetic/b', 'gs://synthetic/c']
    assert eraser.archive_calls == []  # no recorded original paths: nothing says which ones are only theirs


def test_a_running_piece_alone_ends_as_a_plain_cancellation():
    store = MemoryStore()
    admit(store, ['a'])
    store.rows['jobs', 'a'].update(state='result_ready')
    eraser = FakeEraser(store)
    assert cancel(store, eraser).outcome is Outcome.IN_PROGRESS
    publish(store, 'a', None, disposition='superseded')
    ledger_of(store)['status'] = 'completed'
    result = cancel(store, eraser, now=200.0)
    assert (result.outcome, result.erasure) == (Outcome.CANCELLED, 'complete')
    assert ledger_of(store)['status'] == owner_cancel.LEDGER_STATUS
    assert batch_intake.durable_status(store, OWNER, JOB)['status'] == 'failed'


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


def test_the_answer_offers_the_conversation_the_text_was_merged_into():
    store = partly_published()
    store.rows['conversations', f'{OWNER}/conv-1'] = {'sync_merged_into': 'conv-2', 'deleted': True}
    assert cancel(store).conversation_ids == ('conv-2',)
    store.rows['conversations', f'{OWNER}/conv-2'] = {'deleted': True}
    assert cancel(store, now=500.0).conversation_ids == ()


def path_of(start):
    return f'raw-mobile-batch/{OWNER}/omi_opus_16000_1_{start}.bin/digest.bin'


def test_only_originals_no_published_piece_came_from_are_erased():
    store = partly_published()
    paths = [path_of(1_700_000_000), path_of(1_700_009_000)]
    store.rows['intakes', JOB].update(raw_capture_paths=paths, total_files=2)
    store.rows['jobs', 'a']['capture_at'] = 1_700_000_030.0
    eraser = FakeEraser(store)
    assert cancel(store, eraser).outcome is Outcome.ALREADY_PROCESSED
    assert eraser.kept_archives == [(paths[0],)]


@pytest.mark.parametrize('extra', [{'capture_at': 5.0}, {'capture_time_trust': 'untrusted'}])
def test_no_original_is_erased_when_its_owner_cannot_be_told(extra):
    store = partly_published()
    store.rows['intakes', JOB]['raw_capture_paths'] = [path_of(1_700_000_000)]
    store.rows['jobs', 'a'].update({'capture_at': 1_700_000_030.0, **extra})
    eraser = FakeEraser(store)
    assert cancel(store, eraser).outcome is Outcome.ALREADY_PROCESSED
    assert eraser.archive_calls == []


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
    store = partly_published()
    store.rows['jobs', 'a']['source_reuse_key'] = 'file-a'
    store.rows['intakes', JOB]['total_files'] = 2
    eraser = FakeEraser(store, fail_units=1)
    assert cancel(store, eraser).outcome is Outcome.IN_PROGRESS
    held = poll(store)
    # ``completed`` would mark the sibling synced, ``failed`` would send it again too early.
    assert (held['status'], held['reason_code'], held['result']) == ('processing', 'batch_unit_held', None)

    assert cancel(store, eraser, now=400.0).outcome is Outcome.ALREADY_PROCESSED
    returned = poll(store)
    assert (returned['status'], returned['reason_code']) == ('failed', owner_cancel.REASON_CODE)


@pytest.mark.parametrize('reuse_key,disposition', [(None, None), ('file-a', 'superseded')])
def test_a_sibling_is_never_asked_to_send_text_the_server_would_add_twice(reuse_key, disposition):
    store = partly_published()
    publish(store, 'a', 'conv-1', reuse_key=reuse_key, disposition=disposition)
    store.rows['intakes', JOB].update(total_files=2, expires_at='soon')
    assert cancel(store).outcome is Outcome.ALREADY_PROCESSED
    held = poll(store)
    assert (held['status'], held['reason_code']) == ('processing', 'batch_unit_held')
    assert 'expires_at' not in store.rows['intakes', JOB]  # the poll never turns into a 404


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
