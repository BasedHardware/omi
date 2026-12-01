"""A held older stretch also waits for the next file of its talk while that file is still being transcribed.

Production, 2026-12-01 (times UTC): newer speech from the phone landed 11:22:15. The phone then uploaded an older
talk as two abutting files: F1 (captured 10:40:16-10:42:15) landed 11:25:28; F2 (10:42:16-10:44:15) was uploaded
11:26:27 and appended to F1's recording when it landed at 11:30:32. The hold of #26771 ended at F1's landing plus the
lock delay, 11:30:28, 4 s before F2 landed, and the talk became two cards. Synthetic rows only; T0 is 10:40:16.
"""

from copy import deepcopy

import pytest

from database import conversations_v3 as store
from utils.conversations.v3 import outline, policy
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


def unit(state, capture_at, seconds=120, device=DEVICE):
    """A batch unit as the jobs collection stores it (metadata only)."""
    return {
        'state': state,
        'capture_at': at(capture_at).timestamp(),
        'duration_seconds': seconds,
        'projection_binding': {'client_device_id': device},
    }


class Units:
    """The owner's admitted batch units, as ``_admitted_units`` reads them."""

    def __init__(self, monkeypatch):
        self.rows, self.reads = [], 0
        monkeypatch.setattr(store, '_admitted_units', self.read)

    def read(self, client, uid, since):
        self.reads += 1
        return [dict(row) for row in self.rows]


def replay(strict, monkeypatch, *, fixed):
    async def run(seconds):
        def loader(uid, **kwargs):
            # Every row, as reconcile_at's default read: the real load reaches a placed card through its claims.
            rows = [(key[3], row) for key, row in strict.rows.items() if len(key) == 4 and key[2] == 'conversations']
            recordings = {rid: {**deepcopy(row), '_v3_revision': 1} for rid, row in rows if row.get('recording')}
            existing = {rid: {**deepcopy(row), '_v3_revision': 1} for rid, row in rows if row.get('v3_derived')}
            cache = []
            if fixed:
                store._hold_for_pending_units(
                    strict, uid, recordings, now=at(seconds), silence_gap=LOCK, lock_delay=LOCK
                )
            return recordings, existing, cache

        assert await reconcile_at(strict, monkeypatch, at(seconds), loader=loader) == 'committed'

    return run


def land_f2(strict):
    """F2 lands and is appended to F1's recording, as sync appended it in production."""
    grown = synced('f1', at(0), 240, at(F2_LANDED), sync_content_revision=2)
    strict.rows[path('f1')].update(
        {key: grown[key] for key in ('finished_at', 'transcript_segments', 'v3_pending', 'v3_pending_since')},
        v3_speech_landed_at=at(F2_LANDED),
        sync_content_revision=2,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize('fixed', [False, True], ids=['current', 'fixed'])
async def test_the_next_file_landing_4_s_after_the_deadline_joins_the_talk(strict, monkeypatch, fixed):
    units = Units(monkeypatch)
    run = replay(strict, monkeypatch, fixed=fixed)
    put(strict, talk('live', at(2402), 90, at(NEWER_LANDED)))
    await run(NEWER_LANDED)
    units.rows = [unit('committed', 0)]
    put(strict, synced('f1', at(0), 120, at(F1_LANDED)))
    await run(F1_LANDED)
    assert not cards(strict, 'f1')  # held as #26771 holds it
    units.rows.append(unit('ready', 120))  # F2 admitted 11:26:27, waiting for transcription
    await run(F2_ADMITTED)
    await run(F1_DEADLINE)  # the settlement wake at F1's landing + lock delay
    if fixed:
        assert not cards(strict, 'f1')
        assert (
            strict.rows[path('f1')][policy.SETTLE_UNTIL_FIELD] == at(F1_DEADLINE) + policy.SETTLE_PENDING_UNIT_RECHECK
        )
    units.rows[-1]['state'] = 'committed'
    land_f2(strict)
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
    assert units.reads > 0


@pytest.mark.asyncio
async def test_a_lost_next_file_releases_the_talk_at_the_cap(strict, monkeypatch):
    units = Units(monkeypatch)
    run = replay(strict, monkeypatch, fixed=True)
    put(strict, talk('live', at(2402), 90, at(NEWER_LANDED)))
    await run(NEWER_LANDED)
    put(strict, synced('f1', at(0), 120, at(F1_LANDED)))
    units.rows = [unit('committed', 0), unit('ready', 120)]  # F2 never lands
    await run(F1_LANDED)
    for seconds in (F1_DEADLINE, F1_DEADLINE + 60, CAP - 61, CAP - 1):
        await run(seconds)
        assert not cards(strict, 'f1')
        due = strict.rows[path('f1')][policy.SETTLE_UNTIL_FIELD]
        assert at(seconds) < due <= at(CAP)
    await run(CAP)
    (card,) = cards(strict, 'f1')
    assert card['started_at'] == at(0) and card['finished_at'] <= at(120)
    assert strict.rows[path('f1')][policy.SETTLE_UNTIL_FIELD] is None


def held_f1(**updates):
    return synced('f1', at(0), 120, at(F1_LANDED), **{policy.SETTLE_UNTIL_FIELD: at(F1_DEADLINE), **updates})


@pytest.mark.parametrize(
    'pending, marked',
    [
        (unit('ready', 120), True),
        (unit('leased', 120), True),
        (unit('result_ready', 120), True),
        (unit('committed', 120), False),  # landed
        (unit('dead', 120), False),
        (unit('ready', 120, device='ios_other'), False),  # another device
        (unit('ready', 120 + 300), False),  # a silence gap after the talk
        (unit('ready', -500), False),  # a silence gap before it
        ({**unit('ready', 120), 'capture_at': 'x'}, False),  # unreadable
        ({**unit('ready', 120), 'duration_seconds': True}, False),
    ],
)
def test_only_an_adjacent_unlanded_unit_of_that_device_marks_the_held_stretch(monkeypatch, pending, marked):
    units = Units(monkeypatch)
    units.rows = [pending]
    recordings = {'f1': held_f1()}
    store._hold_for_pending_units(None, UID, recordings, now=at(F1_DEADLINE), silence_gap=LOCK, lock_delay=LOCK)
    assert bool(recordings['f1'].get(outline.PENDING_UNIT)) is marked


def test_a_page_without_a_held_stretch_reads_no_units(monkeypatch):
    units = Units(monkeypatch)
    recordings = {'live': talk('live', at(2402), 90, at(NEWER_LANDED))}
    store._hold_for_pending_units(None, UID, recordings, now=at(NEWER_LANDED), silence_gap=LOCK, lock_delay=LOCK)
    assert units.reads == 0


def test_a_failed_lookup_marks_nothing(monkeypatch):
    def fail(*args):
        raise RuntimeError('firestore unavailable')

    monkeypatch.setattr(store, '_admitted_units', fail)
    recordings = {'f1': held_f1()}
    store._hold_for_pending_units(None, UID, recordings, now=at(F1_DEADLINE), silence_gap=LOCK, lock_delay=LOCK)
    assert outline.PENDING_UNIT not in recordings['f1']


def test_the_stretch_waits_for_the_unit_only_past_its_deadline_and_before_the_cap():
    newer = talk('live', at(2402), 90, at(NEWER_LANDED))

    def plan(now):
        f1 = held_f1(**{outline.PENDING_UNIT: True})
        groups = outline.stretches([f1, newer], at(now), lock_delay=LOCK, settle_on_landing=True, settle_older=True)
        return groups, f1.get(outline.SETTLE_UNTIL)

    assert plan(F1_DEADLINE - 10) == (plan(F1_DEADLINE - 10)[0], at(F1_DEADLINE))  # the landing deadline holds it
    groups, due = plan(F1_DEADLINE)
    assert len(groups) == 1 and due == at(F1_DEADLINE + 60)
    groups, due = plan(CAP - 30)
    assert len(groups) == 1 and due == at(CAP)
    groups, due = plan(CAP)
    assert len(groups) == 2 and due is None
    # Not a live builder pass (derive, on-open), or not settling on landing: main's plan.
    f1 = held_f1(**{outline.PENDING_UNIT: True})
    assert len(outline.stretches([f1, newer], at(F1_DEADLINE), lock_delay=LOCK, settle_on_landing=True)) == 2


@pytest.mark.parametrize('owners, landing', [('', None), ('*', 'off')])
def test_an_unlisted_owner_or_the_kill_switch_reads_no_units(monkeypatch, owners, landing):
    from tests.unit.test_conversations_v3_review import MemoryQuery

    monkeypatch.setenv('CONVERSATIONS_V3_SETTLE_OLDER_OWNERS', owners)
    if landing:
        monkeypatch.setenv('CONVERSATIONS_V3_SETTLE_ON_LANDING', landing)
    units = Units(monkeypatch)
    units.rows = [unit('ready', 120)]
    configure_loader(monkeypatch)
    rows = [held_f1(), talk('live', at(2402), 90, at(NEWER_LANDED))]
    recordings = store.load(UID, firestore_client=MemoryQuery(as_documents(rows)))[0]
    assert units.reads == 0
    assert all(outline.PENDING_UNIT not in row for row in recordings.values())


def test_a_listed_owners_builder_load_marks_the_held_stretch(monkeypatch):
    from tests.unit.test_conversations_v3_review import MemoryQuery

    units = Units(monkeypatch)
    units.rows = [unit('ready', 120)]
    configure_loader(monkeypatch)
    rows = [held_f1(), talk('live', at(2402), 90, at(NEWER_LANDED))]

    class Clock(store.datetime):
        @classmethod
        def now(cls, tz=None):
            return at(F1_DEADLINE)

    monkeypatch.setattr(store, 'datetime', Clock)
    recordings = store.load(UID, firestore_client=MemoryQuery(as_documents(rows)))[0]
    assert units.reads == 1
    assert recordings['f1'].get(outline.PENDING_UNIT) is True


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
