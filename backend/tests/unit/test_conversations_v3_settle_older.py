"""An older stretch nothing has placed yet waits while its speech settles (``outline._settle_older``).

Only the newest stretch may stay open, so every older one finishes at once. Device sync delivers an older talk
file by file, often while newer speech already exists: each file's stretch then finished on arrival and the next
file, landing a minute later, became a second card. Such a stretch now waits its own lock delay after landing, as
the newest stretch does. The multi-pass replays run the real ``service.reconcile`` and projection commit on the
strict Firestore rows. Synthetic rows only.
"""

from datetime import timedelta

import pytest

from utils.conversations.v3 import outline, preview_wakes, service
from tests.unit.test_conversations_v3_claim_growth import strict, owners_import, path, UID  # noqa: F401
from tests.unit.test_conversations_v3_live_passes import T0, derived, planner_open, reconcile_at

LOCK = timedelta(seconds=300)
ARRIVAL = T0 + timedelta(hours=2)  # the phone uploads the older talk two hours after it was said


def talk(rid, start, seconds, landed, **updates):
    """A recording of ``seconds`` of speech from ``start``, its speech landed at ``landed``."""
    return {
        'id': rid,
        'recording': True,
        'source': 'omi',
        'status': 'completed',
        'started_at': start,
        'finished_at': start + timedelta(seconds=seconds),
        'data_protection_level': 'standard',
        'transcript_segments': [
            {'id': f'{rid}-{i}', 'text': 'word ' * 12, 'start': i * 20.0, 'end': i * 20.0 + 18, 'is_user': True}
            for i in range(int(seconds // 20))
        ],
        'claims': [],
        'v3_pending': True,
        'v3_pending_since': landed,
        'v3_speech_landed_at': landed,
        **updates,
    }


def stretches(members, now, **kwargs):
    kwargs.setdefault('lock_delay', LOCK)
    kwargs.setdefault('settle_on_landing', True)
    return outline.stretches(members, now, **kwargs)


def test_an_older_unplaced_stretch_waits_its_lock_delay_after_landing():
    first = talk('f1', T0, 120, ARRIVAL)
    newer = talk('live', ARRIVAL - timedelta(minutes=10), 590, ARRIVAL, status='in_progress')
    (group,) = stretches([first, newer], ARRIVAL + timedelta(seconds=5), settle_older=True)
    assert outline.group_rids(group) == {'live'}
    assert first[outline.SETTLE_UNTIL] == ARRIVAL + LOCK
    assert outline.SETTLE_UNTIL not in newer
    assert preview_wakes([], {'f1': first, 'live': newer}) == {'f1': ARRIVAL + LOCK}
    # Without the switch, and on backfill or re-derive (which never pass it), main's plan: it finishes at once.
    older, latest = stretches([first, newer], ARRIVAL + timedelta(seconds=5))
    assert outline.group_rids(older) == {'f1'} and older['finished'] and not older['locked']
    assert outline.SETTLE_UNTIL not in first
    # Counted from the last speech (CONVERSATIONS_V3_SETTLE_ON_LANDING=off) it is long settled: main's plan too.
    older, latest = stretches(
        [first, newer], ARRIVAL + timedelta(seconds=5), settle_on_landing=False, settle_older=True
    )
    assert older['locked'] and outline.SETTLE_UNTIL not in first


def test_a_file_landing_inside_the_wait_joins_the_stretch_and_moves_its_deadline():
    first = talk('f1', T0, 120, ARRIVAL)
    second = talk('f2', T0 + timedelta(seconds=121), 120, ARRIVAL + timedelta(seconds=60))
    newer = talk('live', ARRIVAL - timedelta(minutes=10), 650, ARRIVAL + timedelta(seconds=60), status='in_progress')
    now = ARRIVAL + timedelta(seconds=65)
    (group,) = stretches([first, second, newer], now, settle_older=True)
    assert outline.group_rids(group) == {'live'}
    assert first[outline.SETTLE_UNTIL] == second[outline.SETTLE_UNTIL] == ARRIVAL + timedelta(seconds=60) + LOCK
    # Once that passes it is planned as one finished stretch.
    older, latest = stretches([first, second, newer], ARRIVAL + timedelta(seconds=60) + LOCK, settle_older=True)
    assert outline.group_rids(older) == {'f1', 'f2'} and older['locked'] and older['finished']
    assert outline.SETTLE_UNTIL not in first and outline.SETTLE_UNTIL not in second


@pytest.mark.parametrize(
    'case',
    ['placed', 'shared', 'manual_end', 'settled', 'recent_speech', 'recorded_silence'],
)
def test_main_plans_the_older_stretch_whenever_it_is_not_an_unplaced_settling_one(case):
    first = talk('f1', T0, 120, ARRIVAL)
    newer = talk('live', ARRIVAL - timedelta(minutes=10), 590, ARRIVAL, status='in_progress')
    now = ARRIVAL + timedelta(seconds=5)
    if case == 'recent_speech':
        # Live speech a silence before newer speech, under a lock delay longer than that silence (custom timing):
        # its speech clock has not settled either, so it is not late speech and main finishes it.
        first = talk('f1', ARRIVAL - timedelta(minutes=20), 120, ARRIVAL - timedelta(minutes=18))
        groups = stretches([first, newer], now, silence_gap=LOCK, lock_delay=timedelta(hours=1), settle_older=True)
        assert [outline.group_rids(group) for group in groups] == [{'f1'}, {'live'}]
        assert groups[0]['finished'] and outline.SETTLE_UNTIL not in first
        return
    if case == 'placed':
        first['claims'] = [{'conversation_id': 'card', 'start': T0, 'end': T0 + timedelta(seconds=118)}]
    elif case == 'shared':
        # One recording carries speech on both sides of the silence: it is planned whole, as on main.
        first['transcript_segments'].append({'id': 'late', 'text': 'word ' * 12, 'start': 3000.0, 'end': 3010.0})
    elif case == 'manual_end':
        first['v3_manual_end'] = True
    elif case == 'recorded_silence':
        # Its audio runs on past a whole silence gap with no speech: it ended, and nothing more of it can land.
        first['finished_at'] = T0 + timedelta(minutes=15)
    else:
        first['v3_speech_landed_at'] = ARRIVAL - LOCK
    groups = stretches([first, newer], now, settle_older=True)
    assert 'f1' in set().union(*map(outline.group_rids, groups))
    assert outline.SETTLE_UNTIL not in first
    assert all(group['finished'] for group in groups[:-1])


@pytest.mark.parametrize('bound', ['manual_end', 'window_cap'])
def test_stretches_a_manual_end_or_the_window_cap_bounds_are_planned_as_on_main(bound):
    newer = talk('live', ARRIVAL - timedelta(minutes=10), 590, ARRIVAL, status='in_progress')
    kwargs = {}
    if bound == 'manual_end':
        # A Finish cut the older talk; the speech after the cut starts its own stretch.
        first = talk('f1', T0, 120, ARRIVAL, v3_manual_end=True)
        second = talk('f2', T0 + timedelta(seconds=121), 120, ARRIVAL)
    else:
        # The window cap cuts the older talk at its first line 30 minutes in.
        first = talk('f1', T0, 1780, ARRIVAL)
        second = talk('f2', T0 + timedelta(seconds=1800), 600, ARRIVAL)
        kwargs['max_window'] = timedelta(minutes=30)
    groups = stretches([first, second, newer], ARRIVAL + timedelta(seconds=5), settle_older=True, **kwargs)
    assert [outline.group_rids(group) for group in groups] == [{'f1'}, {'f2'}, {'live'}]
    assert groups[0]['finished'] and groups[1]['finished']
    assert outline.SETTLE_UNTIL not in first and outline.SETTLE_UNTIL not in second


def test_the_newest_stretch_is_never_left_out():
    first = talk('f1', T0, 120, ARRIVAL)
    (group,) = stretches([first], ARRIVAL + timedelta(seconds=5), settle_older=True)
    assert outline.group_rids(group) == {'f1'} and not group['finished']
    assert outline.SETTLE_UNTIL not in first


@pytest.mark.asyncio
@pytest.mark.parametrize('derive', [False, True])
async def test_the_owner_is_woken_when_the_wait_ends(monkeypatch, derive):
    woken = []

    async def blocking(pool, fn, *args, **kwargs):
        if fn is service.enqueue:
            woken.append(kwargs['at'])

    monkeypatch.setattr(service, 'run_blocking', blocking)
    monkeypatch.setattr(service, 'live_title_enabled', lambda: False)
    now = ARRIVAL + timedelta(seconds=5)
    recordings = {'f1': talk('f1', T0, 120, ARRIVAL, **{outline.SETTLE_UNTIL: ARRIVAL + LOCK})}
    await service._after_projection(
        UID,
        'builder',
        'token',
        [],
        recordings,
        [],
        {},
        derive=derive,
        on_open=False,
        moved=set(),
        custom_timing=False,
        silence_gap=LOCK,
        lock_delay=LOCK,
        now=now,
    )
    assert woken == ([] if derive else [ARRIVAL + LOCK])


def put(strict, row):
    strict.rows[path(row['id'])] = row


def live_until(strict, now):
    """The owner's current capture: speech up to a few seconds ago, landing as it is said."""
    put(strict, talk('live', ARRIVAL - timedelta(minutes=10), (now - ARRIVAL).total_seconds() + 590, now))
    strict.rows[path('live')]['status'] = 'in_progress'


def cards(strict, rid):
    return [row for row in derived(strict) if rid in row.get('v3_recording_ids', [])]


@pytest.mark.asyncio
@pytest.mark.parametrize('order', ['in_order', 'reversed'])
async def test_two_sync_files_of_one_older_talk_make_one_card(strict, monkeypatch, order):
    # Two files of one older talk land a minute apart while the owner is talking now. Main finished the first
    # file's stretch on arrival (it is not the newest), and the second file became a card of its own.
    monkeypatch.delenv('CONVERSATIONS_V3_SETTLE_ON_LANDING', raising=False)
    files = [('f1', T0), ('f2', T0 + timedelta(seconds=121))]
    if order == 'reversed':
        files.reverse()
    for index, (rid, start) in enumerate(files):
        now = ARRIVAL + timedelta(seconds=60 * index)
        live_until(strict, now)
        put(strict, talk(rid, start, 120, now))
        assert await reconcile_at(strict, monkeypatch, now + timedelta(seconds=2)) == 'committed'
        # Nothing has placed the older talk yet; its files stay pending until the stretch settles.
        assert not cards(strict, 'f1') and not cards(strict, 'f2')
        assert strict.rows[path(rid)]['v3_pending'] is True
        assert strict.rows[path(rid)]['v3_pending_since'] == now + LOCK
    (live,) = cards(strict, 'live')
    assert planner_open(live)
    settled = ARRIVAL + timedelta(seconds=60) + LOCK + timedelta(seconds=30)
    live_until(strict, settled)
    assert await reconcile_at(strict, monkeypatch, settled) == 'committed'
    (card,) = cards(strict, 'f1')
    assert card['v3_recording_ids'] == ['f1', 'f2'] and not planner_open(card)
    assert card['started_at'] == T0 and card['finished_at'] == T0 + timedelta(seconds=121 + 118)
    assert not strict.rows[path('f1')]['v3_pending'] and not strict.rows[path('f2')]['v3_pending']
    (live,) = cards(strict, 'live')
    assert planner_open(live)


@pytest.mark.asyncio
async def test_a_second_file_appended_to_the_same_recording_joins_its_card(strict, monkeypatch):
    # The production shape (test account, 2026-11-30): sync appended the second file to the first file's recording.
    # Main finished the first file's card on arrival, and the appended speech became a second card in that recording.
    monkeypatch.delenv('CONVERSATIONS_V3_SETTLE_ON_LANDING', raising=False)
    live_until(strict, ARRIVAL)
    put(strict, talk('f1', T0, 120, ARRIVAL))
    assert await reconcile_at(strict, monkeypatch, ARRIVAL + timedelta(seconds=2)) == 'committed'
    assert not cards(strict, 'f1')
    landed = ARRIVAL + timedelta(seconds=60)
    live_until(strict, landed)
    put(strict, talk('f1', T0, 240, landed))
    assert await reconcile_at(strict, monkeypatch, landed + timedelta(seconds=2)) == 'committed'
    assert not cards(strict, 'f1') and strict.rows[path('f1')]['v3_pending_since'] == landed + LOCK
    settled = landed + LOCK + timedelta(seconds=30)
    live_until(strict, settled)
    assert await reconcile_at(strict, monkeypatch, settled) == 'committed'
    (card,) = cards(strict, 'f1')
    assert card['started_at'] == T0 and card['finished_at'] == T0 + timedelta(seconds=238)
    assert len(card['transcript_segments']) == 12 and not planner_open(card)


@pytest.mark.asyncio
async def test_with_settle_on_landing_off_each_file_is_planned_on_arrival(strict, monkeypatch):
    # The rollback: counted from the last speech, the older talk is long settled and each file is planned at once.
    monkeypatch.setenv('CONVERSATIONS_V3_SETTLE_ON_LANDING', 'off')
    for index, (rid, start) in enumerate([('f1', T0), ('f2', T0 + timedelta(seconds=121))]):
        now = ARRIVAL + timedelta(seconds=60 * index)
        live_until(strict, now)
        put(strict, talk(rid, start, 120, now))
        assert await reconcile_at(strict, monkeypatch, now + timedelta(seconds=2)) == 'committed'
    assert [row['v3_recording_ids'] for row in derived(strict) if 'live' not in row['v3_recording_ids']] == [
        ['f1'],
        ['f2'],
    ]


@pytest.mark.asyncio
async def test_a_file_after_a_placed_card_is_planned_as_on_main(strict, monkeypatch):
    # The first file was already placed (here: it landed while it was the newest speech, then its card locked).
    monkeypatch.delenv('CONVERSATIONS_V3_SETTLE_ON_LANDING', raising=False)
    put(strict, talk('f1', T0, 120, ARRIVAL))
    assert await reconcile_at(strict, monkeypatch, ARRIVAL + timedelta(seconds=2)) == 'committed'
    assert await reconcile_at(strict, monkeypatch, ARRIVAL + LOCK + timedelta(seconds=30)) == 'committed'
    (first,) = cards(strict, 'f1')
    assert not planner_open(first)
    later = ARRIVAL + LOCK + timedelta(seconds=60)
    live_until(strict, later)
    put(strict, talk('f2', T0 + timedelta(seconds=121), 120, later))
    assert await reconcile_at(strict, monkeypatch, later + timedelta(seconds=2)) == 'committed'
    # The placed stretch keeps main's plan: the next file becomes its own finished card at once.
    (second,) = cards(strict, 'f2')
    assert second['v3_recording_ids'] == ['f2'] and not planner_open(second)
    assert strict.rows[path('f2')]['v3_pending'] is False
