"""Sweep slots run on their own: a slow owner never holds up the others, and no owner runs twice at once."""

import asyncio
from types import SimpleNamespace

import pytest

from tests.unit.fixtures.work_contracts import assert_resume
from utils.sync import cap_hold_redrive as redrive, cap_work_budget


def _snap(uid):
    return SimpleNamespace(reference=SimpleNamespace(path=f'users/{uid}/processing_backlog/current'))


PROBLEMS: list[AssertionError] = []


@pytest.fixture(autouse=True)
def _worker_assertions_fail_the_test():
    PROBLEMS.clear()
    yield
    assert PROBLEMS == []


class Ring:
    """The processing rows in path order, the stored cursor, and a scripted worker."""

    def __init__(self, monkeypatch, uids, *, paid=None, examine=64):
        self.rows = [_snap(uid) for uid in uids]
        self.paid = set(uids if paid is None else paid)
        self.cursor = None
        self.cursors = []
        self.now = 1000.0
        self.budget = 300
        self.turns = []
        self.active = set()
        self.script = {}
        self.calls = []

        async def run_blocking(_executor, fn, *args, **kwargs):
            await asyncio.sleep(0)
            return fn(*args, **kwargs)

        async def classify(snap):
            return 'eligible' if self._uid(snap) in self.paid else 'not_paid'

        monkeypatch.setenv('CAP_HOLD_FLEET_SNAPSHOT_ENABLED', 'false')
        monkeypatch.setattr(redrive, 'run_blocking', run_blocking)
        monkeypatch.setattr(redrive, 'time', SimpleNamespace(monotonic=lambda: self.now))
        monkeypatch.setattr(redrive, 'CHOICES_EXAMINE_CEILING', examine)
        monkeypatch.setattr(redrive, '_classify', classify)
        monkeypatch.setattr(redrive, 'execution_admission_configured', lambda: True)
        monkeypatch.setattr(redrive, 'recovery_cohort_admits', lambda uid: True)
        monkeypatch.setattr(redrive.funded_processing, 'enabled', lambda uid: True)
        monkeypatch.setattr(redrive, 'account_deletion_blocks_user_work', lambda uid: False)
        monkeypatch.setattr(redrive.store, 'discover', lambda kind, **_: [])
        monkeypatch.setattr(redrive.store, 'choices_cursor', lambda: self.cursor)
        monkeypatch.setattr(redrive.store, 'set_choices_cursor', self._save)
        monkeypatch.setattr(redrive.store, 'page', self._page)
        monkeypatch.setattr(redrive.processing_backlog_worker, 'run', self._run)

    @staticmethod
    def _uid(snap):
        return snap.reference.path.split('/')[1]

    def _save(self, after):
        self.cursor = after
        self.cursors.append(after and after.split('/')[1])

    def _page(self, kind, *, after, limit):
        assert kind == 'choices'
        return [snap for snap in self.rows if after is None or snap.reference.path > after][:limit]

    async def _run(self, uid, **kwargs):
        try:
            return await self._checked_run(uid, **kwargs)
        except AssertionError as error:
            PROBLEMS.append(error)  # the sweep logs a worker error and goes on, so the fixture reports it
            raise

    async def _checked_run(self, uid, **kwargs):
        assert uid not in self.active, f'{uid} ran twice at the same time'
        assert kwargs['continuation'] is (uid in self.turns)  # only a first turn spends the cooldown
        assert kwargs['time_budget'] == self.budget - (self.now - 1000)
        self.active.add(uid)
        self.turns.append(uid)
        self.calls.append(kwargs)
        try:
            await asyncio.sleep(0)
            script = self.script.get(uid)
            return await script() if script else False
        finally:
            self.active.discard(uid)

    def first_turns(self):
        return list(dict.fromkeys(self.turns))


async def _until(predicate):
    """Yield to the other slots until they got there; bounded, so a barrier fails instead of hanging."""
    for _ in range(5000):
        if predicate():
            return True
        await asyncio.sleep(0)
    return False


async def test_freed_slots_go_to_the_next_owners_once_around_the_rotation(monkeypatch):
    uids = [f'u{index:02d}' for index in range(20)]
    monkeypatch.setenv('CAP_HOLD_REDRIVE_CHOICES_PAGE', '2')
    ring = Ring(monkeypatch, uids, paid=[uid for uid in uids if uid not in {'u03', 'u14'}], examine=5)
    ring.cursor = ring.rows[7].reference.path

    async def slow():
        assert await _until(lambda: len(ring.first_turns()) == 18 and len(ring.active) == 1)
        return False

    ring.script = {'u08': slow}
    assert (await redrive.sweep())['visited'] == 18
    # Rotation order from the stored cursor, wrapped, each paid owner exactly once.
    assert ring.turns == [uid for uid in uids[8:] + uids[:8] if uid in ring.paid]
    # The cursor never passes an owner who has not started, and it rests before the first one visited.
    assert ring.cursors[0] == 'u09' and ring.cursor == ring.rows[7].reference.path
    # After the last paid owner of a page it skips the free rows that end the page.
    assert 'u14' in ring.cursors and 'u13' not in ring.cursors


async def test_slots_a_thin_first_page_leaves_empty_are_filled_at_once(monkeypatch):
    ring = Ring(monkeypatch, ['a', 'b', 'c', 'd'], paid=['a', 'c', 'd'], examine=2)
    monkeypatch.setenv('CAP_HOLD_REDRIVE_CHOICES_PAGE', '2')
    reached = []

    async def slow():
        reached.append(await _until(lambda: {'c', 'd'} <= set(ring.turns)))
        return False

    ring.script = {'a': slow}
    await redrive.sweep()
    assert reached == [True] and ring.turns == ['a', 'c', 'd']


@pytest.mark.parametrize('leaving', [8, 12])
async def test_nobody_is_visited_twice_when_the_first_owners_have_left_the_queue(monkeypatch, leaving):
    uids = [f'u{index:02d}' for index in range(12)]
    ring = Ring(monkeypatch, uids)

    def finished(uid):
        async def script():
            ring.rows = [snap for snap in ring.rows if ring._uid(snap) != uid]
            return False

        return script

    ring.script = {uid: finished(uid) for uid in uids[:leaving]}
    assert (await redrive.sweep())['visited'] == 12
    assert len(ring.rows) == 12 - leaving and ring.turns == uids


async def test_budget_ends_the_sweep_and_the_next_one_starts_with_the_owner_not_reached(monkeypatch):
    uids = [f'u{index:02d}' for index in range(40)]
    monkeypatch.setenv('CAP_HOLD_REDRIVE_CHOICES_PAGE', '2')
    ring = Ring(monkeypatch, uids)

    def spend(seconds, more):
        async def script():
            ring.now += seconds
            return more

        return script

    ring.script = {**{uid: spend(40, False) for uid in uids}, 'u00': spend(1, True)}
    await redrive.sweep()
    assert 300 <= ring.now - 1000 <= 340  # at most the one turn that was already under way
    started = ring.first_turns()
    assert started == uids[: len(started)] and 5 < len(started) < 12
    ring.turns.clear()
    ring.script, ring.now = {}, 1000.0
    await redrive.sweep()
    assert ring.turns[0] == uids[len(started)]


async def test_one_owner_gets_at_most_a_hundred_turns_then_the_slot_moves_on(monkeypatch):
    monkeypatch.setenv('CAP_HOLD_REDRIVE_CHOICES_PAGE', '1')
    ring = Ring(monkeypatch, ['a', 'b'])

    async def endless():
        return True

    ring.script = {'a': endless}
    await redrive.sweep()
    assert ring.turns == ['a'] * 100 + ['b']


async def test_one_owners_error_never_stops_the_others(monkeypatch, caplog):
    ring = Ring(monkeypatch, ['broken', 'fast', 'unreadable'])

    async def broken():
        raise RuntimeError('synthetic')

    async def fast():
        assert await _until(lambda: 'broken' not in ring.active)
        return ring.turns.count('fast') < 5

    def deletion(uid):
        if uid == 'unreadable':
            raise RuntimeError('marker unavailable')
        return False

    monkeypatch.setattr(redrive, 'account_deletion_blocks_user_work', deletion)
    ring.script = {'broken': broken, 'fast': fast}
    assert (await redrive.sweep())['visited'] == 1
    assert ring.turns.count('fast') == 5 and ring.turns.count('broken') == 1 and 'unreadable' not in ring.turns
    assert caplog.text.count('outcome=worker_deferred') == 2


async def test_failed_refill_leaves_running_owners_alone(monkeypatch, caplog):
    monkeypatch.setenv('CAP_HOLD_REDRIVE_CHOICES_PAGE', '2')
    ring = Ring(monkeypatch, ['a', 'b', 'c', 'd'])
    read = ring._page

    def page(kind, *, after, limit):
        if ring.turns:
            raise TimeoutError('synthetic')
        return read(kind, after=after, limit=limit)

    async def slow():
        return ring.turns.count('a') < 5

    monkeypatch.setattr(redrive.store, 'page', page)
    ring.script = {'a': slow}
    assert (await redrive.sweep())['visited'] == 2
    assert ring.turns.count('a') == 5 and ring.cursor.startswith('users/b/')
    assert caplog.text.count('outcome=refill_deferred') == 1


async def test_owner_gates_are_rechecked_before_every_turn(monkeypatch):
    for name in ('deletion', 'cohort', 'funded'):
        ring = Ring(monkeypatch, ['a'])

        async def endless():
            return True

        ring.script = {'a': endless}
        blocked = lambda ring=ring: len(ring.turns) >= 3
        if name == 'deletion':
            monkeypatch.setattr(redrive, 'account_deletion_blocks_user_work', lambda uid: blocked())
        elif name == 'cohort':
            monkeypatch.setattr(redrive, 'recovery_cohort_admits', lambda uid: not blocked())
        else:
            monkeypatch.setattr(redrive.funded_processing, 'enabled', lambda uid: not blocked())
        await redrive.sweep()
        assert ring.turns == ['a'] * 3, name


async def test_off_switch_keeps_the_five_owner_one_item_rounds(monkeypatch):
    monkeypatch.setenv('CAP_HOLD_REDRIVE_PARALLEL_DRAIN_ENABLED', 'false')
    uids = [f'u{index}' for index in range(9)]
    ring = Ring(monkeypatch, uids)
    ring.budget = 900

    def turns(uid, count):
        async def script():
            return ring.turns.count(uid) < count

        return script

    ring.script = {uid: turns(uid, 3 if uid in {'u1', 'u3'} else 1) for uid in uids}
    assert (await redrive.sweep())['visited'] == 5
    # Rounds: everyone once, then only the owners with work left. Nobody takes a freed slot.
    assert ring.turns == uids[:5] + ['u1', 'u3'] * 2
    assert {call['max_items'] for call in ring.calls} == {1}
    assert ring.cursors == ['u4']


async def test_parallel_owners_keep_their_own_work_budget(monkeypatch):
    ring = Ring(monkeypatch, ['a', 'b'])
    clock = SimpleNamespace(now=0.0)
    monkeypatch.setattr(cap_work_budget, 'time', SimpleNamespace(monotonic=lambda: clock.now))
    inside, answers = set(), {}

    def scripted(uid, seconds):
        async def script():
            with cap_work_budget.visit(seconds):
                inside.add(uid)
                assert await _until(lambda: len(inside) == 2)
                clock.now = 50.0
                await asyncio.sleep(0)
                answers[uid] = cap_work_budget.exhausted()
            assert not cap_work_budget.exhausted()
            return False

        return script

    ring.script = {'a': scripted('a', 10), 'b': scripted('b', 900)}
    assert (await redrive.sweep())['visited'] == 2
    assert answers == {'a': True, 'b': False}


async def test_cancelled_sweep_cancels_every_running_owner(monkeypatch):
    ring = Ring(monkeypatch, ['a', 'b', 'c'])
    entered, cancelled = [], []

    def forever(uid):
        async def script():
            entered.append(uid)
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                cancelled.append(uid)
                raise

        return script

    ring.script = {uid: forever(uid) for uid in 'abc'}
    sweep = asyncio.create_task(redrive.sweep())
    assert await _until(lambda: len(entered) == 3)
    sweep.cancel()
    with pytest.raises(asyncio.CancelledError):
        await sweep
    assert sorted(cancelled) == ['a', 'b', 'c'] and not ring.active


@pytest.mark.parametrize('parallel, budget, turns', [('true', 300, 3), ('false', 900, 9)])
async def test_budget_stops_an_owner_who_still_has_work(monkeypatch, parallel, budget, turns):
    monkeypatch.setenv('CAP_HOLD_REDRIVE_PARALLEL_DRAIN_ENABLED', parallel)
    ring = Ring(monkeypatch, ['a'])
    ring.budget = budget

    async def endless():
        ring.now += 100
        return True

    ring.script = {'a': endless}
    await redrive.sweep()
    assert ring.turns == ['a'] * turns


@pytest.mark.parametrize('head', ['slow', 'failed'])
async def test_blocked_head_during_refill(monkeypatch, head):
    # Path order governs admission. A running owner must not serialize its peers.
    uids = ['u0', 'u1', 'u2', 'u3']
    monkeypatch.setenv('CAP_HOLD_REDRIVE_CHOICES_PAGE', '2')
    ring = Ring(monkeypatch, uids)
    read = ring._page

    async def blocked():
        if head == 'failed':
            raise RuntimeError('worker unavailable')
        assert await _until(lambda: ring.turns.count('u1') == 20)
        return False

    async def healthy():
        return head == 'slow' and ring.turns.count('u1') < 20

    def interrupted(kind, *, after, limit):
        if ring.turns:
            ring.now = 1300.0
        return read(kind, after=after, limit=limit)

    ring.script = {'u0': blocked, 'u1': healthy}
    monkeypatch.setattr(redrive.store, 'page', interrupted)
    await redrive.sweep()
    first = ring.first_turns()
    assert first == uids[:2]
    assert ring.turns.count('u0') == 1
    assert ring.turns.count('u1') == (20 if head == 'slow' else 1)
    assert ring.cursor == ring.rows[1].reference.path

    monkeypatch.setattr(redrive.store, 'page', read)
    ring.script, ring.now = {}, 1000.0
    ring.turns.clear()
    await redrive.sweep()
    assert_resume(uids, first, ring.turns)
    assert ring.turns == uids[2:] + uids[:2]
