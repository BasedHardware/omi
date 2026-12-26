"""Every way a piece gets on the month's counter, against ``free_ready``: none of them may take the month past the plan.

``g`` is 60 minutes of another upload. ``next`` is a recording of 110 minutes that asks. With 180 minutes used the two
would make 350 of 300, so ``next`` must wait until the charge of ``g`` is known.
"""

from copy import deepcopy
from threading import Barrier, Thread
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from cachetools import TTLCache

from config import reliability_experiments
from config.batch_census import JOB_STATES
from database import rpc_deadline
from database.batch_pipeline_allowance_hold import park
from database.batch_pipeline_quarantine_recovery import expire_held_in_transaction
from database.batch_pipeline_store import FirestoreTransaction
from tests.unit.test_batch_free_ready import (
    DEC,
    LANGUAGE_PARKED,
    MINUTE,
    OWNER,
    at,
    ten_minutes_later,
    world,
)  # noqa: F401
from tests.unit.test_batch_pipeline_merge_deleted_head import DeletionStore
from tests.unit.test_batch_pipeline_scheduler import MemoryStore, MemoryTransaction
from utils.batch_pipeline import backlog_release_checks as checks
from utils.batch_pipeline import free_ready, go_uncounted, held_terminal
from utils.batch_pipeline import free_ready_unpaid as unpaid
from utils.batch_pipeline.contracts import Priority, WorkItem
from utils.batch_pipeline.merge import GPU_DEPTH_HOLD_AGE_SECONDS, OrderedMerge
from utils.batch_pipeline.scheduler import Scheduler, owner_key

KEY = owner_key(OWNER)
GPU = 'parakeet'
FRONT, BEHIND = DEC - 2 * 3600, DEC + 9 * 3600
COMES = {'u9': {'2026-12': 60 * MINUTE}}


@pytest.fixture
def asks(world):
    world.piece('next', DEC, 110, upload='u2', conversation_id='c2', privacy_generation=0)
    world.used['2026-12'] = 180
    return world


def piece(world, name='g', capture=FRONT, minutes=60, *, upload='u9', siblings=None, **row):
    extra = {'conversation_id': f'c-{name}', 'privacy_generation': 0}
    world.piece(name, capture, minutes, upload=upload, siblings=siblings, route=GPU, **extra)
    world.store.rows['jobs', name].update(row)
    return world.store.rows['jobs', name]


def owed(world):
    """What the rule would subtract now. ``next`` itself asks, so it is not in it."""
    return unpaid._read(world.store, OWNER, world.now).uploads


def publish(world, *, depth=0, release=None):
    merge = OrderedMerge(world.store, head_wait_seconds=60, catch_up_depth=depth, release_facts=world.facts)
    return merge.commit_next(OWNER, world.now, release=release)


def in_front(world, state):
    """An earlier piece without a result; the caller takes it away once it was passed."""
    clock = {'lease_until': world.now + 60, 'available_at': world.now, 'enqueued_at': world.now - 10}
    piece(world, 'h', FRONT - 3600, 1, upload='u8', state=state, **clock)


def strict_order(world, _):
    piece(world)
    return publish(world), set()


def fresh_piece_of_a_provider(world, _):
    piece(world, fresh_capture=True, stt_route={'stt_route': 'provider'})
    return publish(world), set()


def head_wait_over(world, _):
    in_front(world, 'leased')
    piece(world)
    return publish(world), {'head_wait_bypass'}


def head_is_gone(world, monkeypatch):
    in_front(world, 'dead')
    piece(world, ready_at=world.now)
    world.store.rows['jobs', 'next']['ready_at'] = world.now  # Nobody has waited out the head wait.
    monkeypatch.setenv(reliability_experiments.ENV, reliability_experiments.COMMIT_WAKE_FLAG_KEY)
    return publish(world), {'gone_head_skip'}


def fresh_before_the_backlog(world, _):
    piece(world, capture=BEHIND, fresh_capture=True)
    return publish(world), {'fresh_first'}


def fresh_before_the_backlog_without_the_gate(world, monkeypatch):
    monkeypatch.setenv('BATCH_PIPELINE_MERGE_TX_FRESH_GATE_ENABLED', 'false')
    return fresh_before_the_backlog(world, monkeypatch)


def recovered_piece_woken(world, _):
    in_front(world, 'leased')
    piece(world, ready_at=world.now, recovery_state='recovered')
    return publish(world, release=['g']), {'recovered_release'}


def past_the_held_head(world, monkeypatch):
    monkeypatch.setenv(reliability_experiments.ENV, reliability_experiments.GPU_PAST_HELD_HEAD_FLAG_KEY)
    piece(world, capture=BEHIND)
    return publish(world), {'head_wait_bypass'}


def aged_over_the_depth(world, _):
    piece(world, ready_at=world.now - GPU_DEPTH_HOLD_AGE_SECONDS - 1)
    rows = world.store.rows
    rows['owners', KEY] = {'log_sequence': 1800, 'projection_watermark': 'p1'}
    rows['results', 'p1'] = {'log_sequence': 1, 'owner_key': 'another'}
    entry = publish(world, depth=16)
    rows = world.store.rows
    del rows['results', 'p1']
    rows['owners', KEY].update(log_sequence=0, projection_watermark=None)
    return entry, {'aged_gpu_release'}


def past_a_deleted_head(world, _):
    rows, world.store = world.store.rows, DeletionStore()
    world.store.rows = rows
    world.store.deleted.add('c-h')
    in_front(world, 'result_ready')
    piece(world)
    return publish(world), set()


def a_repeated_file(world, _):
    """Its own charge is nothing, but only the charge says so."""
    piece(world, source_alias={'segment_id': 'original'})
    return publish(world), set()


def a_repeated_file_recognised_after_all(world, _):
    row = piece(world)
    slot = {'segment_id': 'g', 'owner_key': KEY, 'capture_at': FRONT, 'log_sequence': 1, 'projection_state': 'pending'}
    row['source_alias_fallback'] = {'source_segment_id': 'original', 'log_slot': slot}
    world.put('content', f'{OWNER}/u9', {'status': 'processing', 'job_id': 'job-u9', 'dispatch_protocol': 'batch_v1'})
    return publish(world), set()


def its_card_was_held(world, _):
    """Projection held it and lets it go later: a charge in between leaves it out."""
    piece(world)
    entry = publish(world)
    world.store.rows['results', 'g'].update(projection_state='quarantine_held', projection={'state': 'quarantined'})
    world.ledgers['u9'] = {'status': 'partial', 'usage_committed_seconds': 0}
    return entry, set()


WAYS = [
    strict_order,
    fresh_piece_of_a_provider,
    head_wait_over,
    head_is_gone,
    fresh_before_the_backlog,
    fresh_before_the_backlog_without_the_gate,
    recovered_piece_woken,
    past_the_held_head,
    aged_over_the_depth,
    past_a_deleted_head,
    a_repeated_file,
    a_repeated_file_recognised_after_all,
    its_card_was_held,
]
MARKS = {'head_wait_bypass', 'gone_head_skip', 'fresh_first', 'recovered_release', 'aged_gpu_release'}


def settle(world):
    """``next`` waits for the charge of ``g``, stays when it had speech, and goes when it had none."""
    ten_minutes_later()
    assert world.drain() == [] and world.refusal() == 'free_uncharged'
    world.charge('u9', 240)
    assert world.drain() == [] and world.refusal() == 'free_minutes'
    world.charge('u9', 180)
    assert world.drain() == ['next']


@pytest.mark.parametrize('way', WAYS, ids=lambda way: way.__name__)
def test_350_of_300_minutes_whichever_way_the_other_piece_was_published(asks, monkeypatch, way):
    with monkeypatch.context() as patch:
        entry, marks = way(asks, patch)
    assert entry['segment_id'] == 'g' and {mark for mark in MARKS if entry.get(mark)} == marks
    asks.store.rows.pop(('jobs', 'h'), None)
    assert owed(asks) == COMES
    settle(asks)


@pytest.mark.parametrize('way', WAYS[:9], ids=lambda way: way.__name__)
def test_it_counts_before_it_is_published_too(asks, monkeypatch, way):
    with monkeypatch.context() as patch:
        patch.setattr(OrderedMerge, 'commit_next', Mock(return_value=None))
        way(asks, patch)
    assert asks.store.rows['jobs', 'g']['merge_pending'] is True
    assert owed(asks)['u9'] == COMES['u9']


def admit(world, name='g', capture=FRONT, minutes=60):
    """Through the real queue, received just now."""
    work = WorkItem(name, OWNER, capture, f'gs://synthetic/{name}', minutes * MINUTE, Priority.DEEP, 'conversation')
    assert Scheduler(world.store).enqueue(work, world.now)
    binding = {'content_id': 'u9', 'job_id': 'job-u9', 'segment_ids': [name]}
    world.store.rows['jobs', name].update(projection_binding=binding, stt_route={'stt_route': GPU})


def known(world):
    """What the commit transaction would use now. The first call of a test reads it, a moment ago then."""
    unpaid.read(world.store, OWNER, world.now)
    rows = world.store.rows
    answer = unpaid.answer(OWNER, rows.get(('owners', KEY), {}), rows.get(('allowance_holds', KEY), {}))
    return answer and answer.uploads


def finish(world, name='g'):
    world.store.rows['jobs', name].update(state='result_ready', result={}, ready_at=world.now - 3600)


def change(world, body):
    assert world.store.run(lambda tx: body(tx, tx.get('jobs', 'g'))) is not False


def parked_for_the_allowance(world):
    admit(world)
    refused = {'compute_decision': {'outcome': 'held', 'reason': 'allowance_exhausted'}, 'state': 'retry'}
    world.store.rows['jobs', 'g'].update(refused)
    change(world, lambda tx, job: park(tx, job, world.now))


def parked_since_last_month(world):
    world.now = at('2027-01-05T12:00')
    parked_for_the_allowance(world)


def a_new_month(tx, job, now):
    Scheduler.release_allowance_in_transaction(tx, job, now)
    hold = tx.get('allowance_holds', KEY)
    tx.put('allowance_holds', KEY, {**hold, 'held_count': hold['held_count'] - 1})


def recovery_gave_up(world):
    admit(world)
    row = {'state': 'quarantined', 'recovery_state': 'failed_held', 'merge_pending': False}
    world.store.rows['jobs', 'g'].update(row, quarantine_reason='worker_failed')


def its_audio_was_deleted(world):
    recovery_gave_up(world)
    refused = {'refusal': {'reason': held_terminal.AUDIO_DELETED}, 'settled_at': world.now}
    world.store.rows['jobs', 'g']['recovery'] = refused


def its_audio_was_lost(world):
    its_audio_was_deleted(world)
    world.store.rows['jobs', 'g']['artifact_disposition'] = {'state': 'restored'}


def its_hold_expires(tx, job, now):
    job['held_deadline_at'] = now - 1
    return expire_held_in_transaction(tx, job, now) == 'expired'


def parked_for_its_language(world):
    recovery_gave_up(world)
    world.store.rows['jobs', 'g'].update(LANGUAGE_PARKED)


def lifted(tx, job, now):
    """As ``unpark_language`` does: no row of the owner changes."""
    tx.put('jobs', 'g', {**job, 'state': 'quarantined', 'recovery_state': 'held'})


def sent_again(tx, job, now):
    Scheduler.restore_audio_in_transaction(tx, job, now)
    owner = tx.get('owners', KEY)
    tx.put('owners', KEY, {**owner, 'revision': owner['revision'] + 1})  # As ``restore_reupload`` does.


def test_a_piece_the_idle_release_lets_go_counts_all_the_time(asks):
    """350 of 300 again: ``next`` was let through, then ``g`` came back and was charged to the same month."""
    parked_since_last_month(asks)
    asks.open()
    assert owed(asks)['u9']['2026-12'] == 60 * MINUTE
    assert publish(asks) is None and publish(asks) is None and asks.refusal() == 'free_uncharged'
    change(asks, lambda tx, job: Scheduler.release_backlog_in_transaction(tx, job, asks.now))
    assert owed(asks) == {'u9': {'2026-12': 60 * MINUTE}}
    finish(asks)
    assert publish(asks)['segment_id'] == 'g'
    settle(asks)


def test_a_parked_piece_that_will_be_judged_leaves_this_month_alone(asks):
    asks.open()
    asks.now += 60
    parked_since_last_month(asks)
    asks.store.rows['owners', KEY][checks.FIELD] = {'started_at': asks.now + 60}
    assert owed(asks) == {'u9': {'2026-12': 60 * MINUTE}}
    asks.store.rows['jobs', 'g']['capture_at'] = at('2026-10-20T12:00')
    assert owed(asks) == {'u9': {'2026-10': 60 * MINUTE}} and known(asks)
    change(asks, lambda tx, job: a_new_month(tx, job, asks.now))
    assert owed(asks) == {} and known(asks) is None  # The answer from before is of another queue.


def test_a_piece_that_is_not_parked_counts_only_where_it_is_charged(asks):
    asks.now = at('2027-01-05T12:00')
    asks.store.rows['intakes', 'job-u9'] = {'usage_period': '2027-01'}
    piece(asks)
    assert owed(asks) == {'u9': {'2027-01': 60 * MINUTE}}


def test_a_piece_of_the_same_upload_that_cannot_come_back_does_not_count(asks):
    both = ['g', 'f']
    piece(asks, siblings=both)
    row = piece(asks, 'f', FRONT + 3600, 60, siblings=both, merge_pending=False, recovery_state='failed_held')
    row.update(state='quarantined', recovery={'refusal': {'reason': held_terminal.AUDIO_DELETED}})
    assert owed(asks) == COMES
    asks.store.rows['jobs', 'f']['recovery'] = {}
    assert owed(asks) == {'u9': {'2026-12': 120 * MINUTE}}
    for state in NEVER:
        asks.store.rows['jobs', 'f']['state'] = state
        assert owed(asks) == COMES, state


def test_a_piece_let_through_keeps_its_minutes_when_its_audio_goes(asks):
    """Sent again by an operator, it goes without a second look."""
    its_audio_was_deleted(asks)
    assert owed(asks) == {}
    let_through_before(asks, None)
    assert owed(asks) == COMES


@pytest.mark.parametrize('state', unpaid.ENDED)
def test_a_piece_let_through_that_ended_for_good_gives_its_minutes_back(asks, state):
    admit(asks)
    let_through_before(asks, None)
    assert owed(asks) == COMES
    asks.store.rows['jobs', 'g'].update(state=state, merge_pending=False)
    assert owed(asks) == {} and unpaid._read(asks.store, OWNER, asks.now).waiting == ()


def queued_after_the_release_began(world, row):
    world.store.rows['owners', KEY][checks.FIELD] = {'started_at': row['enqueued_at'] - 60}


def let_through_before(world, row):
    world.store.rows['owners', KEY][unpaid.FIELD] = {'at': world.now, 'pieces': ['g']}


def recognised_after_all(world, row):
    row['source_alias_fallback'] = {'source_segment_id': 'original'}


@pytest.mark.parametrize('why', [queued_after_the_release_began, let_through_before, recognised_after_all])
def test_a_parked_piece_that_will_not_be_judged_counts_this_month_too(asks, why):
    parked_since_last_month(asks)
    asks.store.rows['owners', KEY][checks.FIELD] = {'started_at': asks.now + 60}
    why(asks, asks.store.rows['jobs', 'g'])
    assert owed(asks) == {'u9': {'2026-12': 60 * MINUTE, '2027-01': 60 * MINUTE}}
    change(asks, lambda tx, job: a_new_month(tx, job, asks.now))
    assert owed(asks)['u9']['2027-01'] == 60 * MINUTE


def test_a_piece_parked_with_a_broken_clock_counts_where_the_idle_release_charges_it(asks):
    parked_for_the_allowance(asks)
    asks.store.rows['jobs', 'g']['capture_at'] = asks.now + 90 * 86400
    asks.store.rows['owners', KEY][checks.FIELD] = {'started_at': asks.now + 60}
    assert owed(asks) == {'u9': {'2026-11': 60 * MINUTE}}
    asks.store.rows['jobs', 'g']['idle_backlog'] = {'period': '2026-10'}  # Released once before.
    assert owed(asks) == {'u9': {'2026-10': 60 * MINUTE}}


def night(tx, job, now):
    return Scheduler.requeue_quarantined_in_transaction(tx, job, now)


@pytest.mark.parametrize(
    ('leave', 'steps'),
    [(recovery_gave_up, [its_hold_expires, night]), (parked_for_its_language, [lifted, night])],
    ids=['nightly_requeue', 'lifted_language_hold'],
)
def test_350_of_300_when_a_held_piece_comes_back_by_itself(asks, monkeypatch, leave, steps):
    """The recovery gave up or never began. Nobody touches the piece, and it is charged all the same."""
    monkeypatch.setenv('BATCH_HELD_DEAD_LETTER_ENABLED', 'true')
    leave(asks)
    queued_after_the_release_began(asks, asks.store.rows['jobs', 'g'])
    asks.open()
    assert owed(asks) == known(asks) == COMES
    assert publish(asks) is None and asks.refusal() == 'free_uncharged'
    for step in steps:
        change(asks, lambda tx, job: step(tx, job, asks.now))
        assert owed(asks) == COMES
    assert asks.store.rows['jobs', 'g']['state'] == 'ready'
    finish(asks)
    assert publish(asks)['segment_id'] == 'g'
    settle(asks)


# How the rule knows of the pieces in every state of the queue.
QUEUED = {'ready', 'leased', 'retry', 'result_ready', 'vendor_held', 'provider_pending', 'provider_running'}
PUBLISHED, PARKED = {'committed'}, {'allowance_held'}
BEFORE_THE_QUEUE = {'record_pending', 'record_recovery_waiting'}  # A known limit: no length yet.
NEVER = {'privacy_blocked', 'partial_retired', 'provider_superseded'}  # Not this piece: blocked, or another took over.


def test_every_state_of_a_piece_is_accounted_for():
    """A new state must be counted by ``free_ready_unpaid`` or named here."""
    known_states = [QUEUED, PUBLISHED, PARKED, set(held_terminal.HELD_STATES), BEFORE_THE_QUEUE, NEVER]
    assert sorted(state for states in known_states for state in states) == sorted(JOB_STATES)


BACK = [(its_audio_was_deleted, Scheduler.requeue_quarantined_in_transaction), (its_audio_was_lost, sent_again)]


@pytest.mark.parametrize(('leave', 'back'), BACK, ids=['operator_redrive', 'sent_again'])
def test_a_piece_whose_audio_is_gone_counts_from_the_moment_it_is_sent_again(asks, leave, back):
    """The answer read before is not used: ``next`` would have fitted by it."""
    leave(asks)
    asks.open()
    assert known(asks) == {}
    change(asks, lambda tx, job: back(tx, job, asks.now))
    assert known(asks) is None
    in_the_queue = asks.store.rows['jobs', 'g']
    assert in_the_queue['state'] == 'ready' and in_the_queue['merge_pending'] is True
    finish(asks)
    assert publish(asks)['segment_id'] == 'g'
    settle(asks)


@pytest.mark.parametrize('capture', [FRONT, BEHIND])
def test_an_upload_received_after_the_read_is_not_missed(asks, capture):
    """Also one upload made of several files: its pieces are admitted, and charged, under one name."""
    asks.open()
    assert known(asks) == {}
    admit(asks, capture=capture)
    assert known(asks) is None, 'the queue has moved since'
    asks.store.rows['jobs', 'g']['fresh_capture'] = True
    finish(asks)
    assert publish(asks)['segment_id'] == 'g'
    settle(asks)


def test_what_changes_no_row_of_the_owner_is_seen_after_two_minutes(asks, monkeypatch):
    """A redrive through Go, or a language hold that is lifted. Its commit changes the row, so only the wait counts."""
    clock = SimpleNamespace(now=0.0)
    monkeypatch.setattr(unpaid, '_answers', TTLCache(100, unpaid.KEEP_SECONDS, timer=lambda: clock.now))
    piece(asks, enqueued_at=asks.now + 1).update(LANGUAGE_PARKED)  # Not one of those behind the release.
    asks.open()
    asks.used['2026-12'] = 191
    assert publish(asks) is None and asks.refusal() == 'free_minutes'
    asks.store.rows['jobs', 'g'].update(state='quarantined', recovery_state='held')
    asks.used['2026-12'] = 180
    clock.now = unpaid.KEEP_SECONDS + 1
    assert unpaid.KEEP_SECONDS <= 120
    asks.look_again()
    assert publish(asks) is None and asks.refusal() == free_ready.UNREAD, 'read less than a minute ago'
    unpaid._asked.clear()
    assert publish(asks) is None and asks.refusal() == 'free_uncharged'
    assert owed(asks) == COMES


class Optimistic(MemoryStore):
    """A transaction that read the owner row starts again when somebody else changed it, as the real stores do."""

    between = None

    def run(self, body):
        while True:
            with self.lock:
                before = deepcopy(self.rows)
            after = deepcopy(before)
            result = body(MemoryTransaction(after))
            meanwhile, self.between = self.between, None
            if meanwhile:
                meanwhile()
            with self.lock:
                if self.rows.get(('owners', KEY)) != before.get(('owners', KEY)):
                    continue
                self.rows = {**self.rows, **{row: value for row, value in after.items() if before.get(row) != value}}
                return result


def optimistic(world):
    rows, world.store = world.store.rows, Optimistic()
    world.store.rows = rows


def test_two_pieces_published_at_the_same_moment(asks):
    """Another worker publishes ``g`` after ``next`` was found to fit and before that is written."""
    optimistic(asks)
    asks.open()
    assert known(asks) == {}
    piece(asks, capture=BEHIND, fresh_capture=True)
    asks.store.rows['jobs', 'g']['merge_pending'] = False  # Admitted a moment later, by the other worker.
    seen = []

    def the_other_worker():
        asks.store.rows['jobs', 'g']['merge_pending'] = True
        seen.append(publish(asks)['segment_id'])

    no_room = free_ready._no_room

    def judged(*args):
        answer = no_room(*args)
        seen.append(answer or 'fits')
        asks.store.between = the_other_worker
        return answer

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(free_ready, '_no_room', judged)
        assert publish(asks) is None and asks.refusal() == free_ready.UNREAD
    assert seen == ['fits', 'g']
    settle(asks)


def test_two_workers_and_two_recordings_that_fit_only_alone(asks):
    optimistic(asks)
    asks.piece('second', DEC + 12 * 3600, 110, upload='u3', conversation_id='c3', privacy_generation=0)
    asks.open()
    start, published = Barrier(4), []

    def work():
        start.wait()
        for _ in range(6):
            unpaid._asked.clear()
            published.append(publish(asks))

    workers = [Thread(target=work) for _ in range(4)]
    [worker.start() for worker in workers]
    [worker.join() for worker in workers]
    assert [entry['segment_id'] for entry in published if entry] == ['next']
    asks.charge('u2', 290)
    assert asks.drain() == [] and asks.refusal() == 'free_minutes'


@pytest.mark.parametrize(('batch_only', 'counted'), [(True, COMES), (False, {'u9': {}}), (None, {'u9': {}})])
def test_a_native_recording_counts_only_when_it_is_charged_from_here(asks, batch_only, counted):
    piece(asks)['projection_binding']['native_record'] = True
    if batch_only is not None:
        asks.put('intakes', 'job-u9', {'server_batch_only': batch_only})
    assert owed(asks) == counted
    assert publish(asks)['segment_id'] == 'g'
    if batch_only:
        return settle(asks)
    assert asks.drain() == ['next']


PROVIDER = {'stt_route': 'provider'}


def test_only_the_pieces_that_come_without_asking_count(world):
    """``g`` comes by itself. The others ask when their turn comes, except a repeat that was recognised after all."""
    piece(world, siblings=['g', 'asks', 'repeat'], fresh_capture=True)
    piece(world, 'asks', FRONT + 3600, 30, siblings=['g', 'asks', 'repeat'], stt_route=PROVIDER)
    piece(world, 'repeat', FRONT + 7200, 20, siblings=['g', 'asks', 'repeat'], stt_route=PROVIDER)
    assert owed(world) == COMES
    world.store.rows['jobs', 'repeat']['source_alias_fallback'] = {'source_segment_id': 'original'}
    assert owed(world) == {'u9': {'2026-12': 80 * MINUTE}}


def test_our_own_pieces_behind_the_release_ask_too(world):
    """They leave only through its checks. A later part of the same recording can still take an earlier one along."""
    row = piece(world)
    assert owed(world) == COMES
    world.put('owners', KEY, {checks.FIELD: {'started_at': row['enqueued_at'] + 1}})
    assert owed(world) == {}
    row = world.store.rows['jobs', 'g']
    row['projection_binding']['native_record'] = True
    world.put('intakes', 'job-u9', {'server_batch_only': True})
    assert owed(world) == COMES


def test_a_piece_sent_again_counts_whole_whatever_it_had_before(world):
    piece(world, fresh_capture=True)
    world.store.rows['results', 'g'] = {'projection': {'state': 'ready', 'speech_seconds': 0}}
    assert owed(world) == COMES


def test_a_piece_of_the_same_upload_that_was_published_counts_once(world):
    piece(world, siblings=['g', 'next'], fresh_capture=True)
    assert publish(world)['segment_id'] == 'g'
    piece(world, 'next', DEC, 90, siblings=['g', 'next'], stt_route=PROVIDER)
    world.used['2026-12'] = 150
    assert world.drain() == ['next']  # 150 + 60 + 90 of 300.


def test_a_later_recording_takes_over_what_is_still_to_come_of_the_last(world):
    """``b`` was let begin with ``a`` and is parked. Its minutes stay kept, and it goes by its grant when it returns."""
    world.begin('a', 'b', 'c')
    world.store.rows['jobs', 'b'].update(LANGUAGE_PARKED)
    piece(world, 'fresh', FRONT, 10, upload='u7', fresh_capture=True)
    assert world.drain() == ['fresh', 'c']
    piece(world, 'more', BEHIND, 10, upload='u6', fresh_capture=True)
    assert unpaid._read(world.store, OWNER, world.now).waiting == ((DEC + 11 * MINUTE, 'b'),)
    assert world.drain() == ['more']
    world.piece('next', DEC + 5 * 3600, 10, upload='u2')
    ten_minutes_later()
    assert world.drain() == ['next']
    assert world.grant() == ['b']


@pytest.mark.parametrize(
    ('now', 'capture', 'enqueued', 'intake', 'months'),
    [
        ('2026-12-20T12:00', '2026-12-19T12:00', '2026-12-20T11:00', {}, {'2026-12'}),
        ('2026-12-30T12:00', '2026-12-30T10:00', '2026-12-30T11:00', {}, {'2026-12', '2027-01'}),
        ('2026-12-30T12:00', '2026-11-30T10:00', '2026-12-30T11:00', {}, {'2026-11', '2026-12', '2027-01'}),
        ('2027-01-01T06:00', '2026-12-31T20:00', '2026-12-31T21:00', {}, {'2026-12', '2027-01'}),
        ('2027-01-01T06:00', '2026-12-31T20:00', '2026-12-31T21:00', {'usage_period': '2026-12'}, {'2026-12'}),
        ('2026-12-20T12:00', '2026-11-30T12:00', '2026-12-10T12:00', {}, {'2026-11'}),
        ('2026-12-20T12:00', '2026-11-20T12:00', '2026-11-30T12:00', {'usage_period': '2026-12'}, {'2026-11'}),
    ],
    ids=['on_time', 'soon', 'old_and_soon', 'after_midnight', 'fixed_by_the_upload', 'late', 'before_the_rollover'],
)
def test_every_month_the_charge_can_go_to(now, capture, enqueued, intake, months):
    assert unpaid._months({'capture_at': at(capture), 'enqueued_at': at(enqueued)}, intake, at(now)) == months


def test_the_month_of_an_allowance_hold_goes_before_the_later_ones():
    row = {'capture_at': at('2026-11-20T12:00'), 'enqueued_at': at('2026-12-10T12:00')}
    parked = {**row, 'idle_backlog': {'period': '2026-10'}}
    assert unpaid._months(parked, {'usage_period': '2026-12'}, at('2026-12-20T12:00')) == {'2026-10'}


def test_a_piece_let_through_that_went_another_way_is_not_kept_twice(world):
    world.begin('a', 'b', 'c')
    world.store.rows['jobs', 'b'].update(state='committed', merge_pending=False)
    assert [name for _, name in unpaid._read(world.store, OWNER, world.now).waiting] == ['c']


@pytest.fixture
def limit_to(monkeypatch):
    """Lower one limit of the count, so that a few pieces reach it."""
    return lambda name, value: monkeypatch.setattr(unpaid, name, value)


def test_what_asks_when_its_turn_comes_does_not_use_up_the_limits(asks, limit_to):
    for index in range(5):
        asks.piece(f'w{index}', BEHIND + index * 3600, 1, upload=f'w{index}')
    limit_to('MAX_SIBLINGS', 4)
    assert known(asks) == {}


def test_a_failed_read_is_not_repeated_within_the_minute(asks, monkeypatch):
    read = Mock(side_effect=TimeoutError)
    monkeypatch.setattr(asks.store, 'unsettled_pieces', read)
    asks.open()
    for _ in range(3):
        assert publish(asks) is None and asks.refusal() == free_ready.UNREAD
    assert read.call_count == 1
    unpaid._asked.clear()  # A minute.
    assert publish(asks) is None and read.call_count == 2


@pytest.mark.parametrize('limit', ['MAX_PENDING', 'MAX_UNSETTLED', 'MAX_SIBLINGS'])
def test_an_owner_with_more_than_can_be_counted_is_held(asks, limit_to, limit):
    for index in range(5):
        piece(asks, f'g{index}', FRONT + index * 61, 1, upload=f'v{index}', fresh_capture=True)
        assert limit != 'MAX_UNSETTLED' or publish(asks)
    if limit != 'MAX_UNSETTLED':
        for index in range(5):
            asks.store.rows['jobs', f'g{index}']['capture_at'] += BEHIND - FRONT
    limit_to(limit, 4)
    limit_to('PAGE_ROWS', 2)
    assert known(asks) is None and unpaid._answers[OWNER].uploads is None
    rows = asks.store.rows
    tx, owner = MemoryTransaction(rows), rows.get(('owners', KEY), {})
    asked = free_ready.judge(tx, owner, rows['jobs', 'next'], None, asks.user, asks.now, lambda row: None, asks.store)
    assert asked == ('free_uncounted', None)


def test_an_owner_with_just_as_many_as_can_be_counted_is_counted(asks, limit_to):
    for index in range(5):
        piece(asks, f'g{index}', BEHIND + index * 61, 1, upload=f'v{index}', fresh_capture=True)
    limit_to('MAX_SIBLINGS', 5)
    assert known(asks) is not None


def test_too_many_parked_pieces_hold_the_owner(asks, limit_to):
    for index in range(4):
        piece(
            asks, f'g{index}', FRONT + index * 61, 0.01, upload=f'v{index}', state='allowance_held', merge_pending=False
        )
    limit_to('PAGE_ROWS', 2)
    assert len(owed(asks)) == 4
    limit_to('MAX_PENDING', 4)
    assert owed(asks) is None


def test_pieces_whose_audio_is_gone_do_not_stop_the_account(asks, limit_to, monkeypatch):
    for index in range(5):
        row = piece(asks, f'g{index}', FRONT + index * 61, 1, upload=f'v{index}', merge_pending=False)
        gone = {'refusal': {'reason': held_terminal.RETAINED_DIGEST_CHANGED}}
        row.update(state='quarantined', recovery_state='failed_held', recovery=gone)
    limit_to('MAX_UNSETTLED', 4)
    assert owed(asks) == {}
    monkeypatch.setattr(held_terminal, 'MAX_HELD', 5)
    asks.open()
    assert publish(asks) is None and publish(asks) is None and asks.refusal() == free_ready.UNREAD


@pytest.fixture
def go(asks, monkeypatch):
    """The owner's uploads go through Go, except what Python already has."""
    asks.store.rows['owners', KEY] = {'batch_engine': 'to_go', 'batch_engine_epoch': 1}
    answers = SimpleNamespace(uncounted=Mock(return_value={}))
    monkeypatch.setattr(unpaid, 'uncounted', answers.uncounted)
    return answers


def test_what_go_has_not_charged_yet_counts(asks, go):
    go.uncounted.return_value = {'2026-12': 10 * MINUTE + 1}
    assert asks.drain() == [] and asks.refusal() == 'free_uncharged'
    go.uncounted.return_value = {'2026-12': 10 * MINUTE, '2026-11': 300 * MINUTE}
    ten_minutes_later()
    assert asks.drain() == ['next']
    go.uncounted.assert_called_with(OWNER)


@pytest.mark.parametrize('error', [go_uncounted.UsageUnknown, TimeoutError])
def test_nothing_is_given_out_while_go_does_not_say(asks, go, error):
    go.uncounted.side_effect = error
    assert asks.drain() == [] and asks.refusal() == free_ready.UNREAD
    go.uncounted.side_effect = None
    assert asks.drain() == ['next']


def test_nothing_is_given_out_while_go_has_audio_that_was_over_the_cap(asks, go):
    asks.over_cap_in_go = True
    assert asks.drain() == [] and asks.refusal() == 'free_uncounted'
    asks.over_cap_in_go = False
    ten_minutes_later()
    assert asks.drain() == ['next']


def test_go_is_asked_after_a_way_back_to_python_too(asks, go):
    asks.store.rows['owners', KEY] = {'batch_engine': 'python', 'batch_engine_epoch': 3}
    go.uncounted.return_value = {'2026-12': 60 * MINUTE}
    assert asks.drain() == [] and asks.refusal() == 'free_uncharged'


def test_an_owner_whose_uploads_never_went_to_go_is_not_asked_about(asks, go):
    del asks.store.rows['owners', KEY]
    assert asks.drain() == ['next']
    go.uncounted.assert_not_called()


def test_nothing_is_given_out_while_go_takes_recordings_it_does_not_name(asks, go, monkeypatch):
    monkeypatch.setenv('GO_BATCH_NATIVE_RECORD_DECLARED_SERVER_BATCH_ENABLED', 'true')
    assert asks.drain() == [] and asks.refusal() == 'free_uncounted'
    monkeypatch.delenv('GO_BATCH_NATIVE_RECORD_DECLARED_SERVER_BATCH_ENABLED')
    ten_minutes_later()
    assert asks.drain() == ['next']


def test_that_switch_does_not_touch_an_owner_who_was_never_on_go(asks, monkeypatch):
    monkeypatch.setenv('GO_BATCH_NATIVE_RECORD_DECLARED_SERVER_BATCH_ENABLED', 'true')
    assert asks.drain() == ['next']


def test_one_clock_covers_the_whole_read(asks, monkeypatch):
    """A commit of this owner waits for it, so every request in it gets what is left of the same time."""
    bound, left, read = [], [], unpaid._read
    monkeypatch.setattr(unpaid, 'bind_firestore_client', bound.append)

    def timed(*args):
        left.append(rpc_deadline.remaining())
        return read(*args)

    monkeypatch.setattr(unpaid, '_read', timed)
    assert unpaid.read(asks.store, OWNER, asks.now) and len(bound) == 2
    assert 0 < left[0] <= unpaid.READ_SECONDS and rpc_deadline.remaining() is None
    unpaid._asked.clear()
    unpaid._answers.clear()
    monkeypatch.setattr(asks.store, 'unsettled_pieces', Mock(side_effect=rpc_deadline.RpcDeadlineExceeded))
    assert unpaid.read(asks.store, OWNER, asks.now) is False and not unpaid._answers


def test_the_rows_are_read_in_what_is_left_of_that_time(asks, monkeypatch):
    clock, deadlines = iter([100.0, 500.0]), []
    monkeypatch.setattr(unpaid, 'monotonic', lambda: next(clock))
    seen = lambda body, deadline: deadlines.append(deadline) or asks.store.run(body)
    monkeypatch.setattr(asks.store, 'run_read_only', seen, raising=False)
    owed(asks)
    assert deadlines == [100 + unpaid.READ_SECONDS]


def test_the_rows_of_the_uploads_are_read_together(asks, monkeypatch):
    piece(asks, siblings=['g', 'g2'])
    asked = []
    monkeypatch.setattr(MemoryTransaction, '_prefetch', lambda _, table, keys: asked.append((table, set(keys))), False)
    owed(asks)
    assert asked[1:] == [('jobs', {'g', 'g2'}), ('results', {'g', 'g2'}), ('intakes', {'job-u9'})]


def test_rows_read_together_come_in_pages_and_only_once():
    pages = []

    def get_all(refs, transaction, **options):
        pages.append((len(refs), options))
        return [SimpleNamespace(id=ref, exists=True, to_dict=lambda: {'state': 'ready'}) for ref in refs]

    table = SimpleNamespace(document=lambda key: key)
    tx = FirestoreTransaction(SimpleNamespace(collection=lambda name: table, get_all=get_all), 'ns', object())
    tx._prefetch('jobs', [str(n) for n in range(650)])
    tx._prefetch('jobs', ['1', '2', '650'])
    assert pages == [(300, {}), (300, {}), (50, {}), (1, {})] and tx.get('jobs', '649') == {'state': 'ready'}
