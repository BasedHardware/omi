"""An older stretch nothing has placed yet waits while its speech settles (``outline._settle_older``).

Only the newest stretch may stay open, so every older one finishes at once. Device sync delivers an older talk
file by file, often while newer speech already exists: each file's stretch then finished on arrival and the next
file, landing a minute later, became a second card. Such a stretch now waits its own lock delay after landing, as
the newest stretch does. The multi-pass replays run the real ``service.reconcile`` and projection commit on the
strict Firestore rows. Synthetic rows only.
"""

from datetime import timedelta
from pathlib import Path
import re

import pytest
import yaml

from database import conversations_v3 as store
from utils.conversations.v3 import outline, policy, preview_wakes, service
from tests.unit.test_conversations_v3_claim_growth import strict, owners_import, path, UID  # noqa: F401
from tests.unit.test_conversations_v3_live_passes import (
    T0,
    derived,
    disable_live_title_unless_test_opts_in,  # noqa: F401
    planner_open,
    reconcile_at,
)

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
        first['recorded_end'] = T0 + timedelta(minutes=15)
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


@pytest.mark.parametrize(
    'overrides, covered',
    [
        ({'status': 'processing'}, False),
        ({'record_projection_revision': None}, False),
        ({'record_audio_partial': {'generation': 1, 'applied_generation': 0}}, False),
        ({'finalization_status': 'dead_letter'}, False),
        ({'status': 'failed'}, False),
        ({'record_lane_owner': None, 'record_projection_revision': None}, False),
        ({'recorded_end': T0 + timedelta(seconds=200)}, False),
        ({'recorded_end': None, 'finished_at': ARRIVAL}, False),
        ({'finished_at': None, 'recorded_end': T0 + timedelta(seconds=440)}, True),
        ({}, True),
    ],
)
def test_only_resolved_transcription_can_prove_recorded_silence(overrides, covered):
    first = talk('f1', T0, 120, ARRIVAL)
    newer = talk('live', ARRIVAL - timedelta(minutes=10), 590, ARRIVAL, status='in_progress')
    silence = talk(
        'silence',
        T0 + timedelta(seconds=120),
        320,
        ARRIVAL,
        **{
            'record_lane_owner': 'batch_live_v1',
            'record_projection_revision': 1,
            'recorded_end': T0 + timedelta(seconds=440),
            'transcript_segments': [],
            **overrides,
        },
    )
    groups = stretches([first, silence, newer], ARRIVAL, settle_older=True)
    assert (outline.SETTLE_UNTIL not in first) == covered
    assert [outline.group_rids(group) for group in groups] == ([{'f1'}, {'live'}] if covered else [{'live'}])


def test_skewed_finished_at_without_capture_bounds_does_not_veto_settlement():
    # A completed sync source whose finished_at was stamped at its two-hour-late arrival (without
    # recorded_end / sync_recorded_end_at / server_batch_audio_end) must still wait to settle.
    first = talk('f1', T0, 120, ARRIVAL, finished_at=ARRIVAL)
    newer = talk('live', ARRIVAL - timedelta(minutes=10), 590, ARRIVAL, status='in_progress')
    (group,) = stretches([first, newer], ARRIVAL + timedelta(seconds=5), settle_older=True)
    assert outline.group_rids(group) == {'live'}
    assert first[outline.SETTLE_UNTIL] == ARRIVAL + LOCK


@pytest.mark.asyncio
@pytest.mark.parametrize('derive', [False, True])
async def test_the_owner_is_woken_when_the_wait_ends(monkeypatch, derive):
    woken = []

    async def blocking(pool, fn, *args, **kwargs):
        if fn is service.enqueue:
            woken.append(kwargs)

    monkeypatch.setattr(service, 'run_blocking', blocking)
    monkeypatch.setattr(service, 'live_title_enabled', lambda: False)
    now = ARRIVAL + LOCK - timedelta(seconds=5)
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
    assert woken == ([] if derive else [{'at': ARRIVAL + LOCK, 'settlement': True}])


@pytest.mark.asyncio
async def test_past_settlement_deadline_schedules_retry_wake(monkeypatch):
    woken = []

    async def blocking(pool, fn, *args, **kwargs):
        if fn is service.enqueue:
            woken.append(kwargs)

    monkeypatch.setattr(service, 'run_blocking', blocking)
    monkeypatch.setattr(service, 'live_title_enabled', lambda: False)
    now = ARRIVAL + LOCK
    recordings = {'f2': talk('f2', T0, 120, ARRIVAL, **{outline.SETTLE_UNTIL: ARRIVAL + LOCK})}
    await service._after_projection(
        UID,
        'builder',
        'token',
        [],
        recordings,
        [],
        {},
        derive=False,
        on_open=False,
        moved=set(),
        custom_timing=False,
        silence_gap=LOCK,
        lock_delay=LOCK,
        now=now,
    )
    assert woken == [{'at': now + service.RACE_RETRY}]


def put(strict, row):
    strict.rows[path(row['id'])] = row


def live_until(strict, now):
    """The owner's current capture: speech up to a few seconds ago, landing as it is said."""
    put(strict, talk('live', ARRIVAL - timedelta(minutes=10), (now - ARRIVAL).total_seconds() + 590, now))
    strict.rows[path('live')]['status'] = 'in_progress'


def cards(strict, rid):
    return [row for row in derived(strict) if rid in row.get('v3_recording_ids', [])]


def load_pending_page(strict, uid, **kwargs):
    # The page carries pending sources and unlocked cards. The recordings here are far enough apart
    # that the older recording's time-neighbour query would not load a locked newer card.
    coll = store.user_conversations(strict, uid)
    existing = {
        row['id']: dict(row, _v3_revision=1) for row in derived(strict) if planner_open(row) or row.get('v3_unlocked')
    }
    open_sources = {rid for row in existing.values() for rid in row['v3_recording_ids']}
    recordings = {}
    for key, row in strict.rows.items():
        if len(key) != 4 or not row.get('recording'):
            continue
        rid = key[3]
        if row.get('v3_pending') or rid in open_sources:
            snapshot = coll.document(rid).get()
            snapshot.id = rid
            recordings[rid] = store.recording_input(uid, snapshot)
    return recordings, existing, []


@pytest.mark.asyncio
async def test_transient_decode_failure_preserves_held_source_until_recovery(strict, monkeypatch):
    live_until(strict, ARRIVAL)
    put(strict, talk('f1', T0, 120, ARRIVAL))

    async def run(now):
        return await reconcile_at(strict, monkeypatch, now, loader=lambda *a, **kw: load_pending_page(strict, *a, **kw))

    assert await run(ARRIVAL) == 'committed'
    deadline = ARRIVAL + LOCK
    assert strict.rows[path('f1')][policy.SETTLE_UNTIL_FIELD] == deadline
    assert not cards(strict, 'f1')
    decode = store.conversations.decode_transcript_segments_verified

    def fail_for_f1(uid, segments, compressed):
        if segments and segments[0].get('id') == 'f1-0':
            raise ValueError('synthetic transient decode failure')
        return decode(uid, segments, compressed)

    with monkeypatch.context() as fault:
        fault.setattr(store.conversations, 'decode_transcript_segments_verified', fail_for_f1)
        assert await run(deadline) == 'committed'
    row = strict.rows[path('f1')]
    assert (row['v3_pending'], row['v3_pending_since'], row[policy.SETTLE_UNTIL_FIELD]) == (
        True,
        deadline + timedelta(minutes=1),
        deadline,
    )
    assert row['claims'] == [] and not cards(strict, 'f1')

    assert await run(deadline + timedelta(seconds=1)) == 'committed'
    (card,) = cards(strict, 'f1')
    assert not planner_open(card)
    assert not strict.rows[path('f1')]['v3_pending']
    assert strict.rows[path('f1')]['v3_pending_since'] is None
    assert strict.rows[path('f1')][policy.SETTLE_UNTIL_FIELD] is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'exc_cls',
    [store.TranscriptBlobAbsent, store.TranscriptShredded, store.TranscriptSegmentsDecodeError, FileNotFoundError],
)
async def test_permanently_unreadable_recording_clears_pending_and_hold(strict, monkeypatch, exc_cls):
    live_until(strict, ARRIVAL)
    put(strict, talk('f1', T0, 120, ARRIVAL))

    async def run(now):
        return await reconcile_at(strict, monkeypatch, now, loader=lambda *a, **kw: load_pending_page(strict, *a, **kw))

    assert await run(ARRIVAL) == 'committed'
    deadline = ARRIVAL + LOCK
    assert strict.rows[path('f1')][policy.SETTLE_UNTIL_FIELD] == deadline
    decode = store.conversations.decode_transcript_segments_verified

    def fail_permanently(uid, segments, compressed):
        if segments and segments[0].get('id') == 'f1-0':
            raise exc_cls('permanent transcript loss')
        return decode(uid, segments, compressed)

    with monkeypatch.context() as fault:
        fault.setattr(store.conversations, 'decode_transcript_segments_verified', fail_permanently)
        assert await run(deadline) == 'committed'
    row = strict.rows[path('f1')]
    assert row['v3_pending'] is False
    assert row['v3_pending_since'] is None
    assert row[policy.SETTLE_UNTIL_FIELD] is None
    assert row['claims'] == [] and not cards(strict, 'f1')


@pytest.mark.asyncio
async def test_transient_decode_failure_on_one_held_source_defers_stretch_without_splitting(strict, monkeypatch):
    # Both F1 and F2 are held until +5761s. Failing F1's decode at +5761s must defer F2 too rather than
    # publishing F2 alone and splitting the talk into two cards when F1 recovers at +5762s.
    def at(seconds):
        return T0 + timedelta(seconds=seconds)

    async def run(seconds):
        return await reconcile_at(
            strict, monkeypatch, at(seconds), loader=lambda *a, **kw: load_pending_page(strict, *a, **kw)
        )

    put(strict, talk('live', at(4415), 600, at(5015)))
    assert await run(5015) == 'committed'
    put(strict, talk('f1', T0, 120, at(5270)))
    assert await run(5270) == 'committed'
    # An unrelated older talk far away from F1/F2 has its own earlier deadline and must not be blocked by F1.
    put(strict, talk('other', at(2000), 120, at(5300)))
    assert await run(5300) == 'committed'
    assert await run(5315) == 'committed'
    put(strict, talk('f2', at(121), 120, at(5461)))
    assert await run(5461) == 'committed'
    assert strict.rows[path('f1')][policy.SETTLE_UNTIL_FIELD] == at(5761)
    assert strict.rows[path('f2')][policy.SETTLE_UNTIL_FIELD] == at(5761)
    assert strict.rows[path('other')][policy.SETTLE_UNTIL_FIELD] == at(5600)

    decode = store.conversations.decode_transcript_segments_verified

    def fail_for_f1(uid, segments, compressed):
        if segments and segments[0].get('id') == 'f1-0':
            raise ValueError('synthetic transient decode failure')
        return decode(uid, segments, compressed)

    with monkeypatch.context() as fault:
        fault.setattr(store.conversations, 'decode_transcript_segments_verified', fail_for_f1)
        assert await run(5761) == 'committed'

    assert not cards(strict, 'f1') and not cards(strict, 'f2')
    assert len(cards(strict, 'other')) == 1
    assert (
        strict.rows[path('f1')]['v3_pending'],
        strict.rows[path('f1')]['v3_pending_since'],
        strict.rows[path('f1')][policy.SETTLE_UNTIL_FIELD],
    ) == (True, at(5761) + timedelta(minutes=1), at(5761))
    assert (
        strict.rows[path('f2')]['v3_pending'],
        strict.rows[path('f2')]['v3_pending_since'],
        strict.rows[path('f2')][policy.SETTLE_UNTIL_FIELD],
    ) == (True, at(5761) + timedelta(seconds=30), at(5761))

    assert await run(5762) == 'committed'
    (card,) = cards(strict, 'f1')
    assert cards(strict, 'f2') == [card]
    assert card['v3_recording_ids'] == ['f1', 'f2'] and not planner_open(card)
    for rid in ('f1', 'f2'):
        row = strict.rows[path(rid)]
        assert row['v3_pending'] is False
        assert row['v3_pending_since'] is None
        assert row[policy.SETTLE_UNTIL_FIELD] is None


@pytest.mark.asyncio
async def test_permanently_unreadable_sibling_does_not_block_remaining_held_source(strict, monkeypatch):
    def at(seconds):
        return T0 + timedelta(seconds=seconds)

    async def run(seconds):
        return await reconcile_at(
            strict, monkeypatch, at(seconds), loader=lambda *a, **kw: load_pending_page(strict, *a, **kw)
        )

    put(strict, talk('live', at(4415), 600, at(5015)))
    assert await run(5015) == 'committed'
    put(strict, talk('f1', T0, 120, at(5270)))
    assert await run(5270) == 'committed'
    assert await run(5315) == 'committed'
    put(strict, talk('f2', at(121), 120, at(5461)))
    assert await run(5461) == 'committed'
    decode = store.conversations.decode_transcript_segments_verified

    def absent_for_f1(uid, segments, compressed):
        if segments and segments[0].get('id') == 'f1-0':
            raise store.TranscriptBlobAbsent('deleted blob')
        return decode(uid, segments, compressed)

    with monkeypatch.context() as fault:
        fault.setattr(store.conversations, 'decode_transcript_segments_verified', absent_for_f1)
        assert await run(5761) == 'committed'

    (card,) = cards(strict, 'f2')
    assert card['v3_recording_ids'] == ['f2'] and not planner_open(card)
    assert not cards(strict, 'f1')
    for rid in ('f1', 'f2'):
        assert strict.rows[path(rid)]['v3_pending'] is False
        assert strict.rows[path(rid)]['v3_pending_since'] is None
        assert strict.rows[path(rid)][policy.SETTLE_UNTIL_FIELD] is None


@pytest.mark.asyncio
async def test_older_hold_survives_newer_card_leaving_the_page(strict, monkeypatch):
    def at(seconds):
        return T0 + timedelta(seconds=seconds)

    async def run(seconds):
        outcome = await reconcile_at(
            strict, monkeypatch, at(seconds), loader=lambda *a, **kw: load_pending_page(strict, *a, **kw)
        )
        assert outcome == 'committed'

    put(strict, talk('live', at(4415), 600, at(5015)))
    await run(5015)
    put(strict, talk('f1', T0, 120, at(5270)))
    await run(5270)
    assert strict.rows[path('f1')][policy.SETTLE_UNTIL_FIELD] == at(5570)
    await run(5315)
    assert not strict.rows[path('live')]['v3_pending']
    assert 'live' not in load_pending_page(strict, UID)[0]

    # An unrelated empty sync forces a pass after the newer card has left the loaded page.
    put(strict, talk('empty', at(2000), 10, at(5370)))
    await run(5370)
    assert not cards(strict, 'f1')

    put(strict, talk('next', at(5320), 90, at(5420)))
    await run(5420)
    put(strict, talk('f2', at(121), 120, at(5461)))
    await run(5461)
    await run(5570)
    await run(5760)
    assert not cards(strict, 'f1') and not cards(strict, 'f2')
    assert all(strict.rows[path(rid)]['v3_pending_since'] == at(5761) for rid in ('f1', 'f2'))

    await run(5761)
    (card,) = cards(strict, 'f1')
    assert cards(strict, 'f2') == [card]
    assert card['v3_recording_ids'] == ['f1', 'f2'] and not planner_open(card)


def test_settlement_counter_is_exported_by_sync():
    config = yaml.safe_load((Path(__file__).resolve().parents[2] / 'deploy/cloud_run_gmp_sync.yaml').read_text())
    keep = next(rule for rule in config['spec']['endpoints'][0]['metricRelabeling'] if rule['action'] == 'keep')
    assert re.fullmatch(keep['regex'], 'omi_conversations_v3_settle_older_total')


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


@pytest.mark.asyncio
async def test_corrupt_compressed_transcript_clears_pending_and_does_not_block_sibling(strict, monkeypatch):
    # Invalid compressed bytes raise TranscriptSegmentsDecodeError (a ValueError subclass); it must be treated
    # as terminal so F1 clears pending and readable F2 publishes on the first pass at +5761s.
    def at(seconds):
        return T0 + timedelta(seconds=seconds)

    async def run(seconds):
        return await reconcile_at(
            strict, monkeypatch, at(seconds), loader=lambda *a, **kw: load_pending_page(strict, *a, **kw)
        )

    put(strict, talk('live', at(4415), 600, at(5015)))
    assert await run(5015) == 'committed'
    put(strict, talk('f1', T0, 120, at(5270)))
    assert await run(5270) == 'committed'
    assert await run(5315) == 'committed'
    put(strict, talk('f2', at(121), 120, at(5461)))
    assert await run(5461) == 'committed'

    strict.rows[path('f1')]['transcript_segments'] = b'not-valid-zlib'
    strict.rows[path('f1')]['transcript_segments_compressed'] = True

    assert await run(5761) == 'committed'
    (card,) = cards(strict, 'f2')
    assert card['v3_recording_ids'] == ['f2'] and not planner_open(card)
    assert not cards(strict, 'f1')
    for rid in ('f1', 'f2'):
        row = strict.rows[path(rid)]
        assert row['v3_pending'] is False
        assert row['v3_pending_since'] is None
        assert row[policy.SETTLE_UNTIL_FIELD] is None


@pytest.mark.asyncio
async def test_persistent_retryable_failure_stops_blocking_sibling_after_transcript_wait(strict, monkeypatch):
    def at(seconds):
        return T0 + timedelta(seconds=seconds)

    async def run(seconds):
        return await reconcile_at(
            strict, monkeypatch, at(seconds), loader=lambda *a, **kw: load_pending_page(strict, *a, **kw)
        )

    put(strict, talk('live', at(4415), 600, at(5015)))
    assert await run(5015) == 'committed'
    put(strict, talk('f1', T0, 120, at(5270)))
    assert await run(5270) == 'committed'
    assert await run(5315) == 'committed'
    put(strict, talk('f2', at(121), 120, at(5461)))
    assert await run(5461) == 'committed'
    decode = store.conversations.decode_transcript_segments_verified

    def always_fail_f1(uid, segments, compressed):
        if segments and segments[0].get('id') == 'f1-0':
            raise ValueError('persistent transient fault')
        return decode(uid, segments, compressed)

    with monkeypatch.context() as fault:
        fault.setattr(store.conversations, 'decode_transcript_segments_verified', always_fail_f1)
        assert await run(5761) == 'committed'
        assert not cards(strict, 'f2')
        assert await run(5761 + int(policy.TRANSCRIPT_WAIT.total_seconds())) == 'committed'
    (card,) = cards(strict, 'f2')
    assert card['v3_recording_ids'] == ['f2'] and not planner_open(card)


@pytest.mark.asyncio
@pytest.mark.parametrize('variant', ['shared_deadline', 'arrival_stamped_finished_at'])
async def test_f1_read_failure_does_not_suppress_unrelated_talk(strict, monkeypatch, variant):
    # An unrelated talk recorded at +2000s must still publish at +5761s even if it shares F1's settlement
    # deadline or F1's finished_at was arrival-stamped at upload time.
    def at(seconds):
        return T0 + timedelta(seconds=seconds)

    async def run(seconds):
        return await reconcile_at(
            strict, monkeypatch, at(seconds), loader=lambda *a, **kw: load_pending_page(strict, *a, **kw)
        )

    put(strict, talk('live', at(4415), 600, at(5015)))
    assert await run(5015) == 'committed'
    f1_updates = {'finished_at': at(5270)} if variant == 'arrival_stamped_finished_at' else {}
    put(strict, talk('f1', T0, 120, at(5270), **f1_updates))
    assert await run(5270) == 'committed'
    assert await run(5315) == 'committed'
    # A newer live stretch keeps both F1/F2 and the unrelated +2000s talk older when they land.
    put(strict, talk('next', at(5320), 140, at(5460)))
    other_landed = at(5461) if variant == 'shared_deadline' else at(5300)
    put(strict, talk('other', at(2000), 120, other_landed))
    put(strict, talk('f2', at(121), 120, at(5461)))
    assert await run(5461) == 'committed'
    if variant == 'shared_deadline':
        assert strict.rows[path('other')][policy.SETTLE_UNTIL_FIELD] == at(5761)
    else:
        assert strict.rows[path('other')][policy.SETTLE_UNTIL_FIELD] == at(5600)
    assert strict.rows[path('f1')][policy.SETTLE_UNTIL_FIELD] == at(5761)
    assert strict.rows[path('f2')][policy.SETTLE_UNTIL_FIELD] == at(5761)

    decode = store.conversations.decode_transcript_segments_verified

    def fail_for_f1(uid, segments, compressed):
        if segments and segments[0].get('id') == 'f1-0':
            raise ValueError('synthetic transient decode failure')
        return decode(uid, segments, compressed)

    with monkeypatch.context() as fault:
        fault.setattr(store.conversations, 'decode_transcript_segments_verified', fail_for_f1)
        assert await run(5761) == 'committed'

    assert len(cards(strict, 'other')) == 1
    assert not cards(strict, 'f1') and not cards(strict, 'f2')

    assert await run(5762) == 'committed'
    (card,) = cards(strict, 'f1')
    assert cards(strict, 'f2') == [card]
    assert card['v3_recording_ids'] == ['f1', 'f2'] and not planner_open(card)


@pytest.mark.parametrize('pending_limit', [1, 32])
def test_page_boundary_pulls_earlier_captured_held_sibling(monkeypatch, pending_limit):
    from tests.unit.test_conversations_v3_review import MemoryQuery

    def at(seconds):
        return T0 + timedelta(seconds=seconds)

    prefix = f'/users/{UID}/conversations/'
    rows = {}
    for index in range(pending_limit - 1):
        # Earlier unrelated pending sources fill the page ahead of F2.
        start = at(10000 + index * 600)
        rid = f'fill-{index:02d}'
        rows[prefix + rid] = talk(rid, start, 60, at(5000 + index), v3_pending_since=at(5000 + index))
    # F2 lands on the page at index pending_limit - 1; earlier-captured F1 sits past the page boundary.
    rows[prefix + 'f2'] = talk(
        'f2', at(121), 120, at(5461), v3_pending_since=at(5761), **{policy.SETTLE_UNTIL_FIELD: at(5761)}
    )
    rows[prefix + 'z-f1'] = talk(
        'z-f1', T0, 120, at(5270), v3_pending_since=at(5761), **{policy.SETTLE_UNTIL_FIELD: at(5761)}
    )
    monkeypatch.setattr(store, 'account_deletion_blocks_user_work', lambda *a: False)
    monkeypatch.setattr(
        store, 'decode_row', lambda uid, snap: dict(snap.to_dict(), _v3_revision=1) if snap.exists else None
    )

    recordings, _, _ = store.load(UID, pending_limit=pending_limit, firestore_client=MemoryQuery(rows))
    assert 'f2' in recordings and 'z-f1' in recordings
    groups = stretches(list(recordings.values()), at(5761), settle_older=True)
    f_groups = [g for g in groups if outline.group_rids(g) & {'z-f1', 'f2'}]
    assert len(f_groups) == 1 and outline.group_rids(f_groups[0]) == {'z-f1', 'f2'}


def test_page_boundary_with_unreadable_earlier_sibling_defers_f2(monkeypatch):
    from tests.unit.test_conversations_v3_review import MemoryQuery

    def at(seconds):
        return T0 + timedelta(seconds=seconds)

    prefix = f'/users/{UID}/conversations/'
    rows = {
        prefix
        + 'f2': talk('f2', at(121), 120, at(5461), v3_pending_since=at(5761), **{policy.SETTLE_UNTIL_FIELD: at(5761)}),
        prefix
        + 'z-f1': talk('z-f1', T0, 120, at(5270), v3_pending_since=at(5761), **{policy.SETTLE_UNTIL_FIELD: at(5761)}),
    }
    monkeypatch.setattr(store, 'account_deletion_blocks_user_work', lambda *a: False)

    def decode_fail_f1(uid, snap):
        if snap.id == 'z-f1':
            raise ValueError('synthetic transient decode failure')
        return dict(snap.to_dict(), _v3_revision=1) if snap.exists else None

    monkeypatch.setattr(store, 'decode_row', decode_fail_f1)
    recordings, _, _ = store.load(UID, pending_limit=1, firestore_client=MemoryQuery(rows))
    assert 'f2' in recordings and recordings['z-f1'].get('_v3_unreadable_retryable') is True
    eligible = [r for r in recordings.values() if policy.builder_eligible(r)]
    unreadable_held = [r for r in recordings.values() if r.get('_v3_unreadable_retryable')]
    assert stretches(eligible, at(5761), settle_older=True, unreadable_held=unreadable_held) == []
    assert recordings['f2'][outline.SETTLE_UNTIL] == at(5761)


def test_page_boundary_at_source_limit_marks_f2_deferred(monkeypatch):
    from tests.unit.test_conversations_v3_review import MemoryQuery

    def at(seconds):
        return T0 + timedelta(seconds=seconds)

    prefix = f'/users/{UID}/conversations/'
    rows = {
        prefix
        + 'f2': talk('f2', at(121), 120, at(5461), v3_pending_since=at(5761), **{policy.SETTLE_UNTIL_FIELD: at(5761)}),
        prefix
        + 'z-f1': talk('z-f1', T0, 120, at(5270), v3_pending_since=at(5761), **{policy.SETTLE_UNTIL_FIELD: at(5761)}),
    }
    monkeypatch.setattr(store, 'account_deletion_blocks_user_work', lambda *a: False)
    monkeypatch.setattr(store, 'SOURCE_LIMIT', 1)
    monkeypatch.setattr(
        store, 'decode_row', lambda uid, snap: dict(snap.to_dict(), _v3_revision=1) if snap.exists else None
    )

    recordings, _, _ = store.load(UID, pending_limit=1, firestore_client=MemoryQuery(rows))
    assert list(recordings) == ['f2']
    assert recordings['f2'].get(outline.UNLOADED_PENDING_SIBLING) is True
    assert stretches(list(recordings.values()), at(5761), settle_older=True) == []
    assert recordings['f2'][outline.SETTLE_UNTIL] == at(5761)


@pytest.mark.asyncio
@pytest.mark.parametrize('pending_limit', [1, 32])
async def test_retryable_unreadable_rotates_behind_healthy_queue(strict, monkeypatch, pending_limit):
    from tests.unit.test_conversations_v3_review import MemoryQuery

    def at(seconds):
        return T0 + timedelta(seconds=seconds)

    # Seed retryable unreadable recording(s) filling the entire page ahead of F2 and an unrelated talk.
    for index in range(pending_limit):
        rid = 'f1' if index == 0 else f'bad-{index:02d}'
        start = T0 if index == 0 else at(-7200 - index * 600)
        put(
            strict,
            talk(
                rid,
                start,
                120,
                at(5270 + index),
                v3_pending_since=at(5270 + index),
                last_speech_at=start + timedelta(seconds=118),
                **({policy.SETTLE_UNTIL_FIELD: at(5761)} if index == 0 else {}),
            ),
        )
    put(
        strict,
        talk('other', at(2000), 120, at(5350), v3_pending_since=at(5350), **{policy.SETTLE_UNTIL_FIELD: at(5600)}),
    )
    put(
        strict,
        talk('f2', at(121), 120, at(5461), v3_pending_since=at(5461), **{policy.SETTLE_UNTIL_FIELD: at(5761)}),
    )

    def memory_view():
        return MemoryQuery({'/' + '/'.join(k): v for k, v in strict.rows.items()})

    def real_loader(uid, **kw):
        kw['pending_limit'] = pending_limit
        kw['firestore_client'] = memory_view()
        recordings, existing, cache = store.load(uid, **kw)
        for row in recordings.values():
            row['_v3_revision'] = 1
        for row in existing.values():
            row['_v3_revision'] = 1
        return recordings, existing, cache

    orig_has_pending = service.has_pending

    def real_has_pending(uid, deferred=(), due_at=None):
        with monkeypatch.context() as ctx:
            ctx.setattr(store, 'get_firestore_client', memory_view)
            return orig_has_pending(uid, deferred, due_at)

    decode = store.conversations.decode_transcript_segments_verified

    def fail_unreadable(uid, segments, compressed):
        if segments and (segments[0].get('id', '').startswith('f1-') or segments[0].get('id', '').startswith('bad-')):
            raise ValueError('synthetic transient decode failure')
        return decode(uid, segments, compressed)

    monkeypatch.setattr(store, 'account_deletion_blocks_user_work', lambda *a: False)

    async def run(seconds):
        with monkeypatch.context() as ctx:
            # Intercept reconcile_at's stubbing of has_pending by wrapping service.reconcile once.
            real_reconcile = service.reconcile

            async def wrapped_reconcile(*args, **kwargs):
                ctx.setattr(service, 'has_pending', real_has_pending)
                return await real_reconcile(*args, **kwargs)

            ctx.setattr(service, 'reconcile', wrapped_reconcile)
            return await reconcile_at(strict, ctx, at(seconds), loader=real_loader)

    with monkeypatch.context() as fault:
        fault.setattr(store.conversations, 'decode_transcript_segments_verified', fail_unreadable)
        assert await run(5761) == 'committed'
        # Even with a full page of retryable failures, the unrelated talk publishes immediately and F2 stays held.
        assert len(cards(strict, 'other')) == 1
        assert not cards(strict, 'f2')
        assert strict.rows[path('f1')]['v3_pending_since'] == at(5761) + timedelta(minutes=1)

        # Past deadline + TRANSCRIPT_WAIT, F2 must publish instead of being starved by persistent unreadable F1.
        assert await run(6661) == 'committed'
        (f2_card,) = cards(strict, 'f2')
        assert f2_card['v3_recording_ids'] == ['f2'] and not planner_open(f2_card)
        assert strict.rows[path('f1')]['v3_pending'] is True


@pytest.mark.parametrize('pending_limit,earlier_count', [(1, 34), (32, 65)])
def test_capture_order_query_truncation_marks_f2_unloaded_sibling(monkeypatch, pending_limit, earlier_count):
    from tests.unit.test_conversations_v3_review import MemoryQuery

    def at(seconds):
        return T0 + timedelta(seconds=seconds)

    prefix = f'/users/{UID}/conversations/'
    rows = {}
    # Place `earlier_count` pending captures in [T0 - 6000s, T0 - 10s] so the ascending capture-order
    # query exhausts its limit before reaching healthy F1 at T0.
    for index in range(earlier_count):
        rid = f'early-{index:03d}'
        start = at(-6000 + index * 60)
        rows[prefix + rid] = talk(rid, start, 30, at(5800 + index), v3_pending_since=at(5800 + index))
    for index in range(pending_limit - 1):
        rid = f'fill-{index:02d}'
        start = at(10000 + index * 600)
        rows[prefix + rid] = talk(rid, start, 60, at(5000 + index), v3_pending_since=at(5000 + index))
    rows[prefix + 'f2'] = talk(
        'f2', at(121), 120, at(5461), v3_pending_since=at(5761), **{policy.SETTLE_UNTIL_FIELD: at(5761)}
    )
    rows[prefix + 'z-f1'] = talk(
        'z-f1', T0, 120, at(5270), v3_pending_since=at(5900), **{policy.SETTLE_UNTIL_FIELD: at(5761)}
    )
    monkeypatch.setattr(store, 'account_deletion_blocks_user_work', lambda *a: False)
    monkeypatch.setattr(
        store, 'decode_row', lambda uid, snap: dict(snap.to_dict(), _v3_revision=1) if snap.exists else None
    )

    recordings, _, _ = store.load(UID, pending_limit=pending_limit, firestore_client=MemoryQuery(rows))
    assert 'f2' in recordings and 'z-f1' not in recordings
    assert recordings['f2'].get(outline.UNLOADED_PENDING_SIBLING) is True
    f2_groups = [
        g for g in stretches(list(recordings.values()), at(5761), settle_older=True) if 'f2' in outline.group_rids(g)
    ]
    assert f2_groups == []
    assert recordings['f2'][outline.SETTLE_UNTIL] == at(5761)


@pytest.mark.asyncio
async def test_arrival_stamped_unreadable_f1_uses_last_speech_at_for_overlap(strict, monkeypatch):
    def at(seconds):
        return T0 + timedelta(seconds=seconds)

    async def run(seconds):
        return await reconcile_at(
            strict, monkeypatch, at(seconds), loader=lambda *a, **kw: load_pending_page(strict, *a, **kw)
        )

    # Arrival-stamped F1 has finished_at == arrival (+5400s), no recorded_end/audio_files,
    # and last_speech_at == +598s, while F2 starts at +601s and unrelated talk starts at +2000s.
    f1 = talk('f1', T0, 600, at(5270), finished_at=at(5400), last_speech_at=at(598))
    assert outline.capture_span_without_transcript(f1, LOCK) == (T0, at(598))
    put(strict, talk('live', at(4415), 600, at(5015)))
    assert await run(5015) == 'committed'
    put(strict, f1)
    assert await run(5270) == 'committed'
    put(strict, talk('other', at(2000), 120, at(5300)))
    assert await run(5300) == 'committed'
    assert await run(5315) == 'committed'
    put(strict, talk('f2', at(601), 120, at(5461)))
    assert await run(5461) == 'committed'

    decode = store.conversations.decode_transcript_segments_verified

    def fail_for_f1(uid, segments, compressed):
        if segments and segments[0].get('id') == 'f1-0':
            raise ValueError('synthetic transient decode failure')
        return decode(uid, segments, compressed)

    with monkeypatch.context() as fault:
        fault.setattr(store.conversations, 'decode_transcript_segments_verified', fail_for_f1)
        assert await run(5761) == 'committed'

    # F2 must stay held (not published alone) while unrelated talk publishes immediately.
    assert not cards(strict, 'f1') and not cards(strict, 'f2')
    assert len(cards(strict, 'other')) == 1

    # Recovery combines F1 and F2 cleanly into one card.
    assert await run(5762) == 'committed'
    (card,) = cards(strict, 'f1')
    assert cards(strict, 'f2') == [card]
    assert card['v3_recording_ids'] == ['f1', 'f2'] and not planner_open(card)


@pytest.mark.asyncio
@pytest.mark.parametrize('f1_in_sibling_query', [False, True])
async def test_object_lake_fetch_outage_rotates_without_aborting_pass(strict, monkeypatch, f1_in_sibling_query):
    import json
    from database import transcript_pointer
    from tests.unit.test_conversations_v3_review import MemoryQuery

    object_lake = transcript_pointer.object_lake

    def at(seconds):
        return T0 + timedelta(seconds=seconds)

    f1 = talk('f1', T0, 120, at(5270))
    f1_segments = f1['transcript_segments']
    digest = 'a' * 64
    pointer = object_lake.LakeObjectRef(
        'test-bucket',
        f'r1/spaces/{UID}/transcript/f1/{digest}',
        digest,
        256,
        'transcript',
        1,
    ).to_pointer_dict()
    f1['transcript_segments'] = pointer
    f1['v3_pending_since'] = at(5765 if f1_in_sibling_query else 5700)
    f1[policy.SETTLE_UNTIL_FIELD] = at(5761)
    put(strict, f1)
    put(
        strict,
        talk(
            'f2',
            at(121),
            120,
            at(5461),
            v3_pending_since=at(5700 if f1_in_sibling_query else 5760),
            **{policy.SETTLE_UNTIL_FIELD: at(5761)},
        ),
    )
    put(strict, talk('other', at(2000), 120, at(5300), v3_pending_since=at(5750)))

    def memory_view():
        return MemoryQuery({'/' + '/'.join(k): v for k, v in strict.rows.items()})

    def real_loader(uid, **kw):
        kw['pending_limit'] = 1
        kw['firestore_client'] = memory_view()
        recordings, existing, cache = store.load(uid, **kw)
        for row in recordings.values():
            row['_v3_revision'] = 1
        for row in existing.values():
            row['_v3_revision'] = 1
        return recordings, existing, cache

    orig_has_pending = service.has_pending

    def real_has_pending(uid, deferred=(), due_at=None):
        with monkeypatch.context() as ctx:
            ctx.setattr(store, 'get_firestore_client', memory_view)
            return orig_has_pending(uid, deferred, due_at)

    lake_outage = {'down': True}

    def fake_get_space_object(ref):
        if lake_outage['down']:
            raise object_lake.LakeFetchError('simulated object-lake outage')
        return json.dumps(f1_segments).encode('utf-8')

    monkeypatch.setattr(store, 'account_deletion_blocks_user_work', lambda *a: False)
    monkeypatch.setattr(transcript_pointer.config, 'read_enabled', lambda: True)
    monkeypatch.setattr(transcript_pointer.config, 'bucket', lambda: 'test-bucket')
    monkeypatch.setattr(object_lake, 'get_space_object', fake_get_space_object)

    async def run(seconds):
        with monkeypatch.context() as ctx:
            real_reconcile = service.reconcile

            async def wrapped_reconcile(*args, **kwargs):
                ctx.setattr(service, 'has_pending', real_has_pending)
                return await real_reconcile(*args, **kwargs)

            ctx.setattr(service, 'reconcile', wrapped_reconcile)
            return await reconcile_at(strict, ctx, at(seconds), loader=real_loader)

    assert await run(5761) == 'committed'
    # Lake outage must not abort reconcile: F1 rotates, unrelated talk publishes, F2 stays held.
    assert len(cards(strict, 'other')) == 1
    assert not cards(strict, 'f2')
    assert strict.rows[path('f1')]['v3_pending'] is True
    assert strict.rows[path('f1')]['v3_pending_since'] > at(5761)

    lake_outage['down'] = False
    # Retry at +5821s once lake recovers: F1 and F2 reunite into a single published card.
    assert await run(5821) == 'committed'
    (card,) = cards(strict, 'f1')
    assert cards(strict, 'f2') == [card]
    assert card['v3_recording_ids'] == ['f1', 'f2'] and not planner_open(card)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'pending_limit,failure_count,expected_wakes',
    [(1, 3, 1), (1, 4, 2), (32, 65, 1), (32, 97, 2)],
)
async def test_expired_retryable_failures_do_not_requeue_every_minute(
    strict, monkeypatch, pending_limit, failure_count, expected_wakes
):
    from tests.unit.test_conversations_v3_review import MemoryQuery

    def at(seconds):
        return T0 + timedelta(seconds=seconds)

    for index in range(failure_count):
        rid = f'bad-{index:03d}'
        put(
            strict,
            talk(
                rid,
                at(index * 60),
                30,
                at(5270),
                v3_pending_since=at(5270 + index),
            ),
        )

    def memory_view():
        return MemoryQuery({'/' + '/'.join(k): v for k, v in strict.rows.items()})

    def real_loader(uid, **kw):
        kw['pending_limit'] = pending_limit
        kw['firestore_client'] = memory_view()
        recordings, existing, cache = store.load(uid, **kw)
        for row in recordings.values():
            row['_v3_revision'] = 1
        for row in existing.values():
            row['_v3_revision'] = 1
        return recordings, existing, cache

    orig_has_pending = service.has_pending

    def real_has_pending(uid, deferred=(), due_at=None):
        with monkeypatch.context() as ctx:
            ctx.setattr(store, 'get_firestore_client', memory_view)
            return orig_has_pending(uid, deferred, due_at)

    def fail_all(uid, segments, compressed):
        raise ValueError('synthetic persistent retryable decode failure')

    monkeypatch.setattr(store, 'account_deletion_blocks_user_work', lambda *a: False)
    monkeypatch.setattr(store.conversations, 'decode_transcript_segments_verified', fail_all)

    wakes_run = 0
    next_wake = at(9361)
    while next_wake is not None and wakes_run < 5:
        wakes_run += 1
        enqueued = []
        with monkeypatch.context() as ctx:
            real_reconcile = service.reconcile

            async def wrapped_reconcile(*args, **kwargs):
                ctx.setattr(service, 'has_pending', real_has_pending)
                ctx.setattr(service, 'enqueue', lambda uid, **kw: enqueued.append(kw))
                return await real_reconcile(*args, **kwargs)

            ctx.setattr(service, 'reconcile', wrapped_reconcile)
            assert await reconcile_at(strict, ctx, next_wake, loader=real_loader) == 'committed'
        next_wake = min((item['at'] for item in enqueued if item.get('at')), default=None)

    assert wakes_run == expected_wakes
    assert next_wake is None
    assert all(
        strict.rows[path(f'bad-{i:03d}')]['v3_pending_since'] >= at(9361) + policy.TRANSCRIPT_WAIT
        for i in range(failure_count)
    )


@pytest.mark.asyncio
async def test_repaired_speech_after_all_future_failure_page_clamps_queue_and_publishes_immediately(
    strict, monkeypatch
):
    from database import conversations as conversations_db
    from tests.unit.test_conversations_v3_review import MemoryQuery

    def at(seconds):
        return T0 + timedelta(seconds=seconds)

    for index in range(33):
        rid = f'bad-{index:03d}'
        put(strict, talk(rid, at(index * 600), 60, at(5270), v3_pending_since=at(5270 + index)))

    def memory_view():
        return MemoryQuery({'/' + '/'.join(k): v for k, v in strict.rows.items()})

    def real_loader(uid, **kw):
        kw['pending_limit'] = 32
        kw['firestore_client'] = memory_view()
        recordings, existing, cache = store.load(uid, **kw)
        for row in recordings.values():
            row['_v3_revision'] = 1
        for row in existing.values():
            row['_v3_revision'] = 1
        return recordings, existing, cache

    orig_has_pending = service.has_pending

    def real_has_pending(uid, deferred=(), due_at=None):
        with monkeypatch.context() as ctx:
            ctx.setattr(store, 'get_firestore_client', memory_view)
            return orig_has_pending(uid, deferred, due_at)

    broken = {f'bad-{i:03d}' for i in range(33)}
    decode = store.conversations.decode_transcript_segments_verified

    def fail_broken(uid, segments, compressed):
        if segments and segments[0].get('id', '').rsplit('-', 1)[0] in broken:
            raise ValueError('synthetic transient decode failure')
        return decode(uid, segments, compressed)

    monkeypatch.setattr(store, 'account_deletion_blocks_user_work', lambda *a: False)
    monkeypatch.setattr(store.conversations, 'decode_transcript_segments_verified', fail_broken)

    async def run(seconds):
        enqueued = []
        with monkeypatch.context() as ctx:
            real_reconcile = service.reconcile

            async def wrapped_reconcile(*args, **kwargs):
                ctx.setattr(service, 'has_pending', real_has_pending)
                ctx.setattr(service, 'enqueue', lambda uid, **kw: enqueued.append(kw))
                return await real_reconcile(*args, **kwargs)

            ctx.setattr(service, 'reconcile', wrapped_reconcile)
            outcome = await reconcile_at(strict, ctx, at(seconds), loader=real_loader)
        return outcome, enqueued

    # Rotate all 33 expired failures to +15m with zero follow-up tasks.
    outcome, enqueued = await run(9361)
    assert outcome == 'committed' and enqueued == []
    assert strict.rows[path('bad-032')]['v3_pending_since'] == at(9361) + policy.TRANSCRIPT_WAIT

    # Repair bad-032 via update_conversation_segments at +9362s: its queue timestamp must clamp to <= +9362s.
    broken.remove('bad-032')
    repaired_segments = [
        *strict.rows[path('bad-032')]['transcript_segments'],
        {'id': 'bad-032-repair', 'text': 'repaired speech now readable ' * 4, 'start': 61.0, 'end': 70.0},
    ]

    from datetime import datetime as _dt

    class _FrozenDateTime(_dt):
        @classmethod
        def now(cls, tz=None):
            return at(9362)

    with monkeypatch.context() as ctx:
        ctx.setattr(conversations_db, 'datetime', _FrozenDateTime)
        ctx.setattr(conversations_db, '_prepare_conversation_for_write', lambda payload, *a, **kw: payload)
        ctx.setattr(conversations_db, '_decode_transcript_segments_strict', lambda uid, raw, compressed: list(raw))
        conversations_db.update_conversation_segments(UID, 'bad-032', repaired_segments, firestore_client=strict)

    assert strict.rows[path('bad-032')]['v3_pending'] is True
    assert strict.rows[path('bad-032')]['v3_pending_since'] == at(9362)

    # Reconcile at +9362s must process bad-032 immediately rather than stalling behind the 32 future failures.
    outcome, enqueued = await run(9362)
    assert outcome == 'committed'
    assert len(cards(strict, 'bad-032')) == 1
    assert strict.rows[path('bad-032')]['v3_pending'] is False
    # Only the newly opened card's lock wake may be scheduled, never a 1-minute failure-loop wake.
    assert all(item['at'] > at(9362) + timedelta(minutes=1) for item in enqueued)

    # mark_pending must also clamp a future v3_pending_since back to <= now.
    with monkeypatch.context() as ctx:
        ctx.setattr(store, 'datetime', _FrozenDateTime)
        assert store.mark_pending(UID, 'bad-000', firestore_client=strict) is True
    assert strict.rows[path('bad-000')]['v3_pending_since'] == at(9362)


@pytest.mark.asyncio
async def test_repair_during_reconcile_of_rotated_unreadable_source_still_schedules_followup(strict, monkeypatch):
    from tests.unit.test_conversations_v3_review import MemoryQuery

    def at(seconds):
        return T0 + timedelta(seconds=seconds)

    for index in range(33):
        rid = f'bad-{index:03d}'
        put(strict, talk(rid, at(index * 600), 60, at(5270), v3_pending_since=at(5270 + index)))

    def memory_view():
        return MemoryQuery({'/' + '/'.join(k): v for k, v in strict.rows.items()})

    def real_loader(uid, **kw):
        kw['pending_limit'] = 32
        kw['firestore_client'] = memory_view()
        recordings, existing, cache = store.load(uid, **kw)
        for row in recordings.values():
            row['_v3_revision'] = 1
        for row in existing.values():
            row['_v3_revision'] = 1
        return recordings, existing, cache

    broken = {f'bad-{i:03d}' for i in range(33)}
    decode = store.conversations.decode_transcript_segments_verified

    def fail_broken(uid, segments, compressed):
        if segments and segments[0].get('id', '').rsplit('-', 1)[0] in broken:
            raise ValueError('synthetic transient decode failure')
        return decode(uid, segments, compressed)

    monkeypatch.setattr(store, 'account_deletion_blocks_user_work', lambda *a: False)
    monkeypatch.setattr(store.conversations, 'decode_transcript_segments_verified', fail_broken)

    orig_has_pending = service.has_pending
    pending_checks = 0

    def repair_before_second_check(uid, deferred=(), due_at=None):
        nonlocal pending_checks
        pending_checks += 1
        if pending_checks == 2:
            # Repair bad-000 after Pass 0 rotated it and right before Pass 1's pending check
            # (simulating an in-minute append whose Cloud Tasks wake was deduplicated).
            broken.remove('bad-000')
            strict.rows[path('bad-000')]['v3_pending_since'] = at(9361)
        with monkeypatch.context() as ctx:
            ctx.setattr(store, 'get_firestore_client', memory_view)
            return orig_has_pending(uid, deferred, due_at)

    enqueued = []
    with monkeypatch.context() as ctx:
        real_reconcile = service.reconcile

        async def wrapped_reconcile(*args, **kwargs):
            ctx.setattr(service, 'has_pending', repair_before_second_check)
            ctx.setattr(service, 'enqueue', lambda uid, **kw: enqueued.append(kw))
            return await real_reconcile(*args, **kwargs)

        ctx.setattr(service, 'reconcile', wrapped_reconcile)
        outcome = await reconcile_at(strict, ctx, at(9361), loader=real_loader)

    assert outcome == 'committed'
    assert pending_checks == 3
    assert len(cards(strict, 'bad-000')) == 1
    assert strict.rows[path('bad-000')]['v3_pending'] is False
    # All un-repaired failures remain rotated into the future with no 1-minute failure-loop wake.
    assert all(item['at'] > at(9361) + timedelta(minutes=1) for item in enqueued)


@pytest.mark.asyncio
async def test_named_finish_clamps_future_pending_since_ahead_of_failure_page(strict, monkeypatch):
    from database import conversations_v3_live as live_store
    from tests.unit.test_conversations_v3_review import MemoryQuery
    from utils.conversations.v3.live import due_pending_since

    def at(seconds):
        return T0 + timedelta(seconds=seconds)

    # Verify due_pending_since preserves earlier pending times and clamps future retries to now.
    assert due_pending_since(at(5000), at(9362)) == at(5000)
    assert due_pending_since(at(10261), at(9362)) == at(9362)
    assert due_pending_since(None, at(9362)) == at(9362)

    for index in range(33):
        rid = f'bad-{index:03d}'
        put(
            strict,
            talk(
                rid,
                at(index * 60),
                60,
                at(5270),
                created_at=at(index * 60),
                has_content=True,
                v3_pending_since=at(9361) + policy.TRANSCRIPT_WAIT + timedelta(seconds=index),
            ),
        )

    # Window-tail Finish cut writer must also clamp future v3_pending_since.
    window = {'id': 'win-0', 'finished_at': at(60)}
    outcome, cut_rid, patch = live_store._window_tail_plan(
        strict, None, UID, window, 'win-0', 'bad-000', strict.rows[path('bad-000')], at(9362)
    )
    assert outcome == 'cut' and cut_rid == 'bad-000'
    assert patch is not None and patch['v3_pending_since'] == at(9362)

    # Make the 33rd rotated recording readable and run named Finish on it.
    broken = {f'bad-{i:03d}' for i in range(32)}
    decode = store.conversations.decode_transcript_segments_verified

    def fail_broken(uid, segments, compressed):
        if segments and segments[0].get('id', '').rsplit('-', 1)[0] in broken:
            raise ValueError('synthetic transient decode failure')
        return decode(uid, segments, compressed)

    monkeypatch.setattr(store, 'account_deletion_blocks_user_work', lambda *a: False)
    monkeypatch.setattr(store.conversations, 'decode_transcript_segments_verified', fail_broken)

    tx = strict.transaction()
    coll = strict.collection('users').document(UID).collection('conversations')
    finish_outcome, _ = live_store._finish_capture(
        strict, tx, coll, UID, 'bad-032', strict.rows[path('bad-032')], at(9362)
    )
    assert finish_outcome == 'recording_cut'
    assert strict.rows[path('bad-032')]['v3_manual_end'] is True
    assert strict.rows[path('bad-032')]['v3_pending_since'] == at(9362)

    def memory_view():
        return MemoryQuery({'/' + '/'.join(k): v for k, v in strict.rows.items()})

    def real_loader(uid, **kw):
        kw['pending_limit'] = 32
        kw['firestore_client'] = memory_view()
        recordings, existing, cache = store.load(uid, **kw)
        for row in recordings.values():
            row['_v3_revision'] = 1
        for row in existing.values():
            row['_v3_revision'] = 1
        return recordings, existing, cache

    orig_has_pending = service.has_pending

    def real_has_pending(uid, deferred=(), due_at=None):
        with monkeypatch.context() as ctx:
            ctx.setattr(store, 'get_firestore_client', memory_view)
            return orig_has_pending(uid, deferred, due_at)

    enqueued = []
    with monkeypatch.context() as ctx:
        real_reconcile = service.reconcile

        async def wrapped_reconcile(*args, **kwargs):
            ctx.setattr(service, 'has_pending', real_has_pending)
            ctx.setattr(service, 'enqueue', lambda uid, **kw: enqueued.append(kw))
            return await real_reconcile(*args, **kwargs)

        ctx.setattr(service, 'reconcile', wrapped_reconcile)
        reconcile_outcome = await reconcile_at(strict, ctx, at(9362), loader=real_loader)

    assert reconcile_outcome == 'committed'
    published = cards(strict, 'bad-032')
    assert len(published) == 1
    assert published[0]['status'] == 'processing'
    assert not published[0].get('v3_unlocked')
    assert strict.rows[path('bad-032')]['v3_pending'] is False
    assert enqueued == []


@pytest.mark.asyncio
async def test_transient_lake_fault_on_unlocked_preview_skips_owner_backoff_and_recovers_at_60s(strict, monkeypatch):
    from database.transcript_pointer import TranscriptBlobAbsent, TranscriptPointerFetchError
    from tests.unit.test_conversations_v3_review import MemoryQuery

    def at(seconds):
        return T0 + timedelta(seconds=seconds)

    # Seed an unlocked preview under custom timing and an unrelated healthy pending recording.
    put(strict, talk('preview-src', at(0), 60, at(60), v3_pending=False, v3_pending_since=None))
    put(strict, talk('healthy-src', at(1800), 60, at(1860), v3_pending=True, v3_pending_since=at(1860)))
    preview_id = 'preview-win'
    strict.rows[path(preview_id)] = {
        'id': preview_id,
        'v3_derived': True,
        'v3_unlocked': True,
        'status': 'in_progress',
        'tile_state': 'live',
        'started_at': at(0),
        'finished_at': at(60),
        'v3_recording_ids': ['preview-src'],
        'transcript_segments': list(strict.rows[path('preview-src')]['transcript_segments']),
    }
    strict.rows[path('preview-src')]['claims'] = [{'conversation_id': preview_id, 'start': at(0), 'end': at(60)}]
    strict.rows[('users', UID, 'conversation_v3_leases', 'builder')] = {'unlocked_ids': [preview_id]}

    def memory_view():
        return MemoryQuery({'/' + '/'.join(k): v for k, v in strict.rows.items()})

    def real_loader(uid, **kw):
        kw['pending_limit'] = 32
        kw['firestore_client'] = memory_view()
        recordings, existing, cache = store.load(uid, **kw)
        for row in recordings.values():
            row['_v3_revision'] = 1
        for row in existing.values():
            row['_v3_revision'] = 1
        return recordings, existing, cache

    lake_down = True
    decode = store.conversations.decode_transcript_segments_verified

    def flaky_lake(uid, segments, compressed):
        if lake_down and segments and segments[0].get('id', '').startswith('preview-src-'):
            raise TranscriptPointerFetchError('synthetic transient object-lake outage')
        return decode(uid, segments, compressed)

    monkeypatch.setattr(store, 'account_deletion_blocks_user_work', lambda *a: False)
    monkeypatch.setattr(store.conversations, 'decode_transcript_segments_verified', flaky_lake)

    # First pass during the transient lake outage: preview survives, no 5m owner backoff, +60s retry scheduled.
    enqueued = []
    with monkeypatch.context() as ctx:
        real_reconcile = service.reconcile

        async def wrapped_reconcile(*args, **kwargs):
            ctx.setattr(service, 'enqueue', lambda uid, **kw: enqueued.append(kw))
            return await real_reconcile(*args, **kwargs)

        ctx.setattr(service, 'reconcile', wrapped_reconcile)
        ctx.setattr(
            store,
            'record_blocked',
            lambda *a, **kw: pytest.fail('transient lake fetch must not enter deterministic owner backoff'),
        )
        outcome = await reconcile_at(strict, ctx, at(1865), loader=real_loader)

    assert outcome == 'raced'
    assert strict.rows[path(preview_id)]['v3_unlocked'] is True
    assert not strict.rows[path(preview_id)].get('deleted')
    assert strict.rows[('users', UID, 'conversation_v3_leases', 'builder')].get('v3_backoff_until') is None
    assert len(enqueued) == 1 and enqueued[0]['at'] == at(1865) + service.RACE_RETRY

    # Restore the lake and retry at +60s: must commit immediately (not backoff) and publish healthy speech.
    lake_down = False
    with monkeypatch.context() as ctx:
        ctx.setattr(service, 'enqueue', lambda uid, **kw: None)
        outcome = await reconcile_at(strict, ctx, at(1925), loader=real_loader)

    assert outcome == 'committed'
    assert len(cards(strict, 'healthy-src')) == 1
    assert strict.rows[path('healthy-src')]['v3_pending'] is False

    # A permanent decode error (TranscriptBlobAbsent) on a preview source still raises recording_decode_unavailable.
    strict.rows[path(preview_id)]['v3_unlocked'] = True
    strict.rows[('users', UID, 'conversation_v3_leases', 'builder')]['unlocked_ids'] = [preview_id]

    def permanent_absent(uid, segments, compressed):
        if segments and segments[0].get('id', '').startswith('preview-src-'):
            raise TranscriptBlobAbsent('synthetic absent blob')
        return decode(uid, segments, compressed)

    monkeypatch.setattr(store.conversations, 'decode_transcript_segments_verified', permanent_absent)
    with pytest.raises(store.Conflict, match='recording_decode_unavailable'):
        store.load(UID, pending_limit=32, firestore_client=memory_view())
