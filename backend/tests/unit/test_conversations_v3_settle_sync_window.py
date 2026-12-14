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
    recording,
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
    monkeypatch.setenv('CONVERSATIONS_V3_SETTLE_OLDER_DEFAULT', 'off')  # the allowlist is under test here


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
    # Under the lock delay F1's card locked 4 s before F2 landed; F2 still joins it (H15 (CONVERSATIONS_V3_ONE_STRETCH_MERGE)).
    (card,) = cards(strict, 'f1')
    assert card['started_at'] == at(0) and card['finished_at'] > at(220) and not planner_open(card)
    if window == 'lock_delay':
        return
    assert strict.rows[path('f1')][policy.SETTLE_UNTIL_FIELD] is None


@pytest.mark.asyncio
async def test_a_file_landing_after_the_window_joins_the_locked_card(strict, monkeypatch):
    # A next file that takes longer than the window to land no longer starts a card of its own: the outline plans it
    # into F1's conversation, so it joins F1's locked card (H15 (CONVERSATIONS_V3_ONE_STRETCH_MERGE)).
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
    (card,) = cards(strict, 'f1')
    assert card['id'] == first['id'] and card['started_at'] == at(0) and card['finished_at'] > at(220)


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
        return client.calls, recordings['f2'].get(outline.UNLOADED_PENDING_SIBLING)

    listed, waits = load('*')
    five_minute_wait, waited = load('*', window=LOCK)
    unlisted, unlisted_waits = load('')
    assert waits == outline.SIBLING_BY_WINDOW and not waited and not unlisted_waits
    (extra,) = [call for call in listed if call not in five_minute_wait]
    assert sibling_query(SimpleNamespace(filters=extra[0])) and extra[1] == store.SIBLING_PAGE == 16
    assert len(listed) == len(five_minute_wait) + 1 and [c for c in listed if c != extra] == five_minute_wait
    assert unlisted == five_minute_wait


def test_a_seed_by_the_window_alone_clusters_apart_from_mains_seeds():
    # Main's seeds (a stored wait, or a late landing under the lock delay ago) keep main's clusters, first in the
    # pass's shared read budget. A file only the window seeds is looked up on its own and marked as such.
    stored = synced('f1', at(0), 120, at(2712), recorded_end=at(118), **{policy.SETTLE_UNTIL_FIELD: at(3312)})
    fresh = synced('f2', at(120), 120, at(2900), recorded_end=at(238))
    by_window = synced('f3', at(240), 120, at(2750), recorded_end=at(358))
    rows = {row['id']: row for row in (by_window, fresh, stored)}
    clusters = store._held_sync_clusters(rows, at(3100), LOCK, LOCK)
    assert [(flag, [row['id'] for row in members]) for flag, _, _, _, members in clusters] == [
        (False, ['f1', 'f2']),
        (True, ['f3']),
    ]


@pytest.mark.parametrize(
    'landed, mark, silence, held_until',
    [
        # Landed 282 s after its speech: not late, its lock delay ended at +700 s. Only main's marker defers it.
        (400, None, False, None),
        (400, outline.SIBLING_BY_WINDOW, False, None),
        (400, True, False, 700),
        # Landed 300 s after its speech: late. Recorded silence after it would release it; either marker keeps it.
        (418, None, True, None),
        (418, outline.SIBLING_BY_WINDOW, True, 1018),
        (418, True, True, 1018),
    ],
)
def test_a_sibling_found_through_the_window_defers_only_a_late_stretch(landed, mark, silence, held_until):
    first = synced('f1', at(0), 120, at(landed), recorded_end=at(118))
    if mark:
        first[outline.UNLOADED_PENDING_SIBLING] = mark
    members = [first, talk('live', at(755), 90, at(850), status='in_progress')]
    if silence:
        quiet = {'record_lane_owner': 'batch_live_v1', 'record_projection_revision': 1, 'transcript_segments': []}
        members.append(talk('silence', at(120), 320, at(landed), recorded_end=at(440), **quiet))
    kept = outline.stretches(
        members, at(850), lock_delay=LOCK, silence_gap=LOCK, settle_on_landing=True, settle_older=True
    )
    assert ('f1' not in set().union(*map(outline.group_rids, kept))) is (held_until is not None)
    assert first.get(outline.SETTLE_UNTIL) == (at(held_until) if held_until else None)


async def full_page_pass(strict, monkeypatch, rows, now):
    """A live pass at ``now`` over a full 32-row pending page: the product's loader reads the fixture's rows (the
    page, the sibling lookup), then the real plan and commit run on them."""
    from tests.unit.test_conversations_v3_review import MemoryQuery

    configure_loader(monkeypatch)
    fill = [
        talk(f'fill-{i:02d}', at(-200000 + i * 2000), 60, at(-190000 + i), client_device_id=OTHER_DEVICE)
        for i in range(32 - len(rows) + 1)  # the last of ``rows`` is the sibling past the page
    ]
    for row in (*fill, *rows):
        put(strict, row)
    product_load = store.load

    def loader(uid, **kwargs):
        documents = {'/' + '/'.join(p): row for p, row in strict.rows.items() if len(p) == 4}
        clock = {'settle_now': kwargs['settle_now']} if 'settle_now' in kwargs else {}
        loaded = product_load(uid, pending_limit=32, firestore_client=MemoryQuery(documents), **clock)
        assert len(loaded[0]) == 32 and rows[-1]['id'] not in loaded[0]
        return loaded

    assert await reconcile_at(strict, monkeypatch, at(now), loader=loader) == 'committed'


@pytest.mark.asyncio
@pytest.mark.parametrize('shape', ['two_files', 'no_capture_end'])
async def test_a_full_page_does_not_hold_a_stretch_too_fresh_for_the_window(strict, monkeypatch, shape):
    # The loader judges each file by its own capture end, the plan by the whole stretch. A file that is late on its
    # own, in a stretch that is not, was a seed through the window: its off-page sibling then deferred a stretch main
    # publishes at once, and the stored deadline kept deferring it for 15 more minutes.
    if shape == 'two_files':
        # F1 lands 322 s after its own speech, but the stretch's last landing (F2, +500 s) is 262 s after its end.
        files = [
            synced('f1', at(0), 120, at(440), recorded_end=at(118)),
            synced('f2', at(120), 120, at(500), recorded_end=at(238)),
        ]
        newer, sibling, now, end = talk('live', at(560), 90, at(660)), synced('z-f3', at(240), 120, at(890)), 900, 238
    else:
        # No capture end is stored: the loader counts from the capture start, the plan from the speech end (+118 s).
        files = [synced('f1', at(0), 120, at(400), finished_at=at(400))]
        newer, sibling, now, end = talk('live', at(500), 90, at(600)), synced('z-f2', at(120), 120, at(840)), 850, 118
    await full_page_pass(strict, monkeypatch, [*files, newer, sibling], now)
    (card,) = cards(strict, 'f1')
    assert card['started_at'] == at(0) and card['finished_at'] == at(end)
    assert sorted(card['v3_recording_ids']) == [row['id'] for row in files]
    assert all(policy.SETTLE_UNTIL_FIELD not in strict.rows[path(row['id'])] for row in files)


@pytest.mark.asyncio
async def test_a_full_page_keeps_mains_wait_for_a_sibling_of_a_stored_hold(strict, monkeypatch):
    # Main's deferral is untouched: the same too-fresh stretch, already holding a stored wait, still waits for the
    # sibling past the page.
    hold = {policy.SETTLE_UNTIL_FIELD: at(800)}
    files = [
        synced('f1', at(0), 120, at(440), recorded_end=at(118), **hold),
        synced('f2', at(120), 120, at(500), recorded_end=at(238), **hold),
    ]
    newer, sibling = talk('live', at(560), 90, at(660)), synced('z-f3', at(240), 120, at(890))
    await full_page_pass(strict, monkeypatch, [*files, newer, sibling], 900)
    assert not cards(strict, 'f1')
    assert strict.rows[path('f1')][policy.SETTLE_UNTIL_FIELD] == at(800)


def retry_rows():
    """Review round 3: F2 (+121-181 s, landed +7000 s, a stored +7300 s hold) leads pending order, then a claimed
    source whose claims overflow the closure, then F1 of F2's talk (+0-60 s, landed +7450 s) and a third device's
    file (+5000-5060 s, landed +7250 s: at +7660 s a seed only under the window), with 39 pending captures of
    another device inside that file's lookup range."""
    f2 = recording(
        'f2', 121, 7000, client_device_id='a', sync_content_revision=1, v3_settle_until=at(7300),
        v3_pending_since=at(7300),
    )  # fmt: skip
    f2['transcript_segments'][0]['text'] *= 3
    claims = [
        {'conversation_id': f'previous-{n}', 'start': at(2000), 'end': at(2050)} for n in range(store.DERIVED_LIMIT + 1)
    ]
    claimed = recording('claimed', 2000, 7350, client_device_id='b', claims=claims)
    f1 = recording('f1', 0, 7450, client_device_id='a', sync_content_revision=1)
    third = recording('third', 5000, 7250, client_device_id='c', sync_content_revision=1, v3_pending_since=at(7500))
    others = [recording(f'other-{n:02d}', 3900 + n * 60, 7600 + n, client_device_id='b') for n in range(39)]
    return [f2, claimed, f1, third, *others]


def window_lookup(query):
    """The sibling query of the third device's file: its capture range starts 20 minutes before +5000 s."""
    return sibling_query(query) and ('started_at', '>=', at(3800)) in query.filters


@pytest.mark.asyncio
@pytest.mark.parametrize('window_query', ['answers', 'fails'])
async def test_the_window_lookup_leaves_mains_sibling_check_its_allowance_down_the_ladder(
    strict, monkeypatch, window_query
):
    from google.api_core.exceptions import ServiceUnavailable

    from tests.unit.test_conversations_v3_review import MemoryQuery

    # The 32- and 8-row loads overflow the claim closure; only F2 is on the 1-row page. On 1a3384cb27 the first
    # load's window lookup read 30 documents of the pass's 32 (or failed, which ended every lookup of the pass), the
    # 1-row load could not look for F1, and an F2-only card was published. Main finds F1 there and keeps the hold.
    configure_loader(monkeypatch)
    monkeypatch.setenv('CONVERSATIONS_V3_SETTLE_ON_LANDING', 'on')
    rows = retry_rows()
    for row in rows:
        put(strict, row)
    stream = MemoryQuery.stream
    attempts, window_calls = [], []

    def watched(self, **options):
        if window_lookup(self):
            window_calls.append(self.cap)
            if window_query == 'fails':
                raise ServiceUnavailable('synthetic optional RunQuery interruption')
        return stream(self, **options)

    def loader(uid, **kwargs):
        page, reads = kwargs.get('pending_limit', 32), kwargs['sibling_reads']
        try:
            result = store.load(uid, **{**kwargs, 'firestore_client': MemoryQuery(as_documents(rows))})
        except service.Conflict as error:
            attempts.append((page, str(error), reads.left, reads.failed))
            raise
        attempts.append((page, result[0]['f2'].get(outline.UNLOADED_PENDING_SIBLING), reads.left, reads.failed))
        return result

    monkeypatch.setattr(MemoryQuery, 'stream', watched)
    assert await reconcile_at(strict, monkeypatch, at(7660), loader=loader) == 'committed'
    # Main's allowance after each attempt, as on main: 30 / 28 / 12. The widened lookup waits for a page that passed
    # its closure checks, and the third device's file is not on that one.
    assert attempts == [(32, 'v3_derived_budget', 30, False), (8, 'v3_derived_budget', 28, False), (1, True, 12, False)]
    assert window_calls == []
    assert not [row for row in derived(strict) if 'f2' in row.get('v3_recording_ids', [])]
    assert strict.rows[path('f2')]['v3_pending'] and policy.SETTLE_UNTIL_FIELD in strict.rows[path('f2')]


@pytest.mark.parametrize('fault', ['fails', 'runs_out'])
def test_a_window_lookup_that_fails_or_runs_out_costs_mains_lookups_nothing(monkeypatch, fault):
    from google.api_core.exceptions import ServiceUnavailable

    from tests.unit.test_conversations_v3_review import MemoryQuery
    from utils.conversations.v3 import SIBLING_READS, SIBLING_WINDOW_READS, SiblingReads

    # No closure overflow here, so the 32-row load reaches the window lookup: its query fails, or the 40 captures
    # in its range outrun its 16 documents. A later attempt of the same pass (a batch-cap retry's 1-row page) must
    # find main's lookups as main leaves them: reads, failure flag and seconds. F1 is past both pages.
    configure_loader(monkeypatch)
    monkeypatch.setenv('CONVERSATIONS_V3_SETTLE_ON_LANDING', 'on')
    rows = [row for row in retry_rows() if row['id'] != 'claimed']
    next(row for row in rows if row['id'] == 'f1')['v3_pending_since'] = at(9000)
    stream = MemoryQuery.stream
    clock, window_calls, charged, counted = [1000.0], [], [], []

    def watched(self, **options):
        if sibling_query(self):
            charged.append(self.cap)  # a query's whole limit is charged before it is sent
        if window_lookup(self):
            window_calls.append(self.cap)
            clock[0] += 2.0  # the window lookup's seconds are its own
            if fault == 'fails':
                raise ServiceUnavailable('synthetic optional RunQuery interruption')
        return stream(self, **options)

    monkeypatch.setattr(MemoryQuery, 'stream', watched)
    monkeypatch.setattr(store, 'time', SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(store, 'record_fallback', lambda **fields: counted.append(fields))

    def ladder(window):
        monkeypatch.setattr(policy, 'SETTLE_OLDER_SYNC_WINDOW', window)
        reads, seen = SiblingReads(), []
        for page in (32, 1):
            loaded, _, _ = store.load(
                UID, pending_limit=page, firestore_client=MemoryQuery(as_documents(rows)), sibling_reads=reads,
                settle_now=at(7660),
            )  # fmt: skip
            assert not loaded.get('third', {}).get(outline.UNLOADED_PENDING_SIBLING)
            seen.append((loaded['f2'].get(outline.UNLOADED_PENDING_SIBLING), reads.left, reads.failed))
            seen.append(reads.deadline - clock[0])
            assert sum(charged) <= SIBLING_READS + (0 if page == 32 else SIBLING_WINDOW_READS)
        charged.clear()
        return reads, seen

    _, mains = ladder(LOCK)  # the 5-minute wait: the third device's file is no seed, so no window lookup
    assert mains == [(True, 16, False), 10.0, (True, 0, False), 10.0] and not window_calls
    reads, seen = ladder(policy.settle_older_wait(timedelta(minutes=10)))
    assert seen == mains
    # One lookup, in its own scope and of its own 16 documents: with main's 16, the first load stayed within 32.
    assert window_calls == [SIBLING_WINDOW_READS]
    assert reads.window.failed and reads.window.left == 0
    assert counted == [
        {'component': 'other', 'from_mode': 'load', 'to_mode': 'none', 'reason': 'other', 'outcome': 'degraded'}
    ]


def test_the_window_lookup_never_reads_past_what_mains_allowance_has_left():
    from utils.conversations.v3 import SIBLING_READS, SIBLING_WINDOW_READS, SiblingReads

    # A load ladder reads at most the pass's 32 documents in all: the window lookup's own 16, or main's remainder.
    reads = SiblingReads()
    assert reads.widened().left == SIBLING_WINDOW_READS == 16 and reads.left == SIBLING_READS == 32
    reads.left = 5
    assert reads.widened().left == 5 and reads.left == 5 and not reads.failed
    reads.widened().left, reads.left = 0, 30
    assert reads.widened().left == 0


@pytest.mark.asyncio
@pytest.mark.parametrize('owners', ['', 'abcdef012345'])
async def test_an_owner_off_the_allowlist_keeps_mains_plan(strict, monkeypatch, owners):
    monkeypatch.setenv('CONVERSATIONS_V3_SETTLE_OLDER_OWNERS', owners)
    await older_talk(strict, monkeypatch)
    # Main's plan: F1 is published on arrival and nothing is held; the slow F2 then joins F1's locked card, which the
    # outline planned as the same conversation (H15 (CONVERSATIONS_V3_ONE_STRETCH_MERGE)).
    (first,) = cards(strict, 'f1')
    assert first['started_at'] == at(0)
    assert policy.SETTLE_UNTIL_FIELD not in strict.rows[path('f1')]
    f2_landed = F1_LANDED + 304
    append(strict, 240, f2_landed)
    await run(strict, monkeypatch, f2_landed)
    await run(strict, monkeypatch, f2_landed + WINDOW)
    assert [card['id'] for card in cards(strict, 'f1')] == [first['id']]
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
