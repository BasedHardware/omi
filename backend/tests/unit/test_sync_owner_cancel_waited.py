"""A request for an upload of which a part has ever waited for the monthly allowance.

The app sends it by itself once the phone has its own text of the recording, and nothing in it says who asked. So it
erases exactly what such a request erased before part of an upload could be erased: the whole upload, or nothing.
"""

from copy import deepcopy

import pytest

from tests.unit.test_batch_pipeline_scheduler import MemoryStore
from tests.unit.test_sync_owner_cancel import CONTENT, JOB, OWNER, FakeEraser, admit, publish, queue_of
from tests.unit.test_sync_owner_cancel_partial import PARTIAL, T, allowance_held, path_of
from utils.batch_pipeline import owner_cancel

DEAD = {'state': 'dead', 'dead_letter_reason': 'input_expiring', 'input_expiring_leg': 'allowance'}
PARKED = {'state': 'quarantine_parked', 'recovery_state': 'parked'}


def change(store, segment, **row):
    """The piece leaves the owner's order."""
    store.rows['jobs', segment].update(merge_pending=False, token='', next='', **row)
    queue_of(store).update(head='', tail='')


def receipt(store, **row):
    store.rows['content', f'{OWNER}/{CONTENT}'].update(deepcopy(row))


def nothing(store):
    pass


def let_through_again(store):
    allowance_held(store, 'a', 'b')
    store.rows['jobs', 'a'].update(state='ready')


def runs(store):
    store.rows['jobs', 'a'].update(state='leased', token='worker', lease_until=220.0)


def runs_and_the_other_was_let_through(store):
    runs(store)
    store.rows['jobs', 'b'].update(state='ready')


def text_is_stored(store):
    store.rows['jobs', 'a'].update(state='result_ready', token='worker', result={'result_uri': 'gs://synthetic/r'})
    queue_of(store).update(head='', tail='')


def waits_for_a_provider(store):
    store.rows['jobs', 'a'].update(state='provider_pending', token='')
    queue_of(store).update(head='', tail='')


def was_silent(store):
    publish(store, 'a', None)


def lost_to_another_recording(store):
    publish(store, 'a', None, disposition='superseded')


def assignment_held_its_text(store):
    publish(store, 'a', None, disposition='ambiguous_generation', state='quarantine_held')
    store.rows['jobs', 'a'].update(recovery_state='held', result={'result_uri': 'gs://synthetic/r'})
    store.rows['results', 'a']['projection']['state'] = 'quarantined'


def parked(store):
    change(store, 'a', **PARKED)


def parked_with_a_row(store):
    parked(store)
    store.rows['results', 'a'] = {'segment_id': 'a', 'projection_state': None}


def copy_of_an_identical_file(store):
    store.rows['jobs', 'a']['source_alias'] = {'segment_id': 'x'}


def a_copy_follows_a_running_piece(store):
    runs(store)
    store.rows['jobs', 'b']['source_alias'] = {'segment_id': 'x'}


def a_copy_stands_before_a_running_piece(store):
    copy_of_an_identical_file(store)
    store.rows['jobs', 'b'].update(state='leased', token='worker', lease_until=220.0)


def left_an_identical_file(store):
    store.rows['jobs', 'a']['source_alias_fallback'] = {'source_segment_id': 'x'}


def assignment_held_its_text_and_the_receipt_is_partial(store):
    assignment_held_its_text(store)
    receipt(store, **PARTIAL)


def has_text(store):
    publish(store, 'a', 'conv-1', reuse_key='file-a')


def has_text_and_the_receipt_is_partial(store):
    has_text(store)
    receipt(store, **PARTIAL)


def has_text_and_the_receipt_is_open_again(store):
    has_text(store)
    receipt(store, result=PARTIAL['result'])


def has_text_and_a_broken_receipt(store):
    has_text(store)
    receipt(store, status='partial', result={})


def has_text_and_the_rest_ran_out_of_time(store):
    has_text_and_the_receipt_is_partial(store)
    change(store, 'b', **DEAD)


def was_silent_and_the_rest_ran_out_of_time(store):
    was_silent(store)
    change(store, 'b', **DEAD)
    receipt(store, **{**PARTIAL, 'result': {**PARTIAL['result'], 'new_memories': []}})


def an_operator_stopped_the_rest(store):
    change(store, 'b', state='privacy_blocked')
    store.rows['jobs', 'b']['token'] = 'stopped-dec26'


def has_text_and_an_operator_stopped_the_rest(store):
    has_text(store)
    an_operator_stopped_the_rest(store)


GOES, WAITS = ('cancelled', 'complete', 'ab'), ('in_progress', None, '')
DONE, REFUSED = ('already_processed', None, ''), ('not_cancellable', None, '')
# What the piece beside the waiting one does; the answer, and the pieces that are erased.
BEFORE = [
    (nothing, GOES),
    (let_through_again, GOES),
    (parked, GOES),
    (runs, WAITS),
    (runs_and_the_other_was_let_through, WAITS),
    (text_is_stored, WAITS),
    (waits_for_a_provider, WAITS),
    (was_silent, WAITS),
    (lost_to_another_recording, WAITS),
    (assignment_held_its_text, WAITS),
    (parked_with_a_row, WAITS),
    (has_text, WAITS),
    (has_text_and_the_receipt_is_open_again, WAITS),
    (has_text_and_a_broken_receipt, WAITS),
    (an_operator_stopped_the_rest, WAITS),
    (has_text_and_an_operator_stopped_the_rest, WAITS),
    (a_copy_follows_a_running_piece, WAITS),
    (copy_of_an_identical_file, REFUSED),
    (a_copy_stands_before_a_running_piece, REFUSED),
    (left_an_identical_file, REFUSED),
    (has_text_and_the_receipt_is_partial, DONE),
    (has_text_and_the_rest_ran_out_of_time, DONE),
    (was_silent_and_the_rest_ran_out_of_time, DONE),
]


def upload(files):
    store = MemoryStore()
    admit(store, ['a', 'b'])
    starts = [T + 60 * index for index in range(2)]
    store.rows['intakes', JOB].update(raw_capture_paths=[path_of(at) for at in starts[:files]], total_files=files)
    for segment, start in zip('ab', starts):
        store.rows['jobs', segment].update(capture_at=float(start), duration_seconds=60.0)
    receipt(store, batch_pipeline={'segment_ids': ['a', 'b']})
    allowance_held(store, 'b')
    return store


def ask(store, eraser, now=100.0, **kwargs):
    return owner_cancel.cancel_owner_upload(OWNER, JOB, store=store, eraser=eraser, now=now, **kwargs)


@pytest.mark.parametrize('files', [1, 2])
@pytest.mark.parametrize('beside, before', BEFORE, ids=lambda value: getattr(value, '__name__', ''))
def test_the_app_erases_what_it_erased_before_and_nothing_else(files, beside, before):
    outcome, erasure, erased = before
    store = upload(files)
    beside(store)
    rows, eraser = deepcopy(store.rows), FakeEraser(store)
    for now in (100.0, 9e4, 9e6):  # the phone asks again
        result = ask(store, eraser, now)
        assert (result.outcome.value, result.erasure) == (outcome, erasure)
    assert sorted(uri[-1] for uri in eraser.deleted_uris) == list(erased)
    assert eraser.archive_calls == ([(OWNER, JOB)] if erased else [])
    assert not any(eraser.kept_archives) and (erased or store.rows == rows)


@pytest.mark.parametrize('files', [1, 2])
def test_an_upload_whose_deleted_conversation_took_a_piece_with_it_is_left_alone(files):
    """Before, the rest of it went."""
    store = upload(files)
    has_text(store)
    del store.rows['jobs', 'a'], store.rows['results', 'a']
    store.rows['intakes', JOB]['segment_ids'] = ['b']
    store.rows['conversations', f'{OWNER}/conv-1'] = {'deleted': True}
    rows, eraser = deepcopy(store.rows), FakeEraser(store)
    assert ask(store, eraser).outcome is owner_cancel.Outcome.IN_PROGRESS
    assert store.rows == rows and not eraser.archive_calls


@pytest.mark.parametrize('files', [1, 2])
@pytest.mark.parametrize('beside', [nothing, runs])
def test_a_piece_that_is_not_on_the_upload_any_more_is_never_taken_with_it(files, beside):
    store = upload(files)
    beside(store)
    store.rows['intakes', JOB]['segment_ids'] = ['b']
    rows, eraser = deepcopy(store.rows), FakeEraser(store)
    assert ask(store, eraser).outcome is owner_cancel.Outcome.IN_PROGRESS
    assert store.rows == rows and not eraser.archive_calls


@pytest.mark.parametrize('files', [1, 2])
def test_a_legal_hold_leaves_the_upload_as_it_is(files):
    store = upload(files)
    rows, eraser = deepcopy(store.rows), FakeEraser(store)
    assert ask(store, eraser, erase=False).outcome is owner_cancel.Outcome.IN_PROGRESS
    assert store.rows == rows
    assert ask(store, eraser, 200.0).erasure == 'complete'


def without_the_piece_that_waited(text_row=None):
    """One file in two pieces: ``b`` was let through and got its text, and its deleted conversation took its row."""
    store = upload(1)
    del store.rows['jobs', 'b']
    if text_row:
        store.rows['results', 'b'] = text_row
    store.rows['intakes', JOB]['segment_ids'] = ['a']
    store.rows['conversations', f'{OWNER}/conv-1'] = {'deleted': True}
    return store


@pytest.mark.parametrize(
    'left, before',
    [
        (runs, WAITS),
        (text_is_stored, WAITS),
        (waits_for_a_provider, WAITS),
        (was_silent, WAITS),
        (assignment_held_its_text, WAITS),
        (assignment_held_its_text_and_the_receipt_is_partial, DONE),
        (copy_of_an_identical_file, REFUSED),
    ],
    ids=lambda value: getattr(value, '__name__', ''),
)
def test_what_would_have_stayed_stays_when_nothing_says_whether_a_piece_waited(left, before):
    store = without_the_piece_that_waited()
    left(store)
    rows, eraser = deepcopy(store.rows), FakeEraser(store)
    assert ask(store, eraser).outcome.value == before[0]
    assert (store.rows, eraser.deleted_uris, eraser.archive_calls) == (rows, [], [])


def test_the_row_of_an_erased_text_does_not_say_whether_its_piece_waited():
    store = without_the_piece_that_waited({'segment_id': 'b', 'projection_state': 'erased'})
    runs(store)
    rows = deepcopy(store.rows)
    assert ask(store, FakeEraser(store)).outcome is owner_cancel.Outcome.IN_PROGRESS and store.rows == rows


def test_the_rest_goes_when_all_of_it_would_have_gone(caplog):
    store = without_the_piece_that_waited()
    eraser = FakeEraser(store)
    with caplog.at_level('INFO'):
        assert ask(store, eraser).outcome is owner_cancel.Outcome.ALREADY_PROCESSED
    assert [uri[-1] for uri in eraser.deleted_uris] == ['a'] and ' asked_by=unknown ' in caplog.messages[-1]
