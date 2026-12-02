"""A held older device-sync stretch waits a 10-minute window after its latest landing, so a slow next file joins it.

Production, 2026-12-01 (times UTC): newer speech from the phone landed 11:22:15. The phone then uploaded an older
talk as two abutting files. F1 (captured 10:40:16-10:42:15) landed 11:25:28. F2 (10:42:16-10:44:15) waited about
4 minutes for batch transcription and landed on F1's recording at 11:30:32, 5 min 4 s after F1. #26771's hold ended
at F1's landing plus the 5-minute lock delay, 4 s before F2 landed, and the talk became two cards.

The window only moves when a held stretch is planned, never its boundaries. The ~10 s cards seen after #26927 came
from ``planner.preserve_finished_windows`` cutting a late file at every line of a concurrent finished card (fixed in
#26965); the last test replays that case with the window on. Synthetic rows only; T0 is 10:40:16.
"""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from database import conversations_v3 as store
from utils.conversations.v3 import outline, policy, service
from tests.unit.test_conversations_v3_claim_growth import strict, owners_import, path, UID  # noqa: F401
from tests.unit.test_conversations_v3_live_passes import (
    derived,
    disable_live_title_unless_test_opts_in,  # noqa: F401
    planner_open,
    reconcile_at,
)
from tests.unit.test_conversations_v3_settle_older import (
    LOCK,
    OTHER_DEVICE,
    as_documents,
    at,
    cards,
    configure_loader,
    put,
    sibling_query,
    synced,
    talk,
)

NEWER_LANDED = 2519  # 11:22:15
F1_LANDED = 2712  # 11:25:28
WINDOW = int(policy.SETTLE_OLDER_SYNC_WINDOW.total_seconds())


@pytest.fixture(autouse=True)
def settle_older_owners(monkeypatch):
    monkeypatch.setenv('CONVERSATIONS_V3_SETTLE_OLDER_OWNERS', '*')


def test_the_window_is_ten_minutes_and_never_shorter_than_the_lock_delay():
    assert policy.SETTLE_OLDER_SYNC_WINDOW == timedelta(minutes=10)
    assert policy.settle_older_wait(LOCK) == timedelta(minutes=10)
    assert policy.settle_older_wait(timedelta(minutes=30)) == timedelta(minutes=30)


async def run(strict, monkeypatch, seconds):
    assert await reconcile_at(strict, monkeypatch, at(seconds)) == 'committed'


def append(strict, seconds, landed):
    """A file lands and sync appends it to F1's recording, as it did in production: its landing clock moves."""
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
    put(strict, synced('f1', at(0), 120, at(F1_LANDED)))
    await run(strict, monkeypatch, F1_LANDED)


@pytest.mark.asyncio
@pytest.mark.parametrize('window', ['lock_delay', 'sync_window'])
async def test_the_next_file_landing_5_min_4_s_later_joins_the_talk(strict, monkeypatch, window):
    if window == 'lock_delay':  # #26771 as it serves today: the hold ends at F1's landing + the lock delay
        monkeypatch.setattr(policy, 'SETTLE_OLDER_SYNC_WINDOW', LOCK)
    await older_talk(strict, monkeypatch)
    assert not cards(strict, 'f1')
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
async def test_a_file_landing_during_the_pass_is_not_released_on_the_deadline_it_moved(strict, monkeypatch):
    # A pass starts 2 s before F1's deadline and reads F1. F2 then lands on F1's recording 1 s before the deadline, and
    # the pass plans once the deadline has passed. A plan clock taken after the read released the F1 it had read, and
    # the talk became two cards (0-118 s, 120-238 s). The settlement decision reads the clock taken before the read.
    await older_talk(strict, monkeypatch)
    deadline = F1_LANDED + WINDOW
    assert strict.rows[path('f1')][policy.SETTLE_UNTIL_FIELD] == at(deadline)

    class Later(datetime):
        @classmethod
        def now(cls, tz=None):
            return at(deadline)

    def loader(uid, **kwargs):
        rows = {p[3]: {**deepcopy(r), '_v3_revision': 1} for p, r in strict.rows.items() if len(p) == 4}
        recordings = {rid: {**r, '_v3_fence': store.source_fence(r)} for rid, r in rows.items() if r.get('recording')}
        existing = {rid: r for rid, r in rows.items() if r.get('v3_derived')}
        append(strict, 240, deadline - 1)
        strict.rows[path('f1')]['_test_revision'] = 2
        monkeypatch.setattr(service, 'datetime', Later)
        monkeypatch.setattr(store, 'datetime', Later)
        return recordings, existing, []

    await reconcile_at(strict, monkeypatch, at(deadline - 2), loader=loader)
    assert not cards(strict, 'f1')
    await run(strict, monkeypatch, deadline)
    assert strict.rows[path('f1')][policy.SETTLE_UNTIL_FIELD] == at(deadline - 1 + WINDOW)
    await run(strict, monkeypatch, deadline - 1 + WINDOW)
    (card,) = cards(strict, 'f1')
    assert card['started_at'] == at(0) and card['finished_at'] > at(220)


@pytest.mark.asyncio
async def test_the_pre_read_clock_reaches_both_loaders_only_for_a_listed_owner(strict, monkeypatch):
    seen = []

    def loader(uid, **kwargs):
        seen.append(kwargs.get('settle_now'))
        return {}, {}, []

    for owners, bounded in (('*', 'on'), ('*', 'off'), ('', 'on'), ('', 'off')):
        monkeypatch.setenv('CONVERSATIONS_V3_SETTLE_OLDER_OWNERS', owners)
        monkeypatch.setenv('CONVERSATIONS_V3_BOUNDED_PENDING', bounded)
        await reconcile_at(strict, monkeypatch, at(F1_LANDED), loader=loader)
    assert seen == [at(F1_LANDED), at(F1_LANDED), None, None]


def held_behind_newer(landing, now, **updates):
    """F1 (speech 0-118 s, landing stamp ``landing``) behind newer speech from its device, planned at ``now``:
    the ids planned, F1, and whether the loader seeds F1's off-page sibling lookup."""
    first = synced('f1', at(0), 120, landing, recorded_end=at(118), **updates)
    newer = talk('live', at(now - 95), 90, at(now), status='in_progress')
    kept = outline.stretches(
        [first, newer], at(now), lock_delay=LOCK, silence_gap=LOCK, settle_on_landing=True, settle_older=True
    )
    planned = set().union(*map(outline.group_rids, kept))
    return planned, first, bool(store._held_sync_clusters({'f1': first}, at(now), LOCK, LOCK))


UNREADABLE = [None, 'garbage', datetime(1, 1, 1, tzinfo=timezone.utc), 10**30]


@pytest.mark.parametrize('stamp', UNREADABLE)
def test_without_a_valid_landing_the_stretch_keeps_mains_plan(stamp):
    # The sync window needs a landing to count from. Counted from the speech end it kept a stretch main publishes
    # pending for minutes more (to +718 s here). A missing or unreadable stamp waits main's lock delay from the speech.
    planned, first, seeded = held_behind_newer(stamp, 118 + 300 + 100)
    assert planned == {'f1', 'live'} and outline.SETTLE_UNTIL not in first and not seeded
    # A stored stamp that is no instant is a fallback the pass counts; a legacy row without one is the ordinary path.
    assert bool(first.get(outline.SETTLE_LANDING_UNREADABLE)) is (stamp is not None)


@pytest.mark.parametrize('stamp', UNREADABLE)
def test_a_stored_wait_outlives_an_unreadable_landing(stamp):
    planned, first, seeded = held_behind_newer(stamp, 518, **{policy.SETTLE_UNTIL_FIELD: at(900)})
    assert planned == {'live'} and first[outline.SETTLE_UNTIL] == at(900) and seeded


@pytest.mark.asyncio
async def test_an_unreadable_landing_is_counted_as_a_fallback(strict, monkeypatch):
    counted = []
    monkeypatch.setattr(service, 'record_fallback', lambda **fields: counted.append(fields))
    put(strict, talk('live', at(2402), 90, at(NEWER_LANDED)))
    put(strict, synced('f1', at(0), 120, at(F1_LANDED)))
    await run(strict, monkeypatch, F1_LANDED)
    assert not counted
    strict.rows[path('f1')]['v3_speech_landed_at'] = 'garbage'
    strict.rows[path('f1')]['v3_pending'] = True
    await run(strict, monkeypatch, F1_LANDED + 1)
    assert counted == [
        {'component': 'other', 'from_mode': 'none', 'to_mode': 'none', 'reason': 'other', 'outcome': 'degraded'}
    ]


@pytest.mark.parametrize(
    'landed, now, held_until, seeded',
    [
        # Landed while its speech was fresh (under the lock delay after it): the lock delay after landing, as on
        # main, and no sibling lookup, as on main. The window alone held these to +800 s and +1017 s.
        (200, 575, None, False),
        (417, 575, 717, False),
        (417, 716, 717, False),
        (417, 717, None, False),
        # Landed the lock delay or more after its speech: the sync window, in the plan and the seed check alike.
        (418, 575, 1018, True),
        (418, 1017, 1018, True),
        (418, 1018, None, False),
    ],
)
def test_the_plan_and_the_loader_extend_the_wait_for_the_same_landings(landed, now, held_until, seeded):
    # Speech ends at 118 s. F1 landing at +200 s and planned at +575 s was held to +800 s by the plan while the
    # loader, which asked for old speech at landing, saw no seed: one rule (``settle_older_due``) now decides both.
    planned, first, seeds = held_behind_newer(at(landed), now)
    assert ('f1' not in planned) is (held_until is not None)
    assert first.get(outline.SETTLE_UNTIL) == (at(held_until) if held_until else None)
    assert seeds is seeded
    late = landed - 118 >= 300
    assert outline.settle_older_due([first], at(118), LOCK) == (at(landed + (WINDOW if late else 300)), late)


@pytest.mark.parametrize('ago, seeded', [(LOCK + timedelta(seconds=4), True), (timedelta(minutes=10), False)])
def test_the_loader_seeds_a_fresh_landing_for_the_whole_window(ago, seeded):
    # The off-page sibling lookup starts from the same wait the plan uses: 5 min 4 s after landing it still runs.
    row = synced('f1', at(0), 120, at(F1_LANDED))
    clusters = store._held_sync_clusters({'f1': row}, at(F1_LANDED) + ago, timedelta(seconds=300), LOCK)
    assert bool(clusters) is seeded


@pytest.mark.parametrize('pending_limit', [1, 32])
def test_a_full_page_runs_the_sibling_query_through_the_window_for_a_listed_owner_only(monkeypatch, pending_limit):
    from tests.unit.test_conversations_v3_review import MemoryQuery

    # A full pending page whose last row is F2, landed 450 s ago with no stored wait, and F1 of the same talk just
    # past the page. Under the 5-minute wait F2 was no seed by now; inside the 10-minute window it still is one, so
    # the existing sibling query (limit 16, the pass's 32-document budget) runs once more. Nothing else is read, and
    # an owner off the allowlist issues exactly the queries it did before.
    configure_loader(monkeypatch)
    rows = [
        talk(f'fill-{i:02d}', at(10000 + i * 600), 60, at(5000 + i), client_device_id=OTHER_DEVICE)
        for i in range(pending_limit - 1)
    ]
    rows.append(synced('f2', at(121), 120, at(5461)))
    rows.append(synced('z-f1', at(0), 120, at(5462)))

    def load(owners, window=policy.SETTLE_OLDER_SYNC_WINDOW):
        monkeypatch.setenv('CONVERSATIONS_V3_SETTLE_OLDER_OWNERS', owners)
        monkeypatch.setattr(policy, 'SETTLE_OLDER_SYNC_WINDOW', window)
        client = MemoryQuery(as_documents(rows))
        recordings, _, _ = store.load(
            UID, pending_limit=pending_limit, firestore_client=client, settle_now=at(5461 + 450)
        )
        assert len(recordings) == pending_limit and 'z-f1' not in recordings
        return client.calls, bool(recordings['f2'].get(outline.UNLOADED_PENDING_SIBLING))

    listed, waits = load('*')
    five_minute_wait, waited = load('*', window=LOCK)
    unlisted, unlisted_waits = load('')
    assert waits and not waited and not unlisted_waits
    (extra,) = [call for call in listed if call not in five_minute_wait]
    assert sibling_query(SimpleNamespace(filters=extra[0])) and extra[1] == store.SIBLING_PAGE == 16
    assert len(listed) == len(five_minute_wait) + 1 and [c for c in listed if c != extra] == five_minute_wait
    assert unlisted == five_minute_wait


@pytest.mark.asyncio
@pytest.mark.parametrize('owners', ['', 'abcdef012345'])
async def test_an_owner_off_the_allowlist_keeps_mains_plan(strict, monkeypatch, owners):
    monkeypatch.setenv('CONVERSATIONS_V3_SETTLE_OLDER_OWNERS', owners)
    await older_talk(strict, monkeypatch)
    # Main's plan: F1 is published on arrival, nothing is held, and the slow F2 becomes a card of its own.
    (first,) = cards(strict, 'f1')
    assert first['started_at'] == at(0)
    assert policy.SETTLE_UNTIL_FIELD not in strict.rows[path('f1')]
    f2_landed = F1_LANDED + 304
    append(strict, 240, f2_landed)
    await run(strict, monkeypatch, f2_landed)
    await run(strict, monkeypatch, f2_landed + WINDOW)
    assert len(cards(strict, 'f1')) == 2
    assert policy.SETTLE_UNTIL_FIELD not in strict.rows[path('f1')]


@pytest.mark.asyncio
async def test_a_late_file_inside_a_concurrent_finished_card_is_never_cut_per_turn(strict, monkeypatch):
    # Production after #26927, 2026-12-01: another phone recorded live at the same time as the synced talk. Its
    # finished card had spent its one late rewrite when F2 landed, so F2's turns alternated with that card's turns.
    # Each of the card's lines closed the late run: 11 cards of about 10 s. With the window on, F2 is still one card.
    phone = talk('phone', at(0), 240, at(300), client_device_id=OTHER_DEVICE)
    put(strict, phone)
    await run(strict, monkeypatch, 300)
    await run(strict, monkeypatch, 300 + 301)
    (published,) = cards(strict, 'phone')
    published.update(v3_rewrites=1)
    put(strict, talk('live', at(2402), 90, at(NEWER_LANDED)))
    await run(strict, monkeypatch, NEWER_LANDED)
    # The synced talk, its turns 10 s after the phone's: they alternate in time.
    late = synced('f1', at(10), 230, at(F1_LANDED))
    for index, segment in enumerate(late['transcript_segments']):  # other words than the phone's: no sync repeat
        segment['text'] = f'synced turn {index} ' * 4
    put(strict, late)
    await run(strict, monkeypatch, F1_LANDED)
    await run(strict, monkeypatch, F1_LANDED + WINDOW)
    holders = [row for row in derived(strict) if 'f1' in row.get('v3_recording_ids', [])]
    assert len(holders) == 1
    assert all(row['finished_at'] - row['started_at'] > timedelta(seconds=60) for row in holders)
