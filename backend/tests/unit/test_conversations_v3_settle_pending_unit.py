"""A held older stretch also waits for the next file of its talk while that file is still being transcribed.

Production, 2026-12-01 (times UTC): newer speech from the phone landed 11:22:15. The phone then uploaded an older
talk as two abutting files: F1 (captured 10:40:16-10:42:15) landed 11:25:28; F2 (10:42:16-10:44:15) was uploaded
11:26:27 and appended to F1's recording when it landed at 11:30:32. The hold of #26771 ended at F1's landing plus the
lock delay, 11:30:28, 4 s before F2 landed, and the talk became two cards. F2's unit was committed at 11:30:30.737,
1.5 s before its speech was assigned to the recording. Synthetic rows only; T0 is 10:40:16.
"""

from copy import deepcopy

import pytest

from database import conversations_v3 as store
from utils.conversations.v3 import SiblingReads, outline, policy
from tests.unit.test_conversations_v3_claim_growth import strict, owners_import, path, UID  # noqa: F401
from tests.unit.test_conversations_v3_live_passes import (
    disable_live_title_unless_test_opts_in,  # noqa: F401
    planner_open,
    reconcile_at,
)
from tests.unit.test_conversations_v3_settle_older import (
    DEVICE,
    LOCK,
    as_documents,
    at,
    cards,
    configure_loader,
    put,
    synced,
    talk,
)

NEWER_LANDED = 2519  # 11:22:15
F1_LANDED = 2712  # 11:25:28
F2_ADMITTED = 2771  # 11:26:27
F1_DEADLINE = F1_LANDED + 300  # 11:30:28
F2_LANDED = F1_DEADLINE + 4  # 11:30:32
CAP = F1_LANDED + int(policy.SETTLE_PENDING_UNIT_CAP.total_seconds())


@pytest.fixture(autouse=True)
def settle_older_owners(monkeypatch):
    monkeypatch.setenv('CONVERSATIONS_V3_SETTLE_OLDER_OWNERS', '*')


def unit(state, capture_at, seconds=120, device=DEVICE, **updates):
    """A batch unit as the jobs collection stores it (metadata only)."""
    return {
        'state': state,
        'capture_at': at(capture_at).timestamp(),
        'duration_seconds': seconds,
        'projection_binding': {'client_device_id': device, 'source': 'omi', 'is_locked': False},
        **updates,
    }


class Units:
    """The owner's batch units, as ``_admitted_units`` queries them (state, owner, capture window, limit)."""

    def __init__(self, monkeypatch):
        self.rows, self.reads, self.limits = [], 0, []
        monkeypatch.setattr(store, '_admitted_units', self.read)

    def read(self, client, uid, left, right, *, limit, timeout):
        self.reads += 1
        self.limits.append(limit)
        states = {*store.PENDING_UNIT_STATES, 'committed'}
        found = [
            dict(r)
            for r in self.rows
            if r['state'] in states and isinstance(r['capture_at'], float) and left <= r['capture_at'] <= right
        ]
        return sorted(found, key=lambda r: r['capture_at'])[:limit]


def mark(recordings, now, budget=None):
    store._hold_for_pending_units(
        None, UID, recordings, budget=budget or SiblingReads(), now=at(now), silence_gap=LOCK, lock_delay=LOCK
    )
    return recordings


def replay(strict, monkeypatch, *, fixed, budget=None):
    async def run(seconds):
        def loader(uid, **kwargs):
            # Every row, as reconcile_at's default read: the real load reaches a placed card through its claims.
            rows = [(key[3], row) for key, row in strict.rows.items() if len(key) == 4 and key[2] == 'conversations']
            recordings = {rid: {**deepcopy(row), '_v3_revision': 1} for rid, row in rows if row.get('recording')}
            existing = {rid: {**deepcopy(row), '_v3_revision': 1} for rid, row in rows if row.get('v3_derived')}
            if fixed:
                mark(recordings, seconds)
            return recordings, existing, []

        assert await reconcile_at(strict, monkeypatch, at(seconds), loader=loader) == 'committed'

    return run


def append(strict, seconds, landed):
    """A file lands and sync appends it to F1's recording, as it did in production (its landing clock moves)."""
    grown = synced('f1', at(0), seconds, at(landed))
    strict.rows[path('f1')].update(
        {key: grown[key] for key in ('finished_at', 'transcript_segments', 'v3_pending', 'v3_pending_since')},
        v3_speech_landed_at=at(landed),
        sync_content_revision=strict.rows[path('f1')]['sync_content_revision'] + 1,
    )


async def older_talk_held(strict, monkeypatch, units, *, fixed=True):
    run = replay(strict, monkeypatch, fixed=fixed)
    put(strict, talk('live', at(2402), 90, at(NEWER_LANDED)))
    await run(NEWER_LANDED)
    units.rows = [unit('committed', 0, delivered_at=at(F1_LANDED).timestamp())]
    put(strict, synced('f1', at(0), 120, at(F1_LANDED)))
    await run(F1_LANDED)
    assert not cards(strict, 'f1')  # held as #26771 holds it
    units.rows.append(unit('ready', 120))  # F2 admitted 11:26:27, waiting for compute admission
    await run(F2_ADMITTED)
    return run


@pytest.mark.asyncio
@pytest.mark.parametrize('fixed', [False, True], ids=['current', 'fixed'])
async def test_the_next_file_landing_4_s_after_the_deadline_joins_the_talk(strict, monkeypatch, fixed):
    units = Units(monkeypatch)
    run = await older_talk_held(strict, monkeypatch, units, fixed=fixed)
    # Production: F2 committed at 11:30:30.737, its speech assigned to the recording at 11:30:32.262.
    units.rows[-1]['state'] = 'committed'
    await run(F1_DEADLINE)  # the settlement wake at F1's landing + lock delay, inside that gap
    if fixed:
        assert not cards(strict, 'f1')
        assert strict.rows[path('f1')][policy.SETTLE_UNTIL_FIELD] == at(F1_DEADLINE + 60)
        assert strict.rows[path('f1')][policy.SETTLE_CAP_FIELD] == at(CAP)
    append(strict, 240, F2_LANDED)
    units.rows[-1]['delivered_at'] = at(F2_LANDED + 4).timestamp()
    await run(F2_LANDED)
    await run(F1_DEADLINE + 60)
    await run(F2_LANDED + 300)
    found = cards(strict, 'f1')
    if not fixed:
        # Today's split: the first two minutes, then the next two, both from one recording.
        first, second = sorted(found, key=lambda c: c['started_at'])
        assert first['started_at'] == at(0) and first['finished_at'] <= at(120) <= second['started_at']
        return
    (card,) = found
    assert card['started_at'] == at(0) and card['finished_at'] > at(220) and not planner_open(card)
    row = strict.rows[path('f1')]
    assert [row[f] for f in (policy.SETTLE_UNTIL_FIELD, policy.SETTLE_CAP_FIELD, policy.SETTLE_RECHECK_FIELD)] == [
        None
    ] * 3


@pytest.mark.asyncio
async def test_a_lost_next_file_releases_the_talk_at_the_cap(strict, monkeypatch):
    units = Units(monkeypatch)
    run = await older_talk_held(strict, monkeypatch, units)  # F2 never lands
    for seconds in (F1_DEADLINE, F1_DEADLINE + 60, CAP - 61, CAP - 1):
        await run(seconds)
        assert not cards(strict, 'f1')
        assert at(seconds) < strict.rows[path('f1')][policy.SETTLE_UNTIL_FIELD] <= at(CAP)
    await run(CAP)
    (card,) = cards(strict, 'f1')
    assert card['started_at'] == at(0) and card['finished_at'] <= at(120)
    assert strict.rows[path('f1')][policy.SETTLE_UNTIL_FIELD] is None


@pytest.mark.asyncio
async def test_the_cap_stays_at_the_first_landing_when_later_files_append(strict, monkeypatch):
    # F2 lands on F1's recording (its landing clock moves to F2's), then F3 is admitted and never lands: the wait still
    # ends at F1's first landing + the cap, not 15 minutes after F2's landing.
    units = Units(monkeypatch)
    run = await older_talk_held(strict, monkeypatch, units)
    await run(F1_DEADLINE)
    append(strict, 240, F2_LANDED)
    units.rows[-1].update(state='committed', delivered_at=at(F2_LANDED).timestamp())
    await run(F2_LANDED)
    units.rows.append(unit('ready', 240))
    for seconds in (F2_LANDED + 300, CAP - 1):
        await run(seconds)
        assert not cards(strict, 'f1')
        assert strict.rows[path('f1')][policy.SETTLE_CAP_FIELD] == at(CAP)
    await run(CAP)
    (card,) = cards(strict, 'f1')
    assert card['started_at'] == at(0) and card['finished_at'] > at(220)


@pytest.mark.asyncio
@pytest.mark.parametrize('before_deadline', [False, True])
async def test_a_failed_lookup_restores_the_landing_deadline(strict, monkeypatch, before_deadline):
    # A stored next look never stands in for the stretch's deadline: once the lookup fails, the landing deadline
    # (F2's, after an append) decides, neither extended to the look nor shortened.
    units = Units(monkeypatch)
    run = await older_talk_held(strict, monkeypatch, units)
    await run(F1_DEADLINE)
    assert strict.rows[path('f1')][policy.SETTLE_RECHECK_FIELD] == at(F1_DEADLINE + 60)

    def fail(*args, **kwargs):
        raise RuntimeError('firestore unavailable')

    monkeypatch.setattr(store, '_admitted_units', fail)
    if before_deadline:
        append(strict, 240, F2_LANDED)
        await run(F2_LANDED)
        assert strict.rows[path('f1')][policy.SETTLE_UNTIL_FIELD] == at(F2_LANDED + 300)
        assert strict.rows[path('f1')][policy.SETTLE_RECHECK_FIELD] is None
        await run(F2_LANDED + 299)
        assert not cards(strict, 'f1')
        await run(F2_LANDED + 300)
    else:
        await run(F1_DEADLINE + 30)  # before the stored look: released on the landing deadline already passed
    (card,) = cards(strict, 'f1')
    assert card['started_at'] == at(0)


def held_f1(**updates):
    return synced('f1', at(0), 120, at(F1_LANDED), **{policy.SETTLE_UNTIL_FIELD: at(F1_DEADLINE), **updates})


@pytest.mark.parametrize(
    'pending, row, marked',
    [
        (unit('ready', 120), {}, True),
        (unit('leased', 120), {}, True),
        (unit('result_ready', 120), {}, True),
        (unit('committed', 120), {}, True),  # transcribed, speech not assigned yet
        (unit('committed', 120, delivered_at=1.0), {}, False),  # assigned
        (unit('committed', 120, recovery_state='failed_held'), {}, False),  # will never assign
        (unit('dead', 120), {}, False),
        (unit('ready', 120, device='ios_other'), {}, False),
        (unit('ready', 120 + 300), {}, False),  # a silence gap after the talk
        (unit('ready', -500), {}, False),  # a silence gap before it
        (unit('ready', 120, capture_time_trust='untrusted'), {}, False),  # receipt clock
        (unit('ready', 120), {'sync_clock_run': 'run-1'}, False),  # estimated-clock run
        ({**unit('ready', 120), 'projection_binding': {'client_device_id': DEVICE, 'source': 'phone'}}, {}, False),
        ({**unit('ready', 120), 'projection_binding': {'client_device_id': DEVICE, 'is_locked': True}}, {}, False),
        ({**unit('ready', 120), 'capture_at': 'x'}, {}, False),
        ({**unit('ready', 120), 'duration_seconds': True}, {}, False),
    ],
)
def test_only_a_compatible_adjacent_unassigned_unit_marks_the_held_stretch(monkeypatch, pending, row, marked):
    Units(monkeypatch).rows = [pending]
    recordings = mark({'f1': held_f1(**row)}, F1_DEADLINE)
    assert bool(recordings['f1'].get(outline.PENDING_UNIT)) is marked


def test_unrelated_units_cannot_hide_the_next_file_behind_the_page_limit(monkeypatch):
    units = Units(monkeypatch)
    # 40 finished units of other talks earlier in the day, then F2: only the capture window around F1 is read.
    units.rows = [unit('committed', -7200 + 120 * i, delivered_at=1.0) for i in range(40)] + [unit('ready', 120)]
    recordings = mark({'f1': held_f1()}, F1_DEADLINE)
    assert recordings['f1'].get(outline.PENDING_UNIT) is True


def test_one_allowance_bounds_every_load_attempt_of_a_pass(monkeypatch):
    units = Units(monkeypatch)
    budget = SiblingReads()
    for _ in range(5):  # the load ladder's retries in one pass
        mark({'f1': held_f1()}, F1_DEADLINE, budget)
    assert sum(units.limits) <= SiblingReads().left + 4 * store.PENDING_UNIT_PAGE
    assert budget.left >= 0
    spent = SiblingReads(left=0)
    reads = units.reads
    mark({'f1': held_f1()}, F1_DEADLINE, spent)
    assert units.reads == reads


def test_a_page_without_a_held_stretch_reads_no_units(monkeypatch):
    units = Units(monkeypatch)
    mark({'live': talk('live', at(2402), 90, at(NEWER_LANDED))}, NEWER_LANDED)
    assert units.reads == 0


def test_a_failed_lookup_marks_nothing_and_ends_lookups_for_the_pass(monkeypatch):
    def fail(*args, **kwargs):
        raise RuntimeError('firestore unavailable')

    monkeypatch.setattr(store, '_admitted_units', fail)
    budget = SiblingReads()
    recordings = mark({'f1': held_f1()}, F1_DEADLINE, budget)
    assert outline.PENDING_UNIT not in recordings['f1'] and budget.failed and budget.left == 0


def test_the_stretch_waits_for_the_unit_only_past_its_deadline_and_before_the_cap():
    newer = talk('live', at(2402), 90, at(NEWER_LANDED))

    def plan(now, **updates):
        f1 = held_f1(**{outline.PENDING_UNIT: True, **updates})
        groups = outline.stretches([f1, newer], at(now), lock_delay=LOCK, settle_on_landing=True, settle_older=True)
        return len(groups), f1.get(outline.SETTLE_UNTIL), f1.get(outline.SETTLE_RECHECK), f1.get(outline.SETTLE_CAP)

    assert plan(F1_DEADLINE - 10) == (1, at(F1_DEADLINE), None, at(CAP))  # its landing deadline holds it
    assert plan(F1_DEADLINE) == (1, at(F1_DEADLINE + 60), at(F1_DEADLINE + 60), at(CAP))
    assert plan(CAP - 30) == (1, at(CAP), at(CAP), at(CAP))
    assert plan(CAP) == (2, None, None, None)
    # A stored cap is kept, whatever the landing clock says now.
    assert plan(F1_DEADLINE, **{policy.SETTLE_CAP_FIELD: at(F1_DEADLINE + 30)})[1] == at(F1_DEADLINE + 30)
    # Not a live builder pass, or not settling on landing: main's plan.
    f1 = held_f1(**{outline.PENDING_UNIT: True})
    assert len(outline.stretches([f1, newer], at(F1_DEADLINE), lock_delay=LOCK, settle_on_landing=True)) == 2


def load_held(monkeypatch, now=F1_DEADLINE):
    from tests.unit.test_conversations_v3_review import MemoryQuery

    configure_loader(monkeypatch)

    class Clock(store.datetime):
        @classmethod
        def now(cls, tz=None):
            return at(now)

    monkeypatch.setattr(store, 'datetime', Clock)
    rows = [held_f1(), talk('live', at(2402), 90, at(NEWER_LANDED))]
    return store.load(UID, firestore_client=MemoryQuery(as_documents(rows)))[0]


@pytest.mark.parametrize('owners, landing', [('', None), ('*', 'off')])
def test_an_unlisted_owner_or_the_kill_switch_reads_no_units(monkeypatch, owners, landing):
    monkeypatch.setenv('CONVERSATIONS_V3_SETTLE_OLDER_OWNERS', owners)
    if landing:
        monkeypatch.setenv('CONVERSATIONS_V3_SETTLE_ON_LANDING', landing)
    units = Units(monkeypatch)
    units.rows = [unit('ready', 120)]
    recordings = load_held(monkeypatch)
    assert units.reads == 0
    assert all(outline.PENDING_UNIT not in row for row in recordings.values())


@pytest.mark.parametrize(
    'f2, marked',
    [
        (unit('committed', 120), True),  # committed, projection pending: speech not on the recording yet
        (unit('committed', 120, delivered_at=at(F2_LANDED).timestamp()), False),
    ],
)
def test_the_builder_load_keeps_holding_through_speech_assignment(monkeypatch, f2, marked):
    units = Units(monkeypatch)
    units.rows = [unit('committed', 0, delivered_at=at(F1_LANDED).timestamp()), f2]
    recordings = load_held(monkeypatch)
    assert units.reads == 1
    assert bool(recordings['f1'].get(outline.PENDING_UNIT)) is marked


@pytest.mark.asyncio
async def test_a_pending_unit_hold_wakes_the_builder_at_its_next_look(monkeypatch):
    from utils.conversations.v3 import service

    woken = []

    async def blocking(pool, fn, *args, **kwargs):
        if fn is service.enqueue:
            woken.append(kwargs)

    monkeypatch.setattr(service, 'run_blocking', blocking)
    monkeypatch.setattr(service, 'live_title_enabled', lambda: False)
    now = at(F1_DEADLINE)
    newer = talk('live', at(2402), 90, at(NEWER_LANDED))
    f1 = held_f1(**{outline.PENDING_UNIT: True})
    outline.stretches([f1, newer], now, lock_delay=LOCK, settle_on_landing=True, settle_older=True)
    await service._after_projection(
        UID, 'builder', 'token', [], {'f1': f1}, [], {}, derive=False, on_open=False, moved=set(),
        custom_timing=False, silence_gap=LOCK, lock_delay=LOCK, now=now,
    )  # fmt: skip
    assert woken == [{'at': now + policy.SETTLE_PENDING_UNIT_RECHECK, 'settlement': True}]
