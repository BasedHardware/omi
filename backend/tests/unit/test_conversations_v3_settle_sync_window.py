"""A held older device-sync stretch waits a sync window after its latest landing, so a slow next file still joins it.

Production, 2026-12-01 (times UTC): newer speech from the phone landed 11:22:15. The phone then uploaded an older
talk as two abutting files. F1 (captured 10:40:16-10:42:15) landed 11:25:28. F2 (10:42:16-10:44:15) waited about
4 minutes for batch transcription and landed on F1's recording at 11:30:32, 5 min 4 s after F1. #26771's hold ended
at F1's landing plus the 5-minute lock delay, 4 s before F2 landed, and the talk became two cards. Synthetic rows
only; T0 is 10:40:16.
"""

from copy import deepcopy
from datetime import timedelta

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
WINDOW = int(policy.SETTLE_OLDER_SYNC_WINDOW.total_seconds())
CAP = F1_LANDED + int(policy.SETTLE_OLDER_SYNC_CAP.total_seconds())


@pytest.fixture(autouse=True)
def settle_older_owners(monkeypatch):
    monkeypatch.setenv('CONVERSATIONS_V3_SETTLE_OLDER_OWNERS', '*')


def test_the_window_is_ten_minutes_and_the_cap_twenty():
    assert (policy.SETTLE_OLDER_SYNC_WINDOW, policy.SETTLE_OLDER_SYNC_CAP) == (
        timedelta(minutes=10),
        timedelta(minutes=20),
    )


async def run(strict, monkeypatch, seconds):
    assert await reconcile_at(strict, monkeypatch, at(seconds)) == 'committed'


def append(strict, seconds, landed):
    """A file lands and sync appends it to F1's recording, as it did in production: its landing clock moves, its first
    arrival stays."""
    grown = synced('f1', at(0), seconds, at(landed))
    row = strict.rows[path('f1')]
    row.update(
        {key: grown[key] for key in ('finished_at', 'transcript_segments', 'v3_pending', 'v3_pending_since')},
        v3_speech_landed_at=at(landed),
        sync_content_revision=row['sync_content_revision'] + 1,
    )


async def older_talk(strict, monkeypatch):
    put(strict, talk('live', at(2402), 90, at(NEWER_LANDED)))
    await run(strict, monkeypatch, NEWER_LANDED)
    put(strict, synced('f1', at(0), 120, at(F1_LANDED), arrival_at=at(F1_LANDED)))
    await run(strict, monkeypatch, F1_LANDED)
    assert not cards(strict, 'f1')


@pytest.mark.asyncio
@pytest.mark.parametrize('window', ['lock_delay', 'sync_window'])
async def test_the_next_file_landing_5_min_4_s_later_joins_the_talk(strict, monkeypatch, window):
    if window == 'lock_delay':  # #26771 as it serves today: the hold ends at F1's landing + the lock delay
        monkeypatch.setattr(policy, 'SETTLE_OLDER_SYNC_WINDOW', LOCK)
    await older_talk(strict, monkeypatch)
    await run(strict, monkeypatch, F1_LANDED + 300)  # the settlement wake at F1's landing + 5 min
    f2_landed = F1_LANDED + 304
    append(strict, 240, f2_landed)
    await run(strict, monkeypatch, f2_landed)
    await run(strict, monkeypatch, f2_landed + WINDOW)
    found = cards(strict, 'f1')
    if window == 'lock_delay':
        first, second = sorted(found, key=lambda c: c['started_at'])
        assert first['started_at'] == at(0) and first['finished_at'] <= at(120) <= second['started_at']
        return
    (card,) = found
    assert card['started_at'] == at(0) and card['finished_at'] > at(220) and not planner_open(card)
    assert strict.rows[path('f1')][policy.SETTLE_UNTIL_FIELD] is None


@pytest.mark.asyncio
async def test_a_file_landing_after_the_window_is_a_second_card(strict, monkeypatch):
    # The documented limit: a next file that takes longer than the window to land starts a card of its own.
    await older_talk(strict, monkeypatch)
    assert strict.rows[path('f1')][policy.SETTLE_UNTIL_FIELD] == at(F1_LANDED + WINDOW)
    await run(strict, monkeypatch, F1_LANDED + WINDOW - 1)
    assert not cards(strict, 'f1')
    await run(strict, monkeypatch, F1_LANDED + WINDOW)
    (first,) = cards(strict, 'f1')
    late = F1_LANDED + 660
    append(strict, 240, late)
    await run(strict, monkeypatch, late)
    await run(strict, monkeypatch, late + WINDOW)
    first, second = sorted(cards(strict, 'f1'), key=lambda c: c['started_at'])
    assert first['finished_at'] <= at(120) <= second['started_at']


@pytest.mark.asyncio
async def test_a_landing_inside_the_window_restarts_it(strict, monkeypatch):
    await older_talk(strict, monkeypatch)
    f2_landed = F1_LANDED + 540  # 9 minutes later
    append(strict, 240, f2_landed)
    await run(strict, monkeypatch, f2_landed)
    assert strict.rows[path('f1')][policy.SETTLE_UNTIL_FIELD] == at(f2_landed + WINDOW)
    await run(strict, monkeypatch, F1_LANDED + WINDOW)  # F1's own window has passed: still held
    assert not cards(strict, 'f1')
    await run(strict, monkeypatch, f2_landed + WINDOW)
    (card,) = cards(strict, 'f1')
    assert card['started_at'] == at(0) and card['finished_at'] > at(220)


@pytest.mark.asyncio
async def test_the_cap_releases_a_talk_whose_files_keep_landing(strict, monkeypatch):
    # Files every 9 minutes would restart the window forever: the cap, 20 minutes after F1's first arrival, plans it.
    await older_talk(strict, monkeypatch)
    for index, landed in enumerate((F1_LANDED + 540, F1_LANDED + 1080), start=2):
        append(strict, 120 * index, landed)
        await run(strict, monkeypatch, landed)
        assert strict.rows[path('f1')][policy.SETTLE_UNTIL_FIELD] == at(min(landed + WINDOW, CAP))
    await run(strict, monkeypatch, CAP - 1)
    assert not cards(strict, 'f1')
    await run(strict, monkeypatch, CAP)
    (card,) = cards(strict, 'f1')
    assert card['started_at'] == at(0) and card['finished_at'] > at(340)


def test_the_cap_counts_from_the_first_arrival_when_a_file_appended_before_the_first_pass():
    # F2 appended to F1's recording 2 minutes after F1 arrived, before any builder pass: its landing clock is F2's,
    # its first arrival F1's.
    end = at(240)
    row = synced('f1', at(0), 240, at(F1_LANDED + 120), arrival_at=at(F1_LANDED))
    assert outline.settle_older_deadline([row], end) == at(F1_LANDED + 120 + WINDOW)
    row['v3_speech_landed_at'] = at(F1_LANDED + 900)
    assert outline.settle_older_deadline([row], end) == at(CAP)


def test_the_loader_and_the_plan_use_one_deadline():
    newer = talk('live', at(2402), 90, at(NEWER_LANDED))
    f1 = synced('f1', at(0), 120, at(F1_LANDED), arrival_at=at(F1_LANDED))
    due = outline.settle_older_deadline([f1], at(120))
    for now, held in ((due - timedelta(seconds=1), True), (due, False)):
        row = deepcopy(f1)
        (cluster,) = store._held_sync_clusters({'f1': row}, now, LOCK, LOCK) or [None]
        assert (cluster is not None) is held
        groups = outline.stretches([row, newer], now, lock_delay=LOCK, settle_on_landing=True, settle_older=True)
        assert (len(groups) == 1) is held


@pytest.mark.asyncio
@pytest.mark.parametrize('owners, landing', [('', None), ('*', 'off')])
async def test_an_unlisted_owner_or_the_kill_switch_keeps_mains_plan(strict, monkeypatch, owners, landing):
    monkeypatch.setenv('CONVERSATIONS_V3_SETTLE_OLDER_OWNERS', owners)
    if landing:
        monkeypatch.setenv('CONVERSATIONS_V3_SETTLE_ON_LANDING', landing)
    put(strict, talk('live', at(2402), 90, at(NEWER_LANDED)))
    await run(strict, monkeypatch, NEWER_LANDED)
    put(strict, synced('f1', at(0), 120, at(F1_LANDED), arrival_at=at(F1_LANDED)))
    await run(strict, monkeypatch, F1_LANDED)
    (card,) = cards(strict, 'f1')  # main: the older stretch is planned on arrival
    assert card['started_at'] == at(0)
    assert strict.rows[path('f1')].get(policy.SETTLE_UNTIL_FIELD) is None


@pytest.mark.parametrize('owners', ['', '*'])
def test_the_window_adds_no_firestore_reads(monkeypatch, owners):
    from tests.unit.test_conversations_v3_review import MemoryQuery

    monkeypatch.setenv('CONVERSATIONS_V3_SETTLE_OLDER_OWNERS', owners)
    configure_loader(monkeypatch)
    rows = [
        synced('f1', at(0), 120, at(F1_LANDED), arrival_at=at(F1_LANDED)),
        talk('live', at(2402), 90, at(NEWER_LANDED)),
    ]
    calls = []
    store.load(UID, firestore_client=MemoryQuery(as_documents(rows), calls=calls))
    baseline = []
    monkeypatch.setenv('CONVERSATIONS_V3_SETTLE_OLDER_OWNERS', '')
    store.load(UID, firestore_client=MemoryQuery(as_documents(rows), calls=baseline))
    assert calls == baseline


MINUTE = 60


def test_a_deadline_stored_before_a_join_never_outlasts_the_joined_stretchs_cap():
    # B landed at minute 18 and stored its own deadline (minute 28). A, first arrived at minute 0 and appended to at
    # minute 19, joins it: the joined stretch's cap, minute 20 from A's first arrival, plans both.
    newer = talk('live', at(2402), 90, at(NEWER_LANDED))
    base = F1_LANDED

    def rows():
        a = synced('a', at(0), 120, at(base + 19 * MINUTE), arrival_at=at(base))
        b = synced(
            'b', at(121), 120, at(base + 18 * MINUTE), arrival_at=at(base + 18 * MINUTE),
            **{policy.SETTLE_UNTIL_FIELD: at(base + 28 * MINUTE)},
        )  # fmt: skip
        return a, b

    a, b = rows()
    groups = outline.stretches([a, b, newer], at(base + 20 * MINUTE - 1), lock_delay=LOCK, settle_on_landing=True,
                               settle_older=True)  # fmt: skip
    assert len(groups) == 1 and a[outline.SETTLE_UNTIL] == b[outline.SETTLE_UNTIL] == at(base + 20 * MINUTE)
    a, b = rows()
    groups = outline.stretches([a, b, newer], at(base + 20 * MINUTE), lock_delay=LOCK, settle_on_landing=True,
                               settle_older=True)  # fmt: skip
    assert {'a', 'b'} <= set().union(*(outline.group_rids(g) for g in groups))
    assert outline.SETTLE_UNTIL not in a and outline.SETTLE_UNTIL not in b


@pytest.mark.asyncio
async def test_an_off_page_sibling_wait_ends_at_the_cap_and_never_wakes_after_it(monkeypatch):
    from tests.unit.test_conversations_v3_review import MemoryQuery
    from utils.conversations.v3 import preview_wakes, service

    # A saturated page: F2 on it, F1 past the page boundary. F2 arrived at 5461 s (cap 6661 s); the sibling wait
    # (deadline + 15 minutes) used to hold it until 7861 s and retry a minute past the cap.
    configure_loader(monkeypatch)
    prefix = f'/users/{UID}/conversations/'
    docs = {
        prefix + 'f2': synced(
            'f2', at(121), 120, at(5461), arrival_at=at(5461), v3_pending_since=at(6061),
            **{policy.SETTLE_UNTIL_FIELD: at(6061)},
        ),
        prefix + 'z-f1': synced(
            'z-f1', at(0), 120, at(5270), arrival_at=at(5270), v3_pending_since=at(6061),
            **{policy.SETTLE_UNTIL_FIELD: at(6061)},
        ),
    }  # fmt: skip
    cap = at(5461 + 20 * MINUTE)

    def plan(now):
        recordings, _, _ = store.load(UID, pending_limit=1, firestore_client=MemoryQuery(docs))
        assert 'z-f1' not in recordings and recordings['f2'][outline.UNLOADED_PENDING_SIBLING] is True
        groups = outline.stretches(list(recordings.values()), now, lock_delay=LOCK, settle_on_landing=True,
                                   settle_older=True)  # fmt: skip
        return recordings, groups

    now = cap - timedelta(seconds=30)
    recordings, groups = plan(now)
    assert not groups and recordings['f2'][outline.SETTLE_CAP] == cap
    assert preview_wakes([], recordings, now=now)['f2'] <= cap
    woken = []

    async def blocking(pool, fn, *args, **kwargs):
        if fn is service.enqueue:
            woken.append(kwargs['at'])

    monkeypatch.setattr(service, 'run_blocking', blocking)
    monkeypatch.setattr(service, 'live_title_enabled', lambda: False)
    await service._after_projection(
        UID, 'builder', 'token', [], recordings, [], {}, derive=False, on_open=False, moved=set(),
        custom_timing=False, silence_gap=LOCK, lock_delay=LOCK, now=now,
    )  # fmt: skip
    assert woken == [cap]
    _, groups = plan(cap)
    assert [outline.group_rids(g) for g in groups] == [{'f2'}]
