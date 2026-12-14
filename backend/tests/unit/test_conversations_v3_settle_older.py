"""An older stretch of synced files nothing has placed yet waits while its speech settles (``outline._settle_older``).

Only the newest stretch may stay open, so every older one finishes at once. Device sync delivers a device's older
talk file by file, often while newer speech from that device already exists: each file's stretch then finished on
arrival and the next file, landing a minute later, became a second card. Such a stretch now waits its own lock
delay after landing, as the newest stretch does; every other capture keeps main's schedule. The multi-pass replays
run the real ``service.reconcile`` and projection commit on the strict Firestore rows. Synthetic rows only.
"""

from datetime import datetime, timedelta
from pathlib import Path
import re

import pytest
import yaml

from database import conversations_v3 as store
from database.transcript_pointer import TranscriptPointerFetchError, TranscriptSegmentsDecodeError
from utils.conversations.v3 import SIBLING_READS, outline, policy, preview_wakes, service, triggers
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


@pytest.fixture(autouse=True)
def settle_older_owners(monkeypatch):
    """Every owner is on the allowlist here (CONVERSATIONS_V3_SETTLE_OLDER_OWNERS); the flag-off tests clear it. The
    hold mechanics are replayed with the sync window at the lock delay (#26771's wait); the 10-minute window is covered
    in test_conversations_v3_settle_sync_window.py."""
    monkeypatch.setenv('CONVERSATIONS_V3_SETTLE_OLDER_OWNERS', '*')
    # The allowlist is what these tests exercise: CONVERSATIONS_V3_SETTLE_OLDER_DEFAULT (on) would list everyone.
    monkeypatch.setenv('CONVERSATIONS_V3_SETTLE_OLDER_DEFAULT', 'off')
    monkeypatch.setattr(policy, 'SETTLE_OLDER_SYNC_WINDOW', LOCK)


DEVICE, OTHER_DEVICE = 'ios_0123abcd', 'android_89abcdef'


def talk(rid, start, seconds, landed, **updates):
    """A capture of ``seconds`` of speech from ``start`` on the owner's device, its speech landed at ``landed``."""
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
        'client_device_id': DEVICE,
        **updates,
    }


def synced(rid, start, seconds, landed, **updates):
    """A file of the device's backlog delivered by device sync (sync intake stamps its content revision)."""
    return talk(rid, start, seconds, landed, **{'sync_content_revision': 1, **updates})


def timezone_utc():
    from datetime import timezone

    return timezone.utc


def stretches(members, now, **kwargs):
    kwargs.setdefault('lock_delay', LOCK)
    kwargs.setdefault('settle_on_landing', True)
    return outline.stretches(members, now, **kwargs)


def test_an_older_unplaced_stretch_waits_its_lock_delay_after_landing():
    first = synced('f1', T0, 120, ARRIVAL)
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
    first = synced('f1', T0, 120, ARRIVAL)
    second = synced('f2', T0 + timedelta(seconds=121), 120, ARRIVAL + timedelta(seconds=60))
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
    [
        'placed',
        'shared',
        'manual_end',
        'settled',
        'recent_speech',
        'live_capture',
        'live_target',
        'other_device',
        'no_device',
    ],
)
def test_main_plans_the_older_stretch_whenever_it_is_not_an_unplaced_settling_one(case):
    first = synced('f1', T0, 120, ARRIVAL)
    newer = talk('live', ARRIVAL - timedelta(minutes=10), 590, ARRIVAL, status='in_progress')
    now = ARRIVAL + timedelta(seconds=5)
    if case == 'recent_speech':
        # Synced speech a silence before newer speech, under a lock delay longer than that silence (custom timing):
        # its speech clock has not settled either, so it is not late speech and main finishes it.
        first = synced('f1', ARRIVAL - timedelta(minutes=20), 120, ARRIVAL - timedelta(minutes=18))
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
    elif case == 'live_capture':
        # A capture whose transcript lands late (a batch or rotation) is not device sync's backlog.
        first.pop('sync_content_revision')
    elif case == 'live_target':
        # Sync extended a live capture: still that live capture.
        first['sync_live_target'] = True
    elif case == 'other_device':
        # Only another device spoke since: nothing relates the older talk to the newer speech.
        newer['client_device_id'] = OTHER_DEVICE
    elif case == 'no_device':
        first['client_device_id'] = None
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
        first = synced('f1', T0, 120, ARRIVAL, v3_manual_end=True)
        second = synced('f2', T0 + timedelta(seconds=121), 120, ARRIVAL)
    else:
        # The window cap cuts the older talk at its first line 30 minutes in.
        first = synced('f1', T0, 1780, ARRIVAL)
        second = synced('f2', T0 + timedelta(seconds=1800), 600, ARRIVAL)
        kwargs['max_window'] = timedelta(minutes=30)
    groups = stretches([first, second, newer], ARRIVAL + timedelta(seconds=5), settle_older=True, **kwargs)
    assert [outline.group_rids(group) for group in groups] == [{'f1'}, {'f2'}, {'live'}]
    assert groups[0]['finished'] and groups[1]['finished']
    assert outline.SETTLE_UNTIL not in first and outline.SETTLE_UNTIL not in second


def test_its_own_recording_growing_before_its_lines_keeps_the_hold():
    # Prod Dec 2 2026: a talk synced as two abutting files into one recording. F1 was held; F2 then landed, growing
    # the recording's capture end to F2's end before F2's lines were planned. That own extent counted as recorded
    # silence after F1's lines, so F1 alone became a finished card and F2 a second one. A two-minute silence gap
    # (the owner's timing): F2's two minutes reach F1's lines' end plus the gap.
    gap = timedelta(seconds=120)
    first = synced('f1', T0, 120, ARRIVAL)
    newer = talk('live', ARRIVAL - timedelta(minutes=10), 590, ARRIVAL, status='in_progress')
    (group,) = stretches([first, newer], ARRIVAL + timedelta(seconds=5), settle_older=True, silence_gap=gap)
    assert outline.group_rids(group) == {'live'} and first[outline.SETTLE_UNTIL] == ARRIVAL + LOCK
    del first[outline.SETTLE_UNTIL]
    f2_landed = ARRIVAL + timedelta(minutes=4)
    first.update(sync_recorded_end_at=T0 + timedelta(seconds=240), v3_speech_landed_at=f2_landed)
    (group,) = stretches([first, newer], f2_landed + timedelta(seconds=2), settle_older=True, silence_gap=gap)
    assert outline.group_rids(group) == {'live'}
    assert first[outline.SETTLE_UNTIL] == f2_landed + LOCK
    # F2's lines join; at the deadline the talk is planned as one finished stretch.
    first['transcript_segments'] += [
        {'id': f'f2-{i}', 'text': 'word ' * 12, 'start': 121 + i * 20.0, 'end': 139 + i * 20.0, 'is_user': True}
        for i in range(6)
    ]
    del first[outline.SETTLE_UNTIL]
    older, latest = stretches([first, newer], f2_landed + LOCK, settle_older=True, silence_gap=gap)
    assert outline.group_rids(older) == {'f1'} and older['finished']
    assert older['lines'][-1]['end'] == T0 + timedelta(seconds=239)
    assert outline.SETTLE_UNTIL not in first


def test_the_newest_stretch_is_never_left_out():
    first = synced('f1', T0, 120, ARRIVAL)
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
    first = synced('f1', T0, 120, ARRIVAL)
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
    first = synced('f1', T0, 120, ARRIVAL, finished_at=ARRIVAL)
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
    recordings = {'f1': synced('f1', T0, 120, ARRIVAL, **{outline.SETTLE_UNTIL: ARRIVAL + LOCK})}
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
    assert woken == ([] if derive else [{'at': ARRIVAL + LOCK, 'settlement': True, 'source': 'self_settle'}])


@pytest.mark.asyncio
async def test_past_settlement_deadline_schedules_retry_wake(monkeypatch):
    woken = []

    async def blocking(pool, fn, *args, **kwargs):
        if fn is service.enqueue:
            woken.append(kwargs)

    monkeypatch.setattr(service, 'run_blocking', blocking)
    monkeypatch.setattr(service, 'live_title_enabled', lambda: False)
    now = ARRIVAL + LOCK
    recordings = {'f2': synced('f2', T0, 120, ARRIVAL, **{outline.SETTLE_UNTIL: ARRIVAL + LOCK})}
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
    assert woken == [{'at': now + service.RACE_RETRY, 'settlement': True, 'source': 'self_settle'}]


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
@pytest.mark.parametrize(
    'exc_cls',
    [store.TranscriptBlobAbsent, store.TranscriptShredded, TranscriptSegmentsDecodeError, FileNotFoundError],
)
async def test_permanently_unreadable_recording_clears_pending_and_hold(strict, monkeypatch, exc_cls):
    live_until(strict, ARRIVAL)
    put(strict, synced('f1', T0, 120, ARRIVAL))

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
async def test_permanently_unreadable_sibling_does_not_block_remaining_held_source(strict, monkeypatch):
    def at(seconds):
        return T0 + timedelta(seconds=seconds)

    async def run(seconds):
        return await reconcile_at(
            strict, monkeypatch, at(seconds), loader=lambda *a, **kw: load_pending_page(strict, *a, **kw)
        )

    put(strict, talk('live', at(4415), 600, at(5015)))
    assert await run(5015) == 'committed'
    put(strict, synced('f1', T0, 120, at(5270)))
    assert await run(5270) == 'committed'
    assert await run(5315) == 'committed'
    put(strict, synced('f2', at(121), 120, at(5461)))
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
    put(strict, synced('f1', T0, 120, at(5270)))
    await run(5270)
    assert strict.rows[path('f1')][policy.SETTLE_UNTIL_FIELD] == at(5570)
    await run(5315)
    assert not strict.rows[path('live')]['v3_pending']
    assert 'live' not in load_pending_page(strict, UID)[0]

    # An unrelated empty sync forces a pass after the newer card has left the loaded page.
    put(strict, talk('empty', at(2000), 10, at(5370)))
    await run(5370)
    assert not cards(strict, 'f1')

    put(strict, talk('next', at(5320), 90, at(5420), client_device_id=OTHER_DEVICE))
    await run(5420)
    put(strict, synced('f2', at(121), 120, at(5461)))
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
        put(strict, synced(rid, start, 120, now))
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
    put(strict, synced('f1', T0, 120, ARRIVAL))
    assert await reconcile_at(strict, monkeypatch, ARRIVAL + timedelta(seconds=2)) == 'committed'
    assert not cards(strict, 'f1')
    landed = ARRIVAL + timedelta(seconds=60)
    live_until(strict, landed)
    put(strict, synced('f1', T0, 240, landed))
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
    # The rollback: counted from the last speech, the older talk is long settled and each file is planned at once;
    # f2 then joins f1's locked card, which the outline planned as the same conversation (H15 (CONVERSATIONS_V3_ONE_STRETCH_MERGE)).
    monkeypatch.setenv('CONVERSATIONS_V3_SETTLE_ON_LANDING', 'off')
    for index, (rid, start) in enumerate([('f1', T0), ('f2', T0 + timedelta(seconds=121))]):
        now = ARRIVAL + timedelta(seconds=60 * index)
        live_until(strict, now)
        put(strict, synced(rid, start, 120, now))
        assert await reconcile_at(strict, monkeypatch, now + timedelta(seconds=2)) == 'committed'
    assert [row['v3_recording_ids'] for row in derived(strict) if 'live' not in row['v3_recording_ids']] == [
        ['f1', 'f2'],
    ]


@pytest.mark.asyncio
async def test_a_file_after_a_placed_card_is_planned_as_on_main(strict, monkeypatch):
    # The first file was already placed (here: it landed while it was the newest speech, then its card locked).
    monkeypatch.delenv('CONVERSATIONS_V3_SETTLE_ON_LANDING', raising=False)
    put(strict, synced('f1', T0, 120, ARRIVAL))
    assert await reconcile_at(strict, monkeypatch, ARRIVAL + timedelta(seconds=2)) == 'committed'
    assert await reconcile_at(strict, monkeypatch, ARRIVAL + LOCK + timedelta(seconds=30)) == 'committed'
    (first,) = cards(strict, 'f1')
    assert not planner_open(first)
    later = ARRIVAL + LOCK + timedelta(seconds=60)
    live_until(strict, later)
    put(strict, synced('f2', T0 + timedelta(seconds=121), 120, later))
    assert await reconcile_at(strict, monkeypatch, later + timedelta(seconds=2)) == 'committed'
    # The placed stretch is not held; the next file, 3 s after it in the same planned conversation, joins its locked
    # card at once (H15 (CONVERSATIONS_V3_ONE_STRETCH_MERGE)) instead of becoming a second card.
    (second,) = cards(strict, 'f2')
    assert second['id'] == first['id'] and second['v3_recording_ids'] == ['f1', 'f2'] and not planner_open(second)
    assert strict.rows[path('f2')]['v3_pending'] is False


@pytest.mark.parametrize('pending_limit', [1, 32])
def test_an_off_page_held_sibling_keeps_f2_waiting_until_both_share_a_page(monkeypatch, pending_limit):
    from tests.unit.test_conversations_v3_review import MemoryQuery

    def at(seconds):
        return T0 + timedelta(seconds=seconds)

    prefix = f'/users/{UID}/conversations/'
    rows = {}
    for index in range(pending_limit - 1):
        # Earlier unrelated pending sources fill the page ahead of F2.
        start = at(10000 + index * 600)
        rid = f'fill-{index:02d}'
        rows[prefix + rid] = talk(
            rid, start, 60, at(5000 + index), v3_pending_since=at(5000 + index), client_device_id=OTHER_DEVICE
        )
    # F2 lands on the page at index pending_limit - 1; earlier-captured F1 sits past the page boundary.
    rows[prefix + 'f2'] = synced(
        'f2', at(121), 120, at(5461), v3_pending_since=at(5761), **{policy.SETTLE_UNTIL_FIELD: at(5761)}
    )
    rows[prefix + 'z-f1'] = synced(
        'z-f1', T0, 120, at(5270), v3_pending_since=at(5761), **{policy.SETTLE_UNTIL_FIELD: at(5761)}
    )
    monkeypatch.setattr(store, 'account_deletion_blocks_user_work', lambda *a: False)
    monkeypatch.setattr(
        store, 'decode_row', lambda uid, snap, **kw: dict(snap.to_dict(), _v3_revision=1) if snap.exists else None
    )

    recordings, _, _ = store.load(UID, pending_limit=pending_limit, firestore_client=MemoryQuery(rows))
    assert 'f2' in recordings and 'z-f1' not in recordings
    assert recordings['f2'][outline.UNLOADED_PENDING_SIBLING] is True
    assert not [
        g for g in stretches(list(recordings.values()), at(5761), settle_older=True) if 'f2' in outline.group_rids(g)
    ]
    # Once both share a page (here: one more seed), they are one stretch, planned at the deadline.
    recordings, _, _ = store.load(UID, pending_limit=pending_limit + 1, firestore_client=MemoryQuery(rows))
    assert not recordings['f2'].get(outline.UNLOADED_PENDING_SIBLING)
    f_groups = [
        g
        for g in stretches(list(recordings.values()), at(5761), settle_older=True)
        if outline.group_rids(g) & {'z-f1', 'f2'}
    ]
    assert len(f_groups) == 1 and outline.group_rids(f_groups[0]) == {'z-f1', 'f2'}


def test_the_sibling_lookup_never_decodes_a_sibling(monkeypatch):
    from tests.unit.test_conversations_v3_review import MemoryQuery

    def at(seconds):
        return T0 + timedelta(seconds=seconds)

    prefix = f'/users/{UID}/conversations/'
    rows = {
        prefix
        + 'f2': synced(
            'f2', at(121), 120, at(5461), v3_pending_since=at(5761), **{policy.SETTLE_UNTIL_FIELD: at(5761)}
        ),
        prefix
        + 'z-f1': synced('z-f1', T0, 120, at(5270), v3_pending_since=at(5761), **{policy.SETTLE_UNTIL_FIELD: at(5761)}),
    }
    decoded = []
    monkeypatch.setattr(store, 'account_deletion_blocks_user_work', lambda *a: False)

    def decode(uid, snap, **kw):
        decoded.append(snap.id)
        return dict(snap.to_dict(), _v3_revision=1) if snap.exists else None

    monkeypatch.setattr(store, 'decode_row', decode)
    recordings, _, _ = store.load(UID, pending_limit=1, firestore_client=MemoryQuery(rows))
    assert list(recordings) == ['f2'] and decoded == ['f2']
    assert recordings['f2'][outline.UNLOADED_PENDING_SIBLING] is True
    assert stretches(list(recordings.values()), at(5761), settle_older=True) == []
    assert recordings['f2'][outline.SETTLE_UNTIL] == at(5761)


@pytest.mark.parametrize('pending_limit', [1, 32])
def test_a_sibling_lookup_the_read_budget_cannot_finish_leaves_f2_on_mains_plan(monkeypatch, pending_limit):
    from tests.unit.test_conversations_v3_review import MemoryQuery

    def at(seconds):
        return T0 + timedelta(seconds=seconds)

    prefix = f'/users/{UID}/conversations/'
    rows = {}
    # More pending captures than the lookup's read budget start inside F2's capture-time window, ahead of F1 at T0.
    for index in range(SIBLING_READS + 8):
        rid = f'early-{index:03d}'
        start = at(-1100 + index * 20)
        rows[prefix + rid] = talk(
            rid, start, 5, at(5800 + index), v3_pending_since=at(5800 + index), client_device_id=OTHER_DEVICE
        )
    for index in range(pending_limit - 1):
        rid = f'fill-{index:02d}'
        start = at(10000 + index * 600)
        rows[prefix + rid] = talk(
            rid, start, 60, at(5000 + index), v3_pending_since=at(5000 + index), client_device_id=OTHER_DEVICE
        )
    rows[prefix + 'f2'] = synced(
        'f2', at(121), 120, at(5461), v3_pending_since=at(5761), **{policy.SETTLE_UNTIL_FIELD: at(5761)}
    )
    rows[prefix + 'z-f1'] = synced(
        'z-f1', T0, 120, at(5270), v3_pending_since=at(5900), **{policy.SETTLE_UNTIL_FIELD: at(5761)}
    )
    monkeypatch.setattr(store, 'account_deletion_blocks_user_work', lambda *a: False)
    monkeypatch.setattr(
        store, 'decode_row', lambda uid, snap: dict(snap.to_dict(), _v3_revision=1) if snap.exists else None
    )

    recordings, _, _ = store.load(UID, pending_limit=pending_limit, firestore_client=MemoryQuery(rows))
    assert 'f2' in recordings and 'z-f1' not in recordings
    # An unfinished lookup is no evidence of a sibling: F2 is planned at its deadline, as on main.
    assert not recordings['f2'].get(outline.UNLOADED_PENDING_SIBLING)
    f2_groups = [
        g for g in stretches(list(recordings.values()), at(5761), settle_older=True) if 'f2' in outline.group_rids(g)
    ]
    assert len(f2_groups) == 1 and outline.SETTLE_UNTIL not in recordings['f2']


# Round 1 review replays (synthetic rows): each failed while the wait applied to every late capture.


def at(seconds):
    return T0 + timedelta(seconds=seconds)


def recording(rid, start, landed, *, length=60, **overrides):
    """``length`` seconds of speech from ``start``, landed at ``landed`` (seconds after T0)."""
    return {
        'id': rid,
        'recording': True,
        'source': 'omi',
        'status': 'completed',
        'started_at': at(start),
        'finished_at': at(start + length),
        'data_protection_level': 'standard',
        'claims': [],
        'transcript_segments': [
            {'id': rid, 'text': 'synthetic speech ' * 35, 'start': 0, 'end': length, 'is_user': True}
        ],
        'v3_pending': True,
        'v3_pending_since': at(landed),
        'v3_speech_landed_at': at(landed),
        **overrides,
    }


def configure_loader(monkeypatch):
    monkeypatch.setattr(store, 'account_deletion_blocks_user_work', lambda *args: False)
    monkeypatch.setattr(
        store, 'decode_row', lambda uid, snap, **kw: dict(snap.to_dict(), _v3_revision=1) if snap.exists else None
    )


def as_documents(rows):
    return {f'/users/{UID}/conversations/{row["id"]}': row for row in rows}


def capture_index_reads(monkeypatch):
    """The documents pending capture-order queries (``v3_pending`` and ``started_at`` filters) stream."""
    from tests.unit.test_conversations_v3_review import MemoryQuery

    reads = []
    original = MemoryQuery.stream

    def count(self, **options):
        for snap in original(self, **options):
            if any(f[0] == 'v3_pending' for f in self.filters) and any(f[0] == 'started_at' for f in self.filters):
                reads.append(snap.id)
            yield snap

    monkeypatch.setattr(MemoryQuery, 'stream', count)
    return reads


@pytest.mark.asyncio
@pytest.mark.parametrize('rotation', [False, True])
async def test_an_ordinary_capture_landing_behind_another_devices_speech_is_published_at_once(
    strict, monkeypatch, rotation
):
    # A live batch capture (or a rotation's) whose transcript lands late behind an unrelated device's speech: main
    # publishes its card on the first pass. The wait held it for another 280 seconds.
    extra = {policy.ROTATION_CAP_FIELD: 300} if rotation else {}
    old = recording(
        'ordinary',
        0,
        980,
        length=300,
        client_device_id='a',
        record_lane_owner=store.LIVE_BATCH_OWNER,
        record_projection_revision=1,
        record_sealed_at=at(300).timestamp(),
        server_batch_audio_end=at(300).timestamp(),
        **extra,
    )
    new = recording('other-device', 900, 1000, status='in_progress', length=95, client_device_id='b')
    put(strict, old)
    put(strict, new)
    assert await reconcile_at(strict, monkeypatch, at(1000)) == 'committed'
    assert len(cards(strict, 'ordinary')) == 1
    assert strict.rows[path('ordinary')].get(policy.SETTLE_UNTIL_FIELD) is None


@pytest.mark.asyncio
async def test_a_synced_file_behind_only_another_devices_speech_is_published_at_once(strict, monkeypatch):
    monkeypatch.delenv('CONVERSATIONS_V3_SETTLE_ON_LANDING', raising=False)
    live_until(strict, ARRIVAL)
    strict.rows[path('live')]['client_device_id'] = OTHER_DEVICE
    put(strict, synced('f1', T0, 120, ARRIVAL))
    assert await reconcile_at(strict, monkeypatch, ARRIVAL + timedelta(seconds=2)) == 'committed'
    assert len(cards(strict, 'f1')) == 1
    assert strict.rows[path('f1')].get(policy.SETTLE_UNTIL_FIELD) is None


@pytest.mark.parametrize('settle', ['off', 'on'])
def test_the_sibling_lookup_reads_nothing_with_settlement_off_or_for_ordinary_recordings(monkeypatch, settle):
    from tests.unit.test_conversations_v3_review import MemoryQuery

    # A full page of 32 ordinary seeds, each with 65 pending captures before it. Main reads one capture-order
    # document (the page-continuation probe); the lookup read 2,081, with the switch off too.
    if settle == 'off':
        monkeypatch.setenv('CONVERSATIONS_V3_SETTLE_ON_LANDING', 'off')
    else:
        monkeypatch.delenv('CONVERSATIONS_V3_SETTLE_ON_LANDING', raising=False)
    configure_loader(monkeypatch)
    reads = capture_index_reads(monkeypatch)
    rows = []
    for group in range(32):
        start = group * 20000
        rows.append(recording(f'seed-{group}', start, start + 3600, v3_pending_since=at(group)))
        rows.extend(recording(f'off-page-{group}-{i}', start - 7000 + 10 * i, start + 3800) for i in range(65))
    result, _, _ = store.load(UID, pending_limit=32, firestore_client=MemoryQuery(as_documents(rows)))
    assert len(result) == 32 and len(reads) == 1


def test_every_held_sync_cluster_shares_one_small_read_budget(monkeypatch):
    from tests.unit.test_conversations_v3_review import MemoryQuery

    monkeypatch.delenv('CONVERSATIONS_V3_SETTLE_ON_LANDING', raising=False)
    configure_loader(monkeypatch)
    reads = capture_index_reads(monkeypatch)
    rows = []
    for group in range(32):
        start = group * 20000
        rows.append(
            recording(
                f'seed-{group}',
                start,
                start + 3600,
                v3_pending_since=at(group),
                client_device_id='a',
                sync_content_revision=1,
                v3_settle_until=at(start + 3900),
            )
        )
        # The device's pending captures inside the seed's capture-time window, none of them next to it.
        rows.extend(
            recording(f'near-{group}-{i}', start - 1100 + 10 * i, start + 3800, length=5, client_device_id='a')
            for i in range(65)
        )
    result, _, _ = store.load(UID, pending_limit=32, firestore_client=MemoryQuery(as_documents(rows)))
    assert len(result) == 32
    assert len(reads) <= SIBLING_READS + 1
    # A cluster the budget did not finish has no evidence of a sibling: it keeps main's plan.
    assert not any(result[f'seed-{group}'].get(outline.UNLOADED_PENDING_SIBLING) for group in range(32))


def test_an_ordinary_held_row_reads_no_unrelated_recording(monkeypatch):
    from tests.unit.test_conversations_v3_review import MemoryQuery

    # finished_at stamped at a late arrival stretched the seed an hour on, onto another device's recording, whose
    # lake fault then failed a pass main completes.
    configure_loader(monkeypatch)
    old = recording(
        'old-held', 0, 7200, v3_pending_since=at(7500), finished_at=at(7200), client_device_id='a',
        v3_settle_until=at(7500),
    )  # fmt: skip
    other = recording('other-device', 3600, 7300, v3_pending_since=at(7501), client_device_id='b')
    decode = store.decode_row

    def unavailable(uid, snap, **kw):
        if snap.id == other['id']:
            raise TranscriptPointerFetchError('synthetic unavailable lake')
        return decode(uid, snap, **kw)

    monkeypatch.setattr(store, 'decode_row', unavailable)
    result, _, _ = store.load(UID, pending_limit=1, firestore_client=MemoryQuery(as_documents([old, other])))
    assert list(result) == ['old-held']


def test_a_held_sync_file_waits_for_its_devices_off_page_sibling_without_reading_it(monkeypatch):
    from tests.unit.test_conversations_v3_review import MemoryQuery

    monkeypatch.delenv('CONVERSATIONS_V3_SETTLE_ON_LANDING', raising=False)
    configure_loader(monkeypatch)
    hold = at(7500)
    synced_file = {'client_device_id': 'a', 'sync_content_revision': 1}
    # finished_at is F1's arrival: its capture span is its start, not two hours of it.
    f1 = recording(
        'f1', 0, 7200, length=120, v3_pending_since=hold, finished_at=at(7200), v3_settle_until=hold, **synced_file
    )
    f2 = recording('f2', 121, 7400, length=120, v3_pending_since=at(7503), **synced_file)
    decode = store.decode_row
    decoded = []

    def unavailable(uid, snap, **kw):
        decoded.append(snap.id)
        if snap.id == 'f2':
            raise TranscriptPointerFetchError('synthetic unavailable lake')
        return decode(uid, snap, **kw)

    monkeypatch.setattr(store, 'decode_row', unavailable)
    result, _, _ = store.load(UID, pending_limit=1, firestore_client=MemoryQuery(as_documents([f1, f2])))
    # F1 waits for the sibling of its talk; F2's transcript is never read here.
    assert list(result) == ['f1'] and result['f1'][outline.UNLOADED_PENDING_SIBLING] is True
    assert decoded == ['f1']


def test_another_devices_capture_or_a_far_one_does_not_hold_a_sync_file(monkeypatch):
    from tests.unit.test_conversations_v3_review import MemoryQuery

    monkeypatch.delenv('CONVERSATIONS_V3_SETTLE_ON_LANDING', raising=False)
    configure_loader(monkeypatch)
    hold = at(7500)
    synced_file = {'client_device_id': 'a', 'sync_content_revision': 1}
    f1 = recording(
        'f1', 0, 7200, length=120, v3_pending_since=hold, finished_at=at(7200), v3_settle_until=hold, **synced_file
    )
    other = recording('other', 125, 7300, v3_pending_since=at(7501), client_device_id='b', sync_content_revision=1)
    later = recording('later', 3600, 7300, v3_pending_since=at(7502), **synced_file)
    result, _, _ = store.load(UID, pending_limit=1, firestore_client=MemoryQuery(as_documents([f1, other, later])))
    assert list(result) == ['f1'] and not result['f1'].get(outline.UNLOADED_PENDING_SIBLING)


def test_held_future_rows_on_other_pages_do_not_keep_the_pass_chain_going(monkeypatch):
    from tests.unit.test_conversations_v3_review import MemoryQuery

    # At a one-source page, two independently held rows: the pass loads and holds the first, and reported more work
    # because of the second, off the page, so it reconciled three times and woke the owner every minute.
    configure_loader(monkeypatch)
    hold = at(7500)
    synced_file = {'client_device_id': 'a', 'sync_content_revision': 1, 'v3_settle_until': hold}
    first = recording('first', 0, 7200, v3_pending_since=hold, **synced_file)
    second = recording('second', -36000, 7200, v3_pending_since=hold, **synced_file)
    db = MemoryQuery(as_documents([first, second]))
    monkeypatch.setattr(store, 'get_firestore_client', lambda: db)
    woken = []
    monkeypatch.setattr(service, 'enqueue', lambda uid, **kwargs: woken.append(kwargs))
    result, _, _ = store.load(UID, pending_limit=1, firestore_client=db)
    assert list(result) == ['first']
    assert stretches(list(result.values()), at(7201), settle_older=True) == []
    deferred = [rid for rid, row in result.items() if row.get(outline.SETTLE_UNTIL)]
    assert deferred == ['first']
    assert not service.has_pending(UID, deferred, now=at(7201))
    # The off-page hold keeps its own wake (created again here, idempotent by name).
    assert woken == [{'at': hold, 'settlement': True, 'source': 'self_settle'}]
    # Owed work still continues the chain.
    db.rows[f'/users/{UID}/conversations/due'] = recording('due', 9000, 7100)
    assert service.has_pending(UID, deferred, now=at(7201))


@pytest.mark.asyncio
async def test_an_overdue_settlement_wake_is_not_swallowed_by_an_ordinary_wake(monkeypatch):
    now = at(7201)
    tasks = {}

    def enqueue_named_task(queue, url, task_id, payload, *, schedule_at):
        if task_id in tasks:
            return False
        tasks[task_id] = (payload, schedule_at)
        return True

    async def blocking(pool, fn, *args, **kwargs):
        return fn(*args, **kwargs)

    monkeypatch.setenv('CONVERSATIONS_V3_TASKS_URL', 'https://test.invalid')
    monkeypatch.setattr(triggers, 'enqueue_named_task', enqueue_named_task)
    monkeypatch.setattr(service, 'run_blocking', blocking)
    # An ordinary wake already holds this minute's name; the router acknowledges those while the builder is busy.
    triggers.enqueue(UID, source='self_tail', at=now + service.RACE_RETRY - timedelta(seconds=1))
    await service._after_projection(
        UID,
        'builder',
        'synthetic',
        [],
        {'old': {outline.SETTLE_UNTIL: now}},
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
    assert len(tasks) == 2
    (overdue,) = [payload for name, (payload, _) in tasks.items() if '-settle-' in name]
    assert overdue['trigger'] == 'settlement_deadline'


# Round 2 review replays (synthetic rows): each failed on 776621f5eb.


def sibling_query(query):
    return ('v3_pending', '==', True) in query.filters and any(
        field == 'started_at' and op == '<=' for field, op, _ in query.filters
    )


def held_clusters(siblings, offset):
    """32 held sync seeds on the page, each with ``siblings`` pending captures of its device off the page."""
    rows = []
    for group in range(32):
        start = group * 20000
        rows.append(
            recording(
                f'seed-{group}',
                start,
                start + 3600,
                v3_pending_since=at(group),
                client_device_id='a',
                sync_content_revision=1,
                v3_settle_until=at(start + 3900),
            )
        )
        rows.extend(
            recording(
                f'near-{group}-{i}',
                start + offset + 10 * i,
                start + 3800,
                v3_pending_since=at(100 + i),
                client_device_id='a',
            )
            for i in range(siblings)
        )
    return rows


def test_failed_sibling_streams_are_charged_to_the_pass_budget(monkeypatch):
    from tests.unit.test_conversations_v3_review import MemoryQuery

    # Every sibling stream fails after 15 documents. They went uncharged, so each of 32 clusters read 15 (480).
    configure_loader(monkeypatch)
    monkeypatch.setenv('CONVERSATIONS_V3_SETTLE_ON_LANDING', 'on')
    original = MemoryQuery.stream
    received = []

    def stream(query, **options):
        for index, doc in enumerate(original(query, **options)):
            if sibling_query(query):
                if index == 15:
                    raise TranscriptPointerFetchError('synthetic stream failure after 15 documents')
                received.append(doc.id)
            yield doc

    monkeypatch.setattr(MemoryQuery, 'stream', stream)
    loaded, _, _ = store.load(UID, pending_limit=32, firestore_client=MemoryQuery(as_documents(held_clusters(17, 400))))
    assert len(loaded) == 32
    assert len(received) <= SIBLING_READS


def test_the_load_ladder_shares_one_sibling_budget_per_pass(monkeypatch):
    import asyncio

    from tests.unit.test_conversations_v3_review import MemoryQuery

    # Closure pressure walks the ladder (32, 8, 1 seeds): each attempt had a fresh 32-read budget (96 in all).
    configure_loader(monkeypatch)
    monkeypatch.setenv('CONVERSATIONS_V3_SETTLE_ON_LANDING', 'on')
    db = MemoryQuery(as_documents(held_clusters(33, 500)))
    original = MemoryQuery.stream
    consumed = []

    def count(query, **options):
        for doc in original(query, **options):
            if sibling_query(query):
                consumed.append(doc.id)
            yield doc

    load = store.load
    by_page = []

    def with_closure_pressure(uid, **options):
        before = len(consumed)
        result = load(uid, firestore_client=db, **options)
        page_size = options.get('pending_limit', 32)
        by_page.append((page_size, len(consumed) - before))
        if page_size > 1:
            raise service.Conflict('v3_derived_budget')
        return result

    async def direct(pool, fn, *args, **kwargs):
        return fn(*args, **kwargs)

    monkeypatch.setattr(MemoryQuery, 'stream', count)
    monkeypatch.setattr(store, 'load', with_closure_pressure)
    monkeypatch.setattr(store, 'clear_terminal_pending', lambda *args: None)
    monkeypatch.setattr(service, 'run_blocking', direct)
    monkeypatch.setattr(service.leases, 'renew', lambda *args: None)
    _, _, _, limit = asyncio.run(service._load_live_batch(UID, 'synthetic', None))
    assert limit == 1 and [size for size, _ in by_page] == [32, 8, 1]
    assert len(consumed) <= SIBLING_READS


def neighbour_fault_rows():
    """A held sync file, its device's sibling just before it off the page, and another device's historical card
    a silence before that sibling, whose lake read fails."""
    held = recording(
        'held', 0, 7200, sync_content_revision=1, client_device_id='a', sync_recorded_end_at=at(60),
        v3_pending_since=at(7500), v3_settle_until=at(7500),
    )  # fmt: skip
    sibling = recording(
        'sibling', -200, 7201, sync_content_revision=1, client_device_id='a', sync_recorded_end_at=at(-140),
        v3_pending_since=at(7501),
    )  # fmt: skip
    historical = recording(
        'historical-card', -1350, -1290, recording=False, v3_derived=True, v3_pending=False, client_device_id='b'
    )
    return held, sibling, historical


def failing_lake(monkeypatch, *ids):
    decode = store.decode_row
    decoded = []

    def unavailable(uid, snap, **kwargs):
        decoded.append(snap.id)
        if snap.id in ids:
            raise TranscriptPointerFetchError('synthetic lake unavailable')
        return decode(uid, snap, **kwargs)

    monkeypatch.setattr(store, 'decode_row', unavailable)
    return decoded


def test_an_optional_siblings_neighbour_cannot_fail_the_load(monkeypatch):
    from tests.unit.test_conversations_v3_review import MemoryQuery

    # The sibling was decoded into the pass, so main's closure read its neighbours: the historical card's lake
    # fault aborted a load main completes.
    configure_loader(monkeypatch)
    monkeypatch.setenv('CONVERSATIONS_V3_SETTLE_ON_LANDING', 'on')
    held, sibling, historical = neighbour_fault_rows()
    decoded = failing_lake(monkeypatch, 'sibling', 'historical-card')
    loaded, _, _ = store.load(
        UID, pending_limit=1, firestore_client=MemoryQuery(as_documents([held, sibling, historical]))
    )
    assert list(loaded) == ['held'] and loaded['held'][outline.UNLOADED_PENDING_SIBLING] is True
    assert decoded == ['held']


@pytest.mark.asyncio
async def test_an_optional_siblings_neighbour_cannot_block_an_ordinary_card(strict, monkeypatch):
    from tests.unit.test_conversations_v3_review import MemoryQuery

    configure_loader(monkeypatch)
    monkeypatch.setenv('CONVERSATIONS_V3_SETTLE_ON_LANDING', 'on')
    held, sibling, historical = neighbour_fault_rows()
    ordinary = recording('ordinary', 5500, 7200, client_device_id='b')
    rows = [ordinary, held, sibling, historical]
    for row in rows:
        put(strict, row)
    db = MemoryQuery(as_documents(rows))
    failing_lake(monkeypatch, 'historical-card')

    def loader(uid, **kwargs):
        return store.load(uid, **{**kwargs, 'pending_limit': 2, 'firestore_client': db})

    assert await reconcile_at(strict, monkeypatch, at(7501), loader=loader) == 'committed'
    assert cards(strict, 'ordinary')


@pytest.mark.asyncio
async def test_every_held_deadline_keeps_its_own_wake(monkeypatch):
    from tests.unit.test_conversations_v3_review import MemoryQuery

    # Two holds with distinct deadlines: only the first had a task. Its one-source wake loads only the first, and
    # the second (off the page, held) had neither a task nor a continuation.
    now = at(7201)
    device = dict(client_device_id='a', sync_content_revision=1)
    first = recording('first', 0, 7060, **device)
    second = recording('second', -36000, 7200, **device)
    newest = recording('newest', 6950, 7200, client_device_id='a', status='in_progress', length=60)
    rows = {row['id']: row for row in (first, second, newest)}
    groups = outline.stretches(list(rows.values()), now, settle_on_landing=True, settle_older=True)
    assert not {'first', 'second'} & {rid for group in groups for rid in outline.group_rids(group)}
    tasks = {}

    def enqueue_named_task(queue, url, task_id, payload, *, schedule_at):
        tasks[task_id] = (payload, schedule_at)
        return True

    async def direct(pool, fn, *args, **kwargs):
        return fn(*args, **kwargs)

    monkeypatch.setenv('CONVERSATIONS_V3_TASKS_URL', 'https://test.invalid')
    monkeypatch.setattr(triggers, 'enqueue_named_task', enqueue_named_task)
    monkeypatch.setattr(service, 'run_blocking', direct)
    await service._after_projection(
        UID, 'builder', 'synthetic', [], rows, [], {}, derive=False, on_open=False, moved=set(), custom_timing=False,
        silence_gap=LOCK, lock_delay=LOCK, now=now,
    )  # fmt: skip
    deadlines = [first[outline.SETTLE_UNTIL], second[outline.SETTLE_UNTIL]]
    assert deadlines == [at(7360), at(7500)]
    # The first deadline's one-source pass loads and plans the first; the second stays held off the page.
    configure_loader(monkeypatch)
    for row, deadline in zip((first, second), deadlines):
        row['v3_pending_since'] = row['v3_settle_until'] = deadline
    db = MemoryQuery(as_documents([first, second]))
    monkeypatch.setattr(store, 'get_firestore_client', lambda: db)
    loaded, _, _ = store.load(UID, pending_limit=1, firestore_client=db)
    assert list(loaded) == ['first']
    first['v3_pending'] = False
    assert not service.has_pending(UID, now=deadlines[0])
    # Both deadlines have their own settlement task (scheduled in whole epoch seconds).
    settlement_at = {at_ for payload, at_ in tasks.values() if payload.get('trigger') == 'settlement_deadline'}
    assert {int(deadline.timestamp()) for deadline in deadlines} <= settlement_at


# Round 3 review replays (synthetic rows): each failed on 8d3432b10e.


def test_the_sdk_cannot_resume_a_sibling_query_past_its_reservation(monkeypatch):
    from types import SimpleNamespace

    from google.api_core.exceptions import DeadlineExceeded
    from google.auth.credentials import AnonymousCredentials
    from google.cloud.firestore_v1 import Client
    from google.cloud.firestore_v1 import query as query_module
    from google.cloud.firestore_v1.document import DocumentSnapshot
    from google.cloud.firestore_v1.query import Query

    from database import _client
    from tests.unit.test_conversations_v3_review import MemoryQuery

    # The installed SDK's RunQuery stream on a fake transport that breaks every 15 results: its resume asked for the
    # original limit again, and one lookup read 51 documents against its 32.
    configure_loader(monkeypatch)
    monkeypatch.setenv('CONVERSATIONS_V3_SETTLE_ON_LANDING', 'on')
    seed = recording(
        'seed', 0, 7200, v3_settle_until=at(7500), v3_pending_since=at(1), sync_content_revision=1, client_device_id='a'
    )
    off_page = [recording(f'other-{i:02}', 400 + i, 7200, client_device_id='b') for i in range(50)]
    client = Client(project='review-local', credentials=AnonymousCredentials())
    collection = client.collection('users').document(UID).collection('conversations')
    rows = [seed, *off_page]
    snapshots = [DocumentSnapshot(collection.document(r['id']), r, True, None, None, None) for r in rows]
    positions = {doc.id: i for i, doc in enumerate(snapshots)}
    rpcs, observed = [], []

    def fake_rpc(query, transaction, retry, timeout, explain_options=None):
        start = positions[query._start_at[0].id] + 1 if query._start_at else 0
        requested = query._limit
        rpcs.append((start, requested))

        def stream():
            page = snapshots[start : start + requested]
            for doc in page[:15]:
                observed.append(doc.id)
                yield SimpleNamespace(explain_metrics=None, snapshot=doc)
            if len(page) > 15:
                raise DeadlineExceeded('injected retryable RunQuery interruption after 15 results')

        return stream(), None

    original = MemoryQuery.stream

    def memory_stream(query, **options):
        if sibling_query(query):
            yield from collection.order_by('started_at').limit(query.cap).stream(**options)
        else:
            yield from original(query, **options)

    monkeypatch.setattr(Query, '_get_stream_iterator', fake_rpc)
    monkeypatch.setattr(query_module, '_query_response_to_snapshot', lambda response, *_: response.snapshot)
    monkeypatch.setattr(
        _client, '_run_query_retry', lambda _: SimpleNamespace(_predicate=lambda e: isinstance(e, DeadlineExceeded))
    )
    monkeypatch.setattr(MemoryQuery, 'stream', memory_stream)
    loaded, _, _ = store.load(UID, pending_limit=1, firestore_client=MemoryQuery(as_documents(rows)))
    assert list(loaded) == ['seed']
    # One RunQuery, never resumed: the interruption ends the optional lookup instead.
    assert rpcs == [(0, 16)] and len(observed) <= SIBLING_READS


def overflowing_seed():
    """A synced file whose stored audio duration overflows a timedelta."""
    return recording(
        'old',
        0,
        6700,
        sync_content_revision=1,
        client_device_id='a',
        audio_files=[{'id': 'legacy', 'duration': 10**15}],
    )


def test_unparseable_seed_metadata_cannot_fail_the_load(monkeypatch):
    from tests.unit.test_conversations_v3_review import MemoryQuery

    configure_loader(monkeypatch)
    monkeypatch.setenv('CONVERSATIONS_V3_SETTLE_ON_LANDING', 'on')
    ordinary = recording('ordinary', 5500, 6600, client_device_id='b')
    db = MemoryQuery(as_documents([ordinary, overflowing_seed()]))
    loaded, _, _ = store.load(UID, pending_limit=2, firestore_client=db)
    assert sorted(loaded) == ['old', 'ordinary']
    assert not any(row.get(outline.UNLOADED_PENDING_SIBLING) for row in loaded.values())


@pytest.mark.asyncio
async def test_unparseable_seed_metadata_cannot_block_an_ordinary_card(strict, monkeypatch):
    from tests.unit.test_conversations_v3_review import MemoryQuery

    # The seed's capture bounds were parsed outside the lookup's boundary: the overflow aborted the pass.
    configure_loader(monkeypatch)
    monkeypatch.setenv('CONVERSATIONS_V3_SETTLE_ON_LANDING', 'on')
    ordinary = recording('ordinary', 5500, 6600, client_device_id='b')
    old = overflowing_seed()
    for row in (ordinary, old):
        put(strict, row)
    db = MemoryQuery(as_documents([ordinary, old]))

    def loader(uid, **kwargs):
        return store.load(uid, **{**kwargs, 'pending_limit': 2, 'firestore_client': db})

    assert await reconcile_at(strict, monkeypatch, at(7201), loader=loader) == 'committed'
    assert cards(strict, 'ordinary')


@pytest.mark.asyncio
async def test_a_transient_enqueue_failure_leaves_every_hold_its_wake(strict, monkeypatch):
    from google.api_core.exceptions import ServiceUnavailable

    from tests.unit.test_conversations_v3_review import MemoryQuery

    # Creating the later deadline's task failed once, after the commit: the pass raised, and the later hold (off
    # the page of every one-source pass after it) had neither a task nor a continuation.
    configure_loader(monkeypatch)
    monkeypatch.setenv('CONVERSATIONS_V3_SETTLE_ON_LANDING', 'on')
    monkeypatch.setenv('CONVERSATIONS_V3_TASKS_URL', 'https://test.invalid')
    fields = dict(client_device_id='a', sync_content_revision=1)
    first = recording('first', 0, 7060, **fields)
    second = recording('second', -36000, 7200, **fields)
    newer = recording('newer', 6000, 6060, client_device_id='a')
    for row in (first, second, newer):
        put(strict, row)
    tasks, fail = {}, [True]

    def send(queue, url, task_id, payload, *, schedule_at):
        if payload.get('trigger') == 'settlement_deadline' and schedule_at == int(at(7500).timestamp()) and fail[0]:
            fail[0] = False
            raise ServiceUnavailable('injected transient CreateTask failure for the later deadline')
        tasks[task_id] = (payload, schedule_at)
        return True

    original_after = service._after_projection

    async def after(*args, **kwargs):
        with monkeypatch.context() as patch:
            patch.setattr(service, 'enqueue', triggers.enqueue)
            return await original_after(*args, **kwargs)

    monkeypatch.setattr(service, '_after_projection', after)
    monkeypatch.setattr(triggers, 'enqueue_named_task', send)
    assert await reconcile_at(strict, monkeypatch, at(7201)) == 'committed'
    assert strict.rows[path('first')]['v3_settle_until'] == at(7360)
    assert strict.rows[path('second')]['v3_settle_until'] == at(7500)
    settlement_at = {at_ for payload, at_ in tasks.values() if payload.get('trigger') == 'settlement_deadline'}
    assert {int(at(7360).timestamp()), int(at(7500).timestamp())} <= settlement_at

    def conversation_docs():
        return as_documents([r for p, r in strict.rows.items() if len(p) == 4 and p[2] == 'conversations'])

    page = []

    def one_pending(uid, **kwargs):
        result = store.load(uid, **{**kwargs, 'pending_limit': 1, 'firestore_client': MemoryQuery(conversation_docs())})
        page.append(list(result[0]))
        return result

    # The earlier wake's one-source pass loads only the first; the second keeps its own wake.
    assert await reconcile_at(strict, monkeypatch, at(7360), loader=one_pending) == 'committed'
    assert page == [['first']] and strict.rows[path('second')]['v3_pending']


def test_an_off_page_hold_whose_wake_cannot_be_created_keeps_the_chain_going(monkeypatch):
    from google.api_core.exceptions import ServiceUnavailable

    from tests.unit.test_conversations_v3_review import MemoryQuery

    hold = at(7500)
    held = recording(
        'held', -36000, 7200, v3_pending_since=hold, v3_settle_until=hold, client_device_id='a', sync_content_revision=1
    )
    db = MemoryQuery(as_documents([held]))
    monkeypatch.setattr(store, 'get_firestore_client', lambda: db)

    def unavailable(uid, **kwargs):
        raise ServiceUnavailable('injected CreateTask failure')

    monkeypatch.setattr(service, 'enqueue', unavailable)
    # Its wake could not be created: the pass reports more work, so a later pass creates it.
    assert service.has_pending(UID, now=at(7201))
    woken = []
    monkeypatch.setattr(service, 'enqueue', lambda uid, **kwargs: woken.append(kwargs))
    assert not service.has_pending(UID, now=at(7201))
    assert woken == [{'at': hold, 'settlement': True, 'source': 'self_settle'}]


@pytest.mark.asyncio
async def test_a_settlement_wake_that_cannot_be_created_is_reported_as_more_work(monkeypatch):
    from google.api_core.exceptions import ServiceUnavailable

    attempts = []

    async def blocking(pool, fn, *args, **kwargs):
        if fn is service.enqueue:
            attempts.append(kwargs)
            raise ServiceUnavailable('injected CreateTask failure')
        return fn(*args, **kwargs)

    async def no_wait(seconds):
        return None

    monkeypatch.setattr(service, 'run_blocking', blocking)
    monkeypatch.setattr(service.asyncio, 'sleep', no_wait)
    monkeypatch.setattr(service, 'live_title_enabled', lambda: False)
    now = ARRIVAL + LOCK - timedelta(seconds=5)
    recordings = {'f1': synced('f1', T0, 120, ARRIVAL, **{outline.SETTLE_UNTIL: ARRIVAL + LOCK})}
    unscheduled = await service._after_projection(
        UID, 'builder', 'token', [], recordings, [], {}, derive=False, on_open=False, moved=set(),
        custom_timing=False, silence_gap=LOCK, lock_delay=LOCK, now=now,
    )  # fmt: skip
    assert unscheduled is True
    assert (
        attempts
        == [{'at': ARRIVAL + LOCK, 'settlement': True, 'source': 'self_settle'}] * service.SETTLEMENT_WAKE_ATTEMPTS
    )


# Round 4 review replays and the audit of the new path (synthetic rows): each failed on 46c4b82471.


@pytest.mark.asyncio
async def test_an_unreadable_coverage_stamp_cannot_block_an_ordinary_card(strict, monkeypatch):
    from database import recurring_voice_privacy
    from tests.unit.test_conversations_v3_review import MemoryQuery

    # A legacy row's optional recorded_start is not an instant: coverage parsing raised before any commit, where
    # main publishes the ordinary card.
    monkeypatch.setenv('CONVERSATIONS_V3_SETTLE_ON_LANDING', 'on')
    rows = [
        recording('held', 0, 7200, client_device_id='a', sync_content_revision=1),
        recording('newer-same-device', 6000, 6060, client_device_id='a'),
        recording('ordinary', 5000, 5100, client_device_id='b', recorded_start='legacy-invalid'),
    ]
    rows[-1]['transcript_segments'][0]['text'] *= 3
    for row in rows:
        put(strict, row)
    monkeypatch.setattr(store, 'account_deletion_blocks_user_work', lambda *args: False)
    monkeypatch.setattr(recurring_voice_privacy, 'filter_segments', lambda *args, **kwargs: None)
    db = MemoryQuery(as_documents(rows))

    def loader(uid, **options):
        return store.load(uid, **{**options, 'pending_limit': len(rows), 'firestore_client': db})

    assert await reconcile_at(strict, monkeypatch, at(7201), loader=loader) == 'committed'
    published = {rid for row in derived(strict) if not row.get('home_hidden') for rid in row['v3_recording_ids']}
    assert 'ordinary' in published


@pytest.mark.asyncio
async def test_a_failed_sibling_lookup_keeps_mains_plan_through_the_load_ladder(strict, monkeypatch):
    from google.api_core.exceptions import ServiceUnavailable

    from tests.unit.test_conversations_v3_review import MemoryQuery

    # The 32- and 8-seed loads overflow a real claim closure. The first one's sibling query fails: the smaller
    # loads read the spent allowance as an unloaded sibling and held the card past its deadline. Main publishes it.
    configure_loader(monkeypatch)
    monkeypatch.setenv('CONVERSATIONS_V3_SETTLE_ON_LANDING', 'on')
    seed = recording(
        'seed', 0, 7000, client_device_id='a', sync_content_revision=1, v3_settle_until=at(7300),
        v3_pending_since=at(7300),
    )  # fmt: skip
    seed['transcript_segments'][0]['text'] *= 3
    filler = [recording(f'ordinary-{n}', 2000 + n * 700, 7600, client_device_id='b') for n in range(31)]
    filler[0]['claims'] = [
        {'conversation_id': f'previous-{n}', 'start': at(2000), 'end': at(2050)} for n in range(store.DERIVED_LIMIT + 1)
    ]
    for row in [seed, *filler]:
        put(strict, row)
    stream = MemoryQuery.stream
    calls, attempts = [], []

    def fail_query(self, **options):
        if sibling_query(self):
            calls.append(self.cap)
            raise ServiceUnavailable('synthetic optional RunQuery interruption')
        return stream(self, **options)

    def loader(uid, **kwargs):
        page = kwargs.get('pending_limit', 32)
        try:
            result = store.load(uid, **{**kwargs, 'firestore_client': MemoryQuery(as_documents([seed, *filler]))})
        except service.Conflict as error:
            attempts.append((page, str(error)))
            raise
        attempts.append((page, bool(result[0]['seed'].get(outline.UNLOADED_PENDING_SIBLING))))
        return result

    monkeypatch.setattr(MemoryQuery, 'stream', fail_query)
    assert await reconcile_at(strict, monkeypatch, at(7360), loader=loader) == 'committed'
    assert attempts == [(32, 'v3_derived_budget'), (8, 'v3_derived_budget'), (1, False)]
    assert len(calls) == 1  # the failure ends the lookup for the whole pass
    published = {rid for row in derived(strict) if not row.get('home_hidden') for rid in row['v3_recording_ids']}
    assert 'seed' in published


@pytest.mark.parametrize(
    'bad, covered',
    [
        # An unreadable field counts as absent: the next readable one still proves coverage.
        ({'recorded_start': 'legacy-invalid'}, True),
        ({'server_batch_audio_end': 1e20}, True),
        # With no readable end left there is no coverage.
        ({'recorded_end': 17}, False),
        ({'server_batch_audio_end': 1e20, 'recorded_end': 'legacy-invalid'}, False),
    ],
)
def test_unreadable_coverage_fields_count_as_absent(bad, covered):
    first = synced('f1', T0, 120, ARRIVAL)
    newer = talk('live', ARRIVAL - timedelta(minutes=10), 590, ARRIVAL, status='in_progress')
    silence = talk(
        'silence', T0 + timedelta(seconds=120), 320, ARRIVAL, record_lane_owner='batch_live_v1',
        record_projection_revision=1, recorded_end=T0 + timedelta(seconds=440), transcript_segments=[],
    )  # fmt: skip
    silence.update(bad)
    groups = stretches([first, silence, newer], ARRIVAL, settle_older=True)
    # Nothing raises: covered, the older file is planned as on main; uncovered, it keeps waiting.
    assert [outline.group_rids(group) for group in groups] == ([{'f1'}, {'live'}] if covered else [{'live'}])


def test_an_unreadable_stored_deadline_is_no_hold():
    first = synced('f1', T0, 120, ARRIVAL - LOCK, **{policy.SETTLE_UNTIL_FIELD: 'not-an-instant'})
    groups = stretches([first], ARRIVAL + timedelta(seconds=5), settle_older=True)
    # Only the stored deadline could hold it (its landing is past the lock delay): unreadable, it keeps main's plan.
    assert [outline.group_rids(group) for group in groups] == [{'f1'}]


@pytest.mark.parametrize(
    'bad',
    [
        {'started_at': 'not-an-instant', 'recorded_start': 3},
        {'server_batch_audio_start': 1e20},
        {'audio_files': [{'duration': 10**15}, {'duration': float('nan')}, {'started_at': 'x', 'duration': 30}]},
        {'last_speech_at': 'x', 'sync_recorded_end_at': 7, 'finished_at': 'x', 'created_at': [], 'arrival_at': {}},
    ],
)
def test_capture_spans_read_unreadable_fields_as_absent(bad):
    row = synced('f1', T0, 120, ARRIVAL, recorded_end=T0 + timedelta(seconds=120))
    row.update(bad)
    start, end = outline.capture_span_without_transcript(row, LOCK)
    assert start is None or (isinstance(start, datetime) and isinstance(end, datetime) and end >= start)


@pytest.mark.parametrize(
    'stamps',
    [
        {'v3_pending_since': at(7600), 'v3_settle_until': 'not-an-instant'},
        {'v3_pending_since': 'not-an-instant', 'v3_settle_until': at(7600)},
        {'v3_pending_since': at(7600), 'v3_settle_until': 17},
    ],
)
def test_unreadable_pending_stamps_count_as_owed_work(monkeypatch, stamps):
    from tests.unit.test_conversations_v3_review import MemoryQuery

    odd = recording('odd', 100, 7200, client_device_id='a', sync_content_revision=1, **stamps)
    db = MemoryQuery(as_documents([odd]))
    monkeypatch.setattr(store, 'get_firestore_client', lambda: db)
    monkeypatch.setattr(service, 'enqueue', lambda uid, **kwargs: None)
    # Not a readable hold: owed work, as main counts every pending source; nothing raises.
    assert service.has_pending(UID, now=at(7201))


def test_a_failed_pending_order_read_keeps_mains_answer(monkeypatch):
    from google.api_core.exceptions import ServiceUnavailable

    from tests.unit.test_conversations_v3_review import MemoryQuery

    hold = at(7500)
    held = recording(
        'held', 0, 7200, v3_pending_since=hold, v3_settle_until=hold, client_device_id='a', sync_content_revision=1
    )
    db = MemoryQuery(as_documents([held]))
    monkeypatch.setattr(store, 'get_firestore_client', lambda: db)
    stream = MemoryQuery.stream

    def fail_ordered(self, **options):
        if self.orders:
            raise ServiceUnavailable('synthetic pending-order read failure')
        return stream(self, **options)

    monkeypatch.setattr(MemoryQuery, 'stream', fail_ordered)
    # Main counts the held source as owed work; without the narrowing read, so does the head.
    assert service.has_pending(UID, now=at(7201))


def test_a_failed_lookup_ends_it_for_every_later_load_attempt(monkeypatch):
    from google.api_core.exceptions import ServiceUnavailable

    from tests.unit.test_conversations_v3_review import MemoryQuery
    from utils.conversations.v3 import SiblingReads

    configure_loader(monkeypatch)
    monkeypatch.setenv('CONVERSATIONS_V3_SETTLE_ON_LANDING', 'on')
    rows = held_clusters(2, 100)
    stream = MemoryQuery.stream
    calls = []

    def fail_once(self, **options):
        if sibling_query(self):
            calls.append(self.cap)
            if len(calls) == 1:
                raise ServiceUnavailable('synthetic optional RunQuery interruption')
        return stream(self, **options)

    monkeypatch.setattr(MemoryQuery, 'stream', fail_once)
    reads = SiblingReads()
    for page in (32, 8, 1):
        loaded, _, _ = store.load(
            UID, pending_limit=page, firestore_client=MemoryQuery(as_documents(rows)), sibling_reads=reads
        )
        assert not any(row.get(outline.UNLOADED_PENDING_SIBLING) for row in loaded.values())
    assert len(calls) == 1 and reads.failed


# Containment: with the owner allowlist empty (the default), every path is main's.


@pytest.mark.asyncio
@pytest.mark.parametrize('owners', ['', 'abcdef012345'])
async def test_with_the_owner_off_the_allowlist_each_file_is_planned_on_arrival(strict, monkeypatch, owners):
    monkeypatch.setenv('CONVERSATIONS_V3_SETTLE_OLDER_OWNERS', owners)
    monkeypatch.delenv('CONVERSATIONS_V3_SETTLE_ON_LANDING', raising=False)
    for index, (rid, start) in enumerate([('f1', T0), ('f2', T0 + timedelta(seconds=121))]):
        now = ARRIVAL + timedelta(seconds=60 * index)
        live_until(strict, now)
        put(strict, synced(rid, start, 120, now))
        assert await reconcile_at(strict, monkeypatch, now + timedelta(seconds=2)) == 'committed'
        assert policy.SETTLE_UNTIL_FIELD not in strict.rows[path(rid)]
    # Main's plan: the first file finished on arrival. The second, 3 s later in the same planned conversation, joins
    # its locked card (H15 (CONVERSATIONS_V3_ONE_STRETCH_MERGE)) instead of becoming a card of its own.
    assert [row['v3_recording_ids'] for row in derived(strict) if 'live' not in row['v3_recording_ids']] == [
        ['f1', 'f2'],
    ]


def test_with_the_owner_off_the_allowlist_the_loader_and_has_pending_are_mains(monkeypatch):
    from tests.unit.test_conversations_v3_review import MemoryQuery

    monkeypatch.setenv('CONVERSATIONS_V3_SETTLE_OLDER_OWNERS', '')
    configure_loader(monkeypatch)
    rows = held_clusters(2, 100)
    db = MemoryQuery(as_documents(rows))
    loaded, _, _ = store.load(UID, pending_limit=32, firestore_client=db)
    # No sibling lookup ran: no query with the lookup's two-sided capture-time window.
    lookups = [
        filters
        for filters, _cap, _after in db.calls
        if ('v3_pending', '==', True) in filters and any(f == 'started_at' and op == '<=' for f, op, _v in filters)
    ]
    assert len(loaded) == 32 and lookups == []
    assert not any(row.get(outline.UNLOADED_PENDING_SIBLING) for row in loaded.values())
    # has_pending is main's read: ids only, and a held source is owed work like any other.
    db.calls.clear()
    monkeypatch.setattr(store, 'get_firestore_client', lambda: db)
    held = recording('held', 0, 7200, v3_pending_since=at(7500), v3_settle_until=at(7500), **{'client_device_id': 'a'})
    db.rows[f'/users/{UID}/conversations/held'] = held
    assert service.has_pending(UID, {row['id'] for row in rows}, now=at(7201))
    assert [cap for _filters, cap, _after in db.calls] == [len(rows) + 1]


@pytest.mark.asyncio
async def test_with_the_owner_off_the_allowlist_the_commit_writes_no_settlement_field(monkeypatch):
    # A stored deadline from an earlier admission is left as it is; nothing reads or writes it while off.
    monkeypatch.setenv('CONVERSATIONS_V3_SETTLE_OLDER_OWNERS', '')
    woken = []

    async def blocking(pool, fn, *args, **kwargs):
        if fn is service.enqueue:
            woken.append(kwargs)

    monkeypatch.setattr(service, 'run_blocking', blocking)
    monkeypatch.setattr(service, 'live_title_enabled', lambda: False)
    recordings = {'f1': synced('f1', T0, 120, ARRIVAL)}
    unscheduled = await service._after_projection(
        UID, 'builder', 'token', [], recordings, [], {}, derive=False, on_open=False, moved=set(),
        custom_timing=False, silence_gap=LOCK, lock_delay=LOCK, now=ARRIVAL,
    )  # fmt: skip
    assert unscheduled is False and woken == []


# Round 5 review replays (synthetic rows, the owner on the allowlist): each failed on 8c48da5abd.


def home_sources(strict):
    return {rid for row in derived(strict) if not row.get('home_hidden') for rid in row.get('v3_recording_ids', [])}


async def run_with_rows(strict, monkeypatch, now, rows):
    from database import recurring_voice_privacy
    from tests.unit.test_conversations_v3_review import MemoryQuery

    monkeypatch.setattr(store, 'account_deletion_blocks_user_work', lambda *args: False)
    monkeypatch.setattr(recurring_voice_privacy, 'filter_segments', lambda *args, **kwargs: None)
    db = MemoryQuery(as_documents(rows))

    def loader(uid, **options):
        return store.load(uid, **{**options, 'pending_limit': len(rows), 'firestore_client': db})

    return await reconcile_at(strict, monkeypatch, now, loader=loader)


@pytest.mark.asyncio
async def test_an_out_of_range_landing_on_an_ordinary_older_row_cannot_block_publication(strict, monkeypatch):
    from datetime import timezone

    # A Firestore-representable year-9999 landing overflowed the deadline sum before any commit.
    monkeypatch.setenv('CONVERSATIONS_V3_SETTLE_ON_LANDING', 'on')
    rows = [
        recording(
            'ordinary', 0, 500, client_device_id='a', v3_speech_landed_at=datetime.max.replace(tzinfo=timezone.utc)
        ),
        recording('newer', 1000, 1060, client_device_id='a'),
    ]
    for row in rows:
        row['transcript_segments'][0]['text'] *= 3
        put(strict, row)
    assert await run_with_rows(strict, monkeypatch, at(1500), rows) == 'committed'
    assert home_sources(strict) == {'ordinary', 'newer'}


@pytest.mark.asyncio
async def test_a_corrupt_sync_end_is_no_provenance(strict, monkeypatch):
    # A malformed sync_recorded_end_at made a normal recording count as device sync: it was withheld.
    monkeypatch.setenv('CONVERSATIONS_V3_SETTLE_ON_LANDING', 'on')
    rows = [
        recording('ordinary', 0, 1500, client_device_id='a', sync_recorded_end_at='legacy-invalid'),
        recording('newer', 1000, 1060, client_device_id='a'),
    ]
    for row in rows:
        row['transcript_segments'][0]['text'] *= 3
        put(strict, row)
    assert await run_with_rows(strict, monkeypatch, at(1501), rows) == 'committed'
    assert home_sources(strict) == {'ordinary', 'newer'}


@pytest.mark.parametrize('revision', ['1', True, 0, -2, 1.0, None])
def test_only_a_positive_integer_sync_revision_is_provenance(revision):
    assert not outline.device_sync_landing({'sync_content_revision': revision, 'sync_recorded_end_at': at(60)})
    assert outline.device_sync_landing({'sync_content_revision': 3})
    assert not outline.device_sync_landing({'sync_content_revision': 3, 'sync_live_target': True})


@pytest.mark.asyncio
@pytest.mark.parametrize('candidate', ['unknown-device', 'at-silence-boundary'])
async def test_an_off_page_candidate_without_evidence_does_not_extend_a_hold(strict, monkeypatch, candidate):
    from tests.unit.test_conversations_v3_review import MemoryQuery

    # A capture with no device ID, or one exactly a silence gap away, held the seed across three passes.
    configure_loader(monkeypatch)
    monkeypatch.setenv('CONVERSATIONS_V3_SETTLE_ON_LANDING', 'on')
    seed = recording(
        'seed', 650, 1000, client_device_id='a', sync_content_revision=1, v3_settle_until=at(1300),
        v3_pending_since=at(1300), recorded_end=at(710),
    )  # fmt: skip
    if candidate == 'unknown-device':
        unrelated = recording(
            'unrelated', 600, 1310, client_device_id=None, recorded_end=at(660), v3_pending_since=at(1500)
        )
    else:
        unrelated = recording(
            'unrelated', 290, 1310, client_device_id='a', recorded_end=at(350), v3_pending_since=at(1500),
            sync_content_revision=1,
        )  # fmt: skip
        # Exactly 300 seconds of silence splits the groups even when both rows are loaded.
        groups = outline.stretches([seed, unrelated], at(1330), silence_gap=LOCK, lock_delay=LOCK, continuity=True)
        assert len(groups) == 2
    rows = [seed, unrelated]
    for row in rows:
        row['transcript_segments'][0]['text'] *= 3
        put(strict, row)
    load, has_pending, conversations = store.load, service.has_pending, store.user_conversations
    pages = []

    def view():
        return MemoryQuery({'/' + '/'.join(key): row for key, row in strict.rows.items()})

    def pending(uid, *args):
        with monkeypatch.context() as lookup:
            lookup.setattr(store, 'user_conversations', lambda db, user: conversations(view(), user))
            return has_pending(uid, *args, now=at(1330))

    def loader(uid, **options):
        monkeypatch.setattr(service, 'has_pending', pending)
        loaded = load(uid, **{**options, 'pending_limit': 1, 'firestore_client': view()})
        pages.append(list(loaded[0]))
        return loaded

    monkeypatch.setattr(service, 'enqueue', lambda *args, **kwargs: None)
    assert await reconcile_at(strict, monkeypatch, at(1330), loader=loader) == 'committed'
    assert 'seed' in home_sources(strict)


@pytest.mark.parametrize('owners', ['*', ''])
def test_an_owed_row_read_before_a_stream_failure_is_kept(monkeypatch, owners):
    from google.api_core.exceptions import ServiceUnavailable

    from tests.unit.test_conversations_v3_review import MemoryQuery

    monkeypatch.setenv('CONVERSATIONS_V3_SETTLE_OLDER_OWNERS', owners)
    db = MemoryQuery(as_documents([recording('owed', 500, 1000)]))
    original_stream = MemoryQuery.stream

    def fail_after_owed(query, **options):
        yield from original_stream(query, **options)
        if any(field == 'v3_pending' for field, _, _ in query.filters):
            raise ServiceUnavailable('synthetic interruption after the first owed snapshot')

    monkeypatch.setattr(MemoryQuery, 'stream', fail_after_owed)
    monkeypatch.setattr(store, 'get_firestore_client', lambda: db)
    assert service.has_pending(UID, deferred={'held-one', 'held-two'})


@pytest.mark.asyncio
@pytest.mark.parametrize('field', ['stored-deadline', 'coverage-end'])
async def test_an_out_of_range_deadline_or_coverage_end_cannot_block_publication(strict, monkeypatch, field):
    from datetime import timezone

    monkeypatch.setenv('CONVERSATIONS_V3_SETTLE_ON_LANDING', 'on')
    seed = recording('seed', 0, 1500, client_device_id='a', sync_content_revision=1)
    newer = recording('newer', 1000, 1060, client_device_id='a', recorded_end=at(1060))
    ordinary = recording('ordinary', 500, 560, client_device_id='b', recorded_end=at(560))
    limit = datetime.max.replace(tzinfo=timezone.utc)
    if field == 'stored-deadline':
        seed['v3_settle_until'] = limit
    else:
        ordinary['recorded_start'] = at(65)
        ordinary['recorded_end'] = limit
    rows = [seed, newer, ordinary]
    for row in rows:
        row['transcript_segments'][0]['text'] *= 3
        put(strict, row)
    assert await run_with_rows(strict, monkeypatch, at(1501), rows) == 'committed'
    assert 'ordinary' in home_sources(strict)


@pytest.mark.asyncio
async def test_an_optional_stream_cannot_consume_the_builder_lease(strict, monkeypatch):
    from datetime import timezone

    from google.api_core.exceptions import DeadlineExceeded

    from tests.unit.test_conversations_v3_review import MemoryQuery

    # The optional query inherited RunQuery's 300 s timeout: the 240 s builder lease ran out and the pass raced.
    started = datetime.now(timezone.utc)
    elapsed = 0
    original_stream = MemoryQuery.stream

    class LeaseClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return started + timedelta(seconds=elapsed)

    def stall_optional_query(query, **options):
        nonlocal elapsed
        if sibling_query(query):
            elapsed += options.get('timeout') or 300  # the pinned Firestore RunQuery default is 300 s
            raise DeadlineExceeded('synthetic optional transport timeout')
        return original_stream(query, **options)

    monkeypatch.setattr(store.leases, 'datetime', LeaseClock)
    monkeypatch.setattr(MemoryQuery, 'stream', stall_optional_query)
    monkeypatch.setenv('CONVERSATIONS_V3_SETTLE_ON_LANDING', 'on')
    rows = [
        recording('seed', 0, 1500, client_device_id='a', sync_content_revision=1),
        recording('ordinary', 1000, 1060, client_device_id='b'),
    ]
    for row in rows:
        row['transcript_segments'][0]['text'] *= 3
        put(strict, row)
    assert await run_with_rows(strict, monkeypatch, at(1501), rows) == 'committed'
    assert 'ordinary' in home_sources(strict)
    assert 0 < elapsed <= store.SIBLING_QUERY_SECONDS


@pytest.mark.parametrize(
    'stamp, delta',
    [
        (datetime(9999, 12, 31, 23, 0, tzinfo=timezone_utc()), timedelta(hours=2)),
        (datetime(2099, 12, 31, 23, 0, tzinfo=timezone_utc()), timedelta(hours=2)),
        (datetime(2000, 1, 1, 0, 0, tzinfo=timezone_utc()), -timedelta(seconds=1)),
        (None, timedelta(seconds=1)),
    ],
)
def test_clock_sums_that_leave_the_sane_range_are_no_result(stamp, delta):
    assert outline.shifted(stamp, delta) is None
    assert outline.shifted(at(0), timedelta(seconds=300)) == at(300)


# Round 6 review replays: each failed on 4835648f91.

METRICS_PROBE = """
import os, sys
from fastapi import FastAPI
from fastapi.testclient import TestClient
from routers import conversations_v3_tasks, metrics as metrics_routes
from utils.conversations.v3 import metrics, service
app = FastAPI()
app.include_router(conversations_v3_tasks.router)
app.include_router(metrics_routes.router)
if sys.argv[1] == 'hold':
    metrics.settle_older().inc()
with TestClient(app) as client:
    text = client.get('/metrics', headers={'Authorization': 'Bearer test-only'}).text
print('present' if 'omi_conversations_v3_settle_older_total' in text else 'absent')
"""


@pytest.mark.parametrize('owners, step, exported', [('', 'import', 'absent'), ('*', 'hold', 'present')])
def test_the_settlement_counter_is_exported_only_once_a_hold_counts_it(owners, step, exported):
    import os
    import subprocess
    import sys

    # The counter was registered at import: /metrics exported omi_conversations_v3_settle_older_total 0.0 with the
    # allowlist empty, a series main does not have. A fresh process, as /metrics serves it.
    env = {**os.environ, 'CONVERSATIONS_V3_SETTLE_OLDER_OWNERS': owners, 'METRICS_SECRET': 'test-only'}
    backend = Path(__file__).resolve().parents[2]
    result = subprocess.run(
        [sys.executable, '-c', METRICS_PROBE, step], cwd=backend, env=env, capture_output=True, text=True, timeout=240
    )
    assert result.returncode == 0, result.stderr[-2000:]
    assert result.stdout.strip().splitlines()[-1] == exported


@pytest.mark.asyncio
@pytest.mark.parametrize('corrupt', [False, True])
async def test_an_out_of_range_landing_cannot_hide_another_files_valid_landing(strict, monkeypatch, corrupt):
    from datetime import timezone

    # A year-9999 landing on one of two files of the talk masked the other's recent landing: their card was
    # committed at once instead of held until the valid landing's deadline.
    f1 = recording('f1', 0, 1500, client_device_id='same', sync_content_revision=1)
    f2 = recording('f2', 70, 1500, client_device_id='same', sync_content_revision=1)
    newer = recording('live', 1300, 1490, client_device_id='same')
    if corrupt:
        f2['v3_speech_landed_at'] = datetime.max.replace(tzinfo=timezone.utc)
    for row in (f1, f2, newer):
        row['transcript_segments'][0]['text'] *= 3
        put(strict, row)
    assert await reconcile_at(strict, monkeypatch, at(1501)) == 'committed'
    assert not any('f1' in row['v3_recording_ids'] for row in derived(strict))
    assert [strict.rows[path(rid)].get(policy.SETTLE_UNTIL_FIELD) for rid in ('f1', 'f2')] == [at(1800), at(1800)]


@pytest.mark.asyncio
@pytest.mark.parametrize('owners', ['', '*'])
async def test_an_overdue_settlement_hold_keeps_a_shared_finish_deadline(strict, monkeypatch, owners):
    from copy import deepcopy

    from tests.unit.test_conversations_v3_review import MemoryQuery

    # One source held for a Finish (10:25:02) and past its settlement deadline: the commit rotated the earlier of
    # the two and moved the Finish deadline 29 s (to 10:25:31).
    monkeypatch.setenv('CONVERSATIONS_V3_SETTLE_OLDER_OWNERS', owners)
    monkeypatch.setenv('CONVERSATIONS_V3_SETTLE_ON_LANDING', 'on')
    f1 = recording(
        'f1', 0, 1000, client_device_id='same', sync_content_revision=1, v3_pending_since=at(1300),
        v3_settle_until=at(1300), recorded_end=at(1350),
    )  # fmt: skip
    f1['transcript_segments'][0]['text'] *= 3
    f1['transcript_segments'].append(dict(f1['transcript_segments'][0], id='after-cut', start=1300, end=1350))
    finish = recording(
        'finish', 1100, 1202, length=102, client_device_id='other', status='processing',
        record_lane_owner=store.LIVE_BATCH_OWNER, v3_manual_end=True, transcript_segments=[],
        record_sealed_at=at(1202).timestamp(),
    )  # fmt: skip
    sibling = recording(
        'unloaded-sibling', -40, 1500, client_device_id='same', sync_content_revision=1, v3_pending_since=at(1600),
        recorded_end=at(20),
    )  # fmt: skip
    rows = {row['id']: row for row in (f1, finish, sibling)}
    for row in rows.values():
        strict.rows[path(row['id'])] = deepcopy(row)
    loaded = []
    configure_loader(monkeypatch)

    def load(uid, **kwargs):
        result = store.load(
            uid, **{**kwargs, 'pending_limit': 2, 'firestore_client': MemoryQuery(as_documents(rows.values()))}
        )
        loaded.append(result[0])
        return result

    assert await reconcile_at(strict, monkeypatch, at(1501), loader=load) == 'committed'
    assert loaded[0]['f1'][outline.HOLD_UNTIL] == at(1502)
    if owners:
        assert loaded[0]['f1'][outline.SETTLE_UNTIL] == at(1300)
    assert strict.rows[path('f1')]['v3_pending_since'] <= at(1502)


def test_an_overdue_settlement_deadline_is_rotated_before_it_meets_other_wakes():
    from utils.conversations.v3 import SETTLE_RETRY

    now = at(1501)
    finish_soon = {'_v3_hold_until': at(1502), '_v3_settle_until': at(1300)}
    finish_late = {'_v3_hold_until': at(2000), '_v3_settle_until': at(1300)}
    settle_ahead = {'_v3_hold_until': at(2000), '_v3_settle_until': at(1700)}
    wakes = preview_wakes([], {'a': finish_soon, 'b': finish_late, 'c': settle_ahead}, now=now)
    assert wakes == {'a': at(1502), 'b': now + SETTLE_RETRY, 'c': at(1700)}
    # Without ``now`` (main's callers), nothing is rotated.
    assert preview_wakes([], {'a': finish_soon})['a'] == at(1300)


@pytest.mark.parametrize('lock', [None, '900'])
@pytest.mark.parametrize('owners', ['', '*'])
def test_the_landing_switch_off_stops_pending_holds_and_their_wakes(monkeypatch, owners, lock):
    from config import conversations_v3 as cfg
    from tests.unit.test_conversations_v3_review import MemoryQuery

    # CONVERSATIONS_V3_SETTLE_ON_LANDING=off at the default timing, and at custom timing (a 900 s lock), where the
    # builder itself still settles on landing as on main: a listed owner's has_pending still skipped a stored
    # future hold and re-created its settlement wake.
    monkeypatch.setenv('CONVERSATIONS_V3_SETTLE_OLDER_OWNERS', owners)
    monkeypatch.setenv('CONVERSATIONS_V3_SETTLE_ON_LANDING', 'off')
    if lock is None:
        monkeypatch.delenv('CONVERSATIONS_V3_LOCK_SECONDS', raising=False)
        assert cfg.boundary_seconds(cohesion=True) == (300, 300)
        assert not cfg.settle_on_landing_enabled(custom_timing=False, cohesion=True, derive=False)
    else:
        monkeypatch.setenv('CONVERSATIONS_V3_LOCK_SECONDS', lock)
        assert cfg.boundary_seconds(cohesion=True) == (300, 900)
        assert cfg.settle_on_landing_enabled(custom_timing=True, cohesion=True, derive=False)  # main's builder
    assert not cfg.settle_older_enabled(UID)
    sent = []
    monkeypatch.setenv('CONVERSATIONS_V3_TASKS_URL', 'https://test.invalid')
    monkeypatch.setattr(triggers, 'enqueue_named_task', lambda *args, **kwargs: sent.append(args) or True)
    triggers.enqueue(UID, source='self_settle', at=at(1800), settlement=True)
    assert sent == []
    held = recording(
        'held', 0, 1500, v3_pending_since=at(1800), v3_settle_until=at(1800), sync_content_revision=1,
        client_device_id='same',
    )  # fmt: skip
    db = MemoryQuery(as_documents([held]))
    monkeypatch.setattr(store, 'get_firestore_client', lambda: db)
    wakes = []
    monkeypatch.setattr(service, 'enqueue', lambda *args, **kwargs: wakes.append(kwargs))
    assert service.has_pending(UID, now=at(1501)) and wakes == []
