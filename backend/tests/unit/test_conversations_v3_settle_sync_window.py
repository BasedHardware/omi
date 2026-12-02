"""A held older device-sync stretch waits a 10-minute window after its latest landing, so a slow next file joins it.

Production, 2026-12-01 (times UTC): newer speech from the phone landed 11:22:15. The phone then uploaded an older
talk as two abutting files. F1 (captured 10:40:16-10:42:15) landed 11:25:28. F2 (10:42:16-10:44:15) waited about
4 minutes for batch transcription and landed on F1's recording at 11:30:32, 5 min 4 s after F1. #26771's hold ended
at F1's landing plus the 5-minute lock delay, 4 s before F2 landed, and the talk became two cards.

The window only moves when a held stretch is planned, never its boundaries. The ~10 s cards seen after #26927 came
from ``planner.preserve_finished_windows`` cutting a late file at every line of a concurrent finished card (fixed in
#26965); the last test replays that case with the window on. Synthetic rows only; T0 is 10:40:16.
"""

from datetime import timedelta

import pytest

from database import conversations_v3 as store
from utils.conversations.v3 import policy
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
    at,
    cards,
    put,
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


@pytest.mark.parametrize('ago, seeded', [(LOCK + timedelta(seconds=4), True), (timedelta(minutes=10), False)])
def test_the_loader_seeds_a_fresh_landing_for_the_whole_window(ago, seeded):
    # The off-page sibling lookup starts from the same wait the plan uses: 5 min 4 s after landing it still runs.
    row = synced('f1', at(0), 120, at(F1_LANDED))
    clusters = store._held_sync_clusters({'f1': row}, at(F1_LANDED) + ago, timedelta(seconds=300), LOCK)
    assert bool(clusters) is seeded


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
