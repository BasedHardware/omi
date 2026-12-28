"""What the step beside a deletion may take: threads of its own, an off switch, and so much room on one document."""

from concurrent import futures
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from datetime import datetime, timezone
from functools import partial
import threading
import time
from types import SimpleNamespace

from google.cloud import firestore
import pytest

from config.conversations_v3 import beside_deletion_enabled
from database import conversation_batch_purge_jobs as jobs
from database import conversations_v3 as store, conversations_v3_beside_deletion as beside
from database import conversations_v3_unread_lines as unread_lines, rpc_deadline
from database.conversation_disclosure import CLEAN_OF, UNCHECKED, UNMARKED, UNREAD_LINES, WAITING_NOTES
from tests.unit.test_conversation_batch_purge_resumable import _run, owner  # noqa: F401
from tests.unit.test_conversation_delete_gate_wait import UID, armed, gate_client, tombstone_db  # noqa: F401
from tests.unit.test_conversations_v3_beside_deletion import (  # noqa: F401
    OWN,
    SECRET,
    apart,
    apply_field_deletes,
    at,
    beside_each_other,
    builder,
    later,
    marker,
    path,
    two_devices,
    world,
)
from utils import executors

pytestmark = pytest.mark.asyncio

ECHO = (45, 50, f'and the {SECRET} too'), (51, 95, OWN)
SWITCH = 'CONVERSATIONS_V3_BESIDE_DELETION'


def kept(client, cid='kept'):
    return client.rows[path('conversations', cid)]


# ---- its own threads ----------------------------------------------------------------------------------------


@pytest.fixture
def pools(world):  # noqa: F811
    """The real ones, as the server has them."""
    for name in ('beside_deletion_executor', 'postprocess_executor'):
        world.monkeypatch.setattr(beside, name, getattr(executors, name))


@contextmanager
def full(pool):
    """Every worker of ``pool`` is busy, and as many more tasks wait."""
    go_on = threading.Event()
    busy = [pool.submit(go_on.wait, 30) for _ in range(2 * pool._max_workers)]
    try:
        yield go_on
    finally:
        go_on.set()
        assert not futures.wait(busy, timeout=5).not_done


def comes(true, seconds=5.0):
    end = time.monotonic() + seconds
    while not true() and time.monotonic() < end:
        time.sleep(0.01)
    return true()


def compared(client):
    return marker(client).get(UNCHECKED, firestore.DELETE_FIELD) is firestore.DELETE_FIELD


async def test_a_full_postprocess_pool_keeps_no_deletion_from_reading_its_words(world, pools):  # noqa: F811
    two_devices(world, *ECHO, title=f'The {SECRET}')
    client = world.firestore()
    with full(executors.postprocess_executor):
        world.commit_deletion('gone', client)
        client.rows.pop(path('conversations', 'gone'))
        beside.wake_neighbours('u', ['gone'], firestore_client=client)
        assert comes(lambda: compared(client) and world.wakes)
        world.cards.pop('gone')
        world.reload(client)
        card = world.cards['kept']
        assert [line['text'] for line in card['transcript_segments']] == [OWN], 'found by the deleted words alone'
        assert card[CLEAN_OF] == ['gone'] and card['v3_process_pending'] and not world.leaks()


async def test_a_full_pool_of_deletions_keeps_no_other_work_waiting(world, pools):  # noqa: F811
    two_devices(world, *ECHO, title=f'The {SECRET}')
    world.monkeypatch.setattr(beside, '_SECONDS', 0.2)
    client = world.firestore()
    with full(executors.beside_deletion_executor):
        assert executors.postprocess_executor.submit(lambda: 'done').result(timeout=2) == 'done'
        started = time.monotonic()
        world.commit_deletion('gone', client)
        assert time.monotonic() - started < 1.5 and marker(client)[UNCHECKED]['until'], 'the deletion waits for none'
    assert comes(lambda: compared(client)), 'and what waited is done then'


async def test_it_has_four_threads_that_are_shut_down_with_the_others():
    assert executors.beside_deletion_executor._max_workers == 4
    assert executors.beside_deletion_executor in executors._ALL_EXECUTORS


@pytest.mark.parametrize('waited, left', [(0, 25), (19, 25), (20, 25), (30, 15), (45, 0), (60, -15)])
async def test_work_that_waits_for_a_thread_keeps_its_time(monkeypatch, waited, left):
    clock, queued, seen = [100.0], [], []
    monkeypatch.setattr(rpc_deadline, 'now', lambda: clock[0])
    pool = SimpleNamespace(submit=lambda work, *args: queued.append(partial(work, *args)) or futures.Future())
    monkeypatch.setattr(beside, 'beside_deletion_executor', pool)
    beside._go_on(lambda: seen.append(rpc_deadline.current() - clock[0]), 0)
    clock[0] += waited
    queued[0]()
    assert seen == [left]


async def test_the_purge_never_takes_work_for_left_alone_that_still_may_run():
    assert beside._WORK_SECONDS + beside._PATIENCE < beside._LEFT_ALONE.total_seconds()


async def test_waiting_for_a_merge_takes_no_thread(world, pools):  # noqa: F811
    """The next look comes with the words, and in the context of the request."""
    request = ContextVar('request', default=None)
    two_devices(world, *ECHO, title=f'The {SECRET}')
    client, looks, look = world.firestore(), [], beside._look
    read = {**deepcopy(kept(client)), 'id': 'kept'}
    client.rows[path('conversations', 'joined')] = {**deepcopy(read), 'id': 'joined', 'v3_recording_ids': []}
    kept(client)['transcript_corrections_moved_to'] = 'joined'

    def noted(*args):
        looks.append((request.get(), rpc_deadline.remaining()))
        return look(*args)

    world.monkeypatch.setattr(beside, '_look', noted)
    world.monkeypatch.setattr(beside, '_MERGE_SECONDS', 1.0)
    request.set('this one')
    world.commit_deletion('gone', client)
    assert comes(lambda: looks) and not compared(client)
    pool = executors.beside_deletion_executor
    together = threading.Barrier(pool._max_workers)
    assert all(future.result(timeout=5) is not None for future in [pool.submit(together.wait, 0.8) for _ in range(4)])
    assert len(looks) == 1, 'all four threads were free before the second look'
    apply_field_deletes(client)
    store.transfer_claims('u', [read], kept(client, 'joined'), firestore_client=client)
    apply_field_deletes(client)
    assert comes(lambda: compared(client)) and len(looks) == 2
    assert SECRET not in str(kept(client, 'joined')['transcript_segments']) and kept(client, 'joined')[CLEAN_OF]
    assert {name for name, _ in looks} == {'this one'} and all(20 < left <= 25 for _, left in looks)


async def test_it_looks_again_only_for_a_merge_that_is_going_on(world, monkeypatch):  # noqa: F811
    apart(world)
    found, seen = [['gone', 'cleared'], ['error'], ['cleared']], []

    def look(client, uid, cid, unchecked, said, outcomes):
        outcomes += found[len(seen)]
        seen.append(list(outcomes))
        return False

    for name, fake in (('_look', look), ('_later', lambda seconds, again, context: again())):
        monkeypatch.setattr(beside, name, fake)
    world.commit_deletion('gone', world.firestore())
    assert seen == [['gone', 'cleared'], ['cleared', 'error']]


async def test_a_look_that_cannot_start_any_more_is_only_logged(monkeypatch):
    logged, broken = [], RuntimeError('cannot schedule new futures after shutdown')

    def closed():
        raise broken

    monkeypatch.setattr(beside, '_log_error', logged.append)
    beside._later(0, closed, beside.contextvars.copy_context())
    assert comes(lambda: logged == [broken])


async def test_the_last_wake_never_raises(monkeypatch):
    logged, broken = [], RuntimeError('no queue')
    monkeypatch.setattr(beside, '_log_error', logged.append)
    monkeypatch.setattr(beside, '_wake_all', lambda *_: (_ for _ in ()).throw(broken))
    assert beside.wake_neighbours('u', ['gone'], last=True) is False and logged == [broken]


# ---- the switch ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize('value, on', [(None, True), ('', True), ('on', True), ('off', False), ('0', False)])
async def test_the_switch_is_on_by_default_and_read_on_each_use(monkeypatch, value, on):
    monkeypatch.setenv(SWITCH, 'off' if on else 'on')
    assert beside_deletion_enabled() is not on
    monkeypatch.delenv(SWITCH)
    if value is not None:
        monkeypatch.setenv(SWITCH, value)
    assert beside_deletion_enabled() is on


async def test_switched_off_a_deletion_marks_what_it_owes_and_touches_nobody(world, monkeypatch):  # noqa: F811
    beside_each_other(world, 'before', shared=True, title=f'The {SECRET}')
    on = world.firestore()
    world.commit_deletion('gone', on)  # the same with the step, for what does not depend on it
    for told in (world.gone, world.wakes, world.indexed):
        told.clear()

    monkeypatch.setenv(SWITCH, 'off')
    client = world.firestore()
    before = deepcopy(kept(client))
    monkeypatch.setattr(beside, '_look', lambda *_: pytest.fail('a neighbour was looked at'))
    monkeypatch.setattr(store, 'overlapping', lambda *_, **__: pytest.fail('a neighbour was read'))
    world.delete('gone', client=client)
    assert kept(client) == before and not world.wakes and not world.indexed
    for rid in ('live', 'mac'):
        recording, same = client.rows[path('conversations', rid)], on.rows[path('conversations', rid)]
        for name in ('deleted_spans', 'unread', UNREAD_LINES):
            assert recording.get(name) == same.get(name)
    owes = marker(client)[UNCHECKED]
    assert owes['recordings'] and isinstance(owes['until'], datetime) and beside.owed(marker(client))
    assert world.shown() == ('', ''), 'the reader hides what the deletion cuts into'

    later(client)
    assert beside.finish_neighbours('u', ['gone'], firestore_client=client) is False
    assert beside.wake_neighbours('u', ['gone'], firestore_client=client, last=True) is False
    assert kept(client) == before and marker(client)[UNCHECKED]['recordings'] == owes['recordings']


async def test_what_was_owed_while_it_was_off_is_done_once_it_is_on(world, monkeypatch):  # noqa: F811
    beside_each_other(world, 'before', shared=True, title=f'The {SECRET}')
    client = world.firestore()
    monkeypatch.setenv(SWITCH, 'off')
    world.delete('gone', client=client)
    later(client)
    monkeypatch.setenv(SWITCH, 'on')
    assert beside.finish_neighbours('u', ['gone'], firestore_client=client) is True
    apply_field_deletes(client)
    assert beside.wake_neighbours('u', ['gone'], firestore_client=client, last=True)
    apply_field_deletes(client)
    world.reload(client)
    assert world.wakes == ['beside_deletion'] and world.cards['kept']['v3_process_pending']
    world.notes()
    assert all(world.shown()) and SECRET not in str(world.shown())


@pytest.mark.parametrize(
    'marks, owes',
    [
        ({}, False),
        ({UNCHECKED: {'recordings': ['r']}}, True),
        ({UNCHECKED: {'recordings': ['r'], 'left': ['kept']}}, True),
        ({UNCHECKED: {'recordings': ['r'], 'left': [], 'blind': ['kept']}}, False),  # nobody can compare it any more
        ({WAITING_NOTES: ['kept']}, True),
        ({UNCHECKED: {'recordings': ['r'], 'left': []}, WAITING_NOTES: ['kept']}, True),
    ],
)
async def test_what_a_deletion_owes(marks, owes):
    assert beside.owed(marks) is owes


@pytest.mark.parametrize('batch', [False, True], ids=['own rows', 'with other deletions'])
async def test_a_last_purge_waits_for_the_switch_without_using_up_its_attempts(
    monkeypatch, owner, tombstone_db, armed, batch  # noqa: F811
):
    owner.plane()
    mark = tombstone_db.docs[f'users/{UID}/deleted_conversations/c1']
    mark[UNCHECKED] = {'recordings': ['r'], 'until': datetime(2020, 1, 1, tzinfo=timezone.utc)}
    key, looked = f'{jobs.COLLECTION}/{armed}', []
    tombstone_db.docs[key].update(post_window=True, generation=1, attempts=jobs.NEIGHBOUR_ATTEMPTS)
    if batch:
        tombstone_db.docs[key]['owner_batch'] = {}
    monkeypatch.setattr(jobs, 'owner_rows', lambda uid, *, firestore_client: [])
    monkeypatch.setattr(beside, '_look', lambda client, uid, cid, *_: looked.append(cid) or True)
    monkeypatch.setenv(SWITCH, 'off')
    for generation in (1, 2, 3):
        assert _run(armed, generation) == 'switched_off'
        row = tombstone_db.docs[key]
        wait = (row['post_window_due_at'] - datetime.now(timezone.utc)).total_seconds()
        assert abs(wait - 6 * 60 * 60) < 60 and row['attempts'] == 0
        assert row['last_outcome'] == 'switched_off' and row['progress'] == {'ns': 0}
        assert row.get('owner_batch', firestore.DELETE_FIELD) is firestore.DELETE_FIELD, 'it holds up no other deletion'
        row.pop('owner_batch', None)
        row.update(
            state='dispatched', generation=generation + 1, post_window_due_at=datetime(2020, 1, 1, tzinfo=timezone.utc)
        )
    assert not looked and mark[UNCHECKED]
    monkeypatch.setenv(SWITCH, 'on')
    assert _run(armed, 4) == 'purged' and looked == ['c1']
    assert key not in tombstone_db.docs


@pytest.mark.parametrize('post_window, owes', [(False, True), (True, False)], ids=['first pass', 'nothing owed'])
async def test_a_purge_that_owes_nothing_now_ends_while_it_is_off(
    monkeypatch, owner, tombstone_db, armed, post_window, owes  # noqa: F811
):
    owner.plane()
    if owes:
        tombstone_db.docs[f'users/{UID}/deleted_conversations/c1'][UNCHECKED] = {'recordings': ['r']}
    tombstone_db.docs[f'{jobs.COLLECTION}/{armed}'].update(post_window=post_window, generation=1)
    monkeypatch.setattr(jobs, 'owner_rows', lambda uid, *, firestore_client: [])
    monkeypatch.setenv(SWITCH, 'off')
    assert _run(armed, 1) == 'purged'


# ---- so many lines on one document --------------------------------------------------------------------------


def line(n, *, named=True):
    return {'id': f'line-{n}' if named else '', 'start': at(n), 'end': at(n + 1), 'text': f'word {n}'}


def ids(marks):
    return [name for mark in marks for name in mark.get('ids', ())]


async def test_so_many_lines_are_named_one_by_one_and_more_by_their_time():
    most = unread_lines._MOST_NAMED
    marks = unread_lines.beside('gone', [line(n) for n in range(most)])
    assert most == 5000 and len(ids(marks)) == most and unread_lines.limited(marks) is marks
    more = unread_lines.limited(unread_lines.beside('gone', [line(n) for n in range(most + 1)]))
    assert more == [{'conversation_id': 'gone', 'start': at(0), 'end': at(most + 1)}]


async def test_a_line_without_an_id_takes_the_room_of_four():
    many = unread_lines._MOST_NAMED // 4
    marks = unread_lines.beside('gone', [line(n, named=False) for n in range(many)])
    assert len(marks) == many and all('ids' not in mark for mark in marks)
    marks = unread_lines.beside('gone', [line(n, named=False) for n in range(many + 1)])
    assert marks == [{'conversation_id': 'gone', 'start': at(0), 'end': at(many + 1)}]


async def test_an_earlier_attempt_counts_with_what_it_put_there():
    first = unread_lines.beside('gone', [line(n) for n in range(3000)])
    again = unread_lines.beside('gone', [line(n) for n in range(3000, 5001)])
    assert unread_lines.limited(again) is again
    assert unread_lines.limited([*first, *again]) == [{'conversation_id': 'gone', 'start': at(0), 'end': at(5001)}]


async def test_the_deletion_with_the_most_lines_gives_its_names_up_first():
    small = unread_lines.beside('small', [line(n) for n in range(50)])
    large = unread_lines.beside('large', [line(n) for n in range(100, 5090)])
    marks = unread_lines.limited([*small, *large])
    assert marks == [*small, {'conversation_id': 'large', 'start': at(100), 'end': at(5090)}]
    assert unread_lines.limited(marks) is marks


async def test_a_time_for_every_deletion_is_the_least_it_can_say():
    marks = [{'conversation_id': f'c{n}', 'start': at(n), 'end': at(n + 1)} for n in range(5001)]
    assert unread_lines.limited(marks) is marks


@pytest.fixture
def six(monkeypatch):
    """One document names six lines at most."""
    monkeypatch.setattr(unread_lines, '_MOST_NAMED', 6)


def cut(*lines):
    """A deleted conversation with ``lines`` that no deleted time covers."""
    said = [{'id': name, 'text': 'word', 'start': n, 'end': n + 1} for n, name in lines]
    row = {'started_at': at(0), 'finished_at': at(60), 'transcript_segments': said}
    span = {'conversation_id': 'gone', 'start': at(30), 'end': at(40)}
    return beside.Deleted(raw=row, row=row, seconds=1.0), span


@pytest.mark.parametrize(
    'lines, readable, whole',
    [
        ([(10, 'a'), (11, 'b')], False, False),
        ([(10, 'a'), (11, 'b'), (12, 'c')], False, True),
        ([(10, 'a'), (11, 'b'), (12, 'c')], True, False),  # they are marked on the recording
        ([(10, 'a'), (12, '')], True, True),
    ],
)
async def test_a_marker_counts_what_an_earlier_attempt_put_there(six, lines, readable, whole):
    earlier = unread_lines.beside('gone', [line(n) for n in range(4)])
    gone, span = cut(*lines)
    recording = SimpleNamespace(to_dict=lambda: {'id': 'live'}) if readable else SimpleNamespace()
    writes = [(SimpleNamespace(id='live', get=lambda: recording), {'deleted_spans': [span]}, None)]
    gone.marked('gone', writes, {UNCHECKED: {'unmarked': earlier}})
    end = at(max(n for n, _ in lines) + 1)
    if whole:
        assert gone.unmarked == [{'conversation_id': 'gone', 'start': at(0), 'end': end}]
    else:
        assert gone.unmarked[:4] == earlier and ids(gone.unmarked[4:]) == ([] if readable else ['a', 'b'])


@pytest.mark.parametrize('lines, exact', [(2, True), (3, False)])
async def test_a_second_reading_keeps_the_limit_and_does_not_call_a_time_exact(monkeypatch, six, lines, exact):
    gone, span = cut(*((n, f'late-{n}') for n in range(10, 10 + lines)))
    gone.unmarked = unread_lines.beside('gone', [line(n) for n in range(4)])
    monkeypatch.setattr(beside, '_cut_before', lambda *_: ([span], set()))
    gone.read_again('u', 'gone', None)
    assert gone.exact is exact and len(ids(gone.unmarked)) == (6 if exact else 0) and gone.unmarked


def echoes(world, monkeypatch):  # noqa: F811
    """Seven deleted lines that another device heard too, and a recording without room for a mark."""
    monkeypatch.setattr('database.conversation_headroom.needs_space', lambda row, *_: UNREAD_LINES in row)
    said = [(n, n + 1, f'the {SECRET} {n}') for n in range(40, 47)]
    two_devices(world, *said, (51, 95, OWN), gone=(0, 50, ' '.join(text for _, _, text in said)))
    return [{'conversation_id': 'gone', 'start': at(40), 'end': at(47)}]


async def test_a_neighbour_names_no_more_than_the_limit(world, monkeypatch, six):  # noqa: F811
    whole = echoes(world, monkeypatch)
    world.delete('gone')
    assert world.cards['kept'][UNMARKED] == whole and not world.leaks()


async def test_a_merge_of_two_neighbours_names_no_more_than_the_limit(monkeypatch):
    monkeypatch.setattr(unread_lines, '_MOST_NAMED', 9)
    parts = [
        {'id': cid, UNMARKED: unread_lines.beside(cid, [line(n) for n in range(first, first + 5)])}
        for cid, first in (('a', 0), ('b', 10))
    ]
    names = beside.merged_marks(None, 'u', None, {'id': 'joined'}, parts, {})[UNMARKED]
    assert names == [*parts[1][UNMARKED], {'conversation_id': 'a', 'start': at(0), 'end': at(5)}]
