"""Device-sync speech can land after a builder loads its inputs and before its commit."""

from datetime import timedelta

import pytest

from database import conversations_v3 as store
from tests.unit.test_conversations_v3_claim_growth import UID, owners_import as owners_import, path, strict as strict
from tests.unit.test_conversations_v3_live_passes import T0, derived, put_recording, reconcile_at, speech, timing


@pytest.mark.asyncio
@pytest.mark.parametrize('enabled', [True, False])
async def test_sync_landing_during_lock_keeps_one_card(strict, monkeypatch, enabled):
    timing(monkeypatch, 300, 300)
    if not enabled:
        monkeypatch.setenv('CONVERSATIONS_V3_SETTLE_ON_LANDING', 'off')
    landed = T0 + timedelta(hours=2)
    lock = landed + timedelta(minutes=6)
    turns = [{**s, 'text': f"turn {s['id']} " + 'words ' * 48} for s in speech(8)]
    put_recording(strict, turns[:4], status='completed', landed=landed)
    source = strict.rows[path('r')]
    source.update(sync_content_revision=1, client_device_id='test-device')

    def load(uid, **kwargs):
        snapshot = {**source, '_v3_revision': 1, '_v3_fence': store.source_fence(source)}
        # A competing task cannot take the builder lease. The sync speech writer needs no such lease.
        assert store.leases.acquire(UID, 'builder', firestore_client=strict) is None
        put_recording(strict, turns, status='completed', landed=lock)
        strict.rows[path('r')].update(sync_content_revision=2, _test_revision=2)
        return {'r': snapshot}, {}, []

    first = await reconcile_at(strict, monkeypatch, lock, loader=load)
    pending_retry = not derived(strict) and strict.rows[path('r')]['v3_pending']
    assert await reconcile_at(strict, monkeypatch, lock + timedelta(minutes=7)) == 'committed'
    rows = derived(strict)
    # Off, the first pass commits turns 0-3; turns 4-7 then join that locked card (H15 (CONVERSATIONS_V3_ONE_STRETCH_MERGE)).
    assert len(rows) == 1, (first, len(rows))
    assert first == ('raced' if enabled else 'committed')
    assert pending_retry is enabled
    assert all(not row['home_hidden'] for row in rows)
    assert [s['id'] for row in rows for s in row['transcript_segments']] == [s['id'] for s in speech(8)]


@pytest.mark.asyncio
@pytest.mark.parametrize('sibling', ['same_file', 'same_upload_run', 'different_file', 'trusted', 'switch_off'])
async def test_late_receipt_sibling_after_a_published_card(strict, monkeypatch, sibling):
    timing(monkeypatch, 300, 300)
    monkeypatch.setenv('CONVERSATIONS_V3_ABSORB_LATE_SPEECH', 'off' if sibling == 'switch_off' else 'on')
    start = T0 + timedelta(hours=1)
    put_recording(strict, speech(3), status='completed', landed=start)
    first = strict.rows[path('r')]
    first.update(
        sync_content_revision=1,
        client_device_id='ios_test',
        clock='imported',
        capture_time_trust='untrusted',
        v3_receipt_file='1' * 64,
        v3_receipt_run='a' * 64,
    )
    assert await reconcile_at(strict, monkeypatch, start + timedelta(minutes=7)) == 'committed'
    [published] = derived(strict)
    second = {
        **first,
        'id': 's',
        'started_at': T0 + timedelta(seconds=90),
        'finished_at': T0 + timedelta(seconds=178),
        'claims': [],
        'v3_pending': True,
        'v3_speech_landed_at': start + timedelta(minutes=9),
        'transcript_segments': [{**s, 'id': f"late-{s['id']}", 'text': 'later ' * 12} for s in speech(3)],
        'v3_receipt_file': ('1' if sibling in {'same_file', 'switch_off'} else '2') * 64,
        'v3_receipt_run': ('a' if sibling == 'same_upload_run' else 'b') * 64,
    }
    if sibling == 'trusted':
        second.update(capture_time_trust=None, clock='device', v3_receipt_file='1' * 64)
    strict.rows[path('s')] = second
    assert await reconcile_at(strict, monkeypatch, start + timedelta(minutes=16)) == 'committed'
    rows = derived(strict)
    if sibling in {'same_file', 'same_upload_run'}:
        assert len(rows) == 1
        assert rows[0]['id'] == published['id']
        assert set(rows[0]['v3_recording_ids']) == {'r', 's'}
        assert rows[0]['finished_at'] == second['finished_at']
        assert len(rows[0]['transcript_segments']) == 6
        assert strict.rows[path('s')]['claims'][0]['conversation_id'] == published['id']
    else:
        assert len(rows) == 2


@pytest.mark.parametrize('case', ['manual', 'gap', 'mixed_owner', 'protected_neighbour', 'spent_rewrite'])
def test_receipt_tail_respects_published_boundaries(case):
    from utils.conversations.v3 import planner

    source = {'capture_time_trust': 'untrusted', 'v3_receipt_file': 'b' * 64, 'claims': []}
    recordings = {'a': dict(source), 'b': dict(source), 'other': {'claims': []}}
    step = timedelta(seconds=12)
    end = T0 + step
    later = end + (timedelta(minutes=6) if case == 'gap' else step)
    card = {
        'id': 'p',
        'started_at': T0,
        'finished_at': end,
        'status': 'completed',
        'v3_recording_ids': ['a', 'other'] if case == 'mixed_owner' else ['a'],
        'manual_end': case == 'manual',
        'v3_rewrites': int(case == 'spent_rewrite'),
    }
    existing = {'p': card}
    if case == 'protected_neighbour':
        existing['other'] = {**card, 'id': 'other', 'started_at': end + step / 2, 'finished_at': later, 'deleted': True}
    recordings['a']['claims'] = [{'conversation_id': 'p', 'start': T0, 'end': end}]

    def line(rid, start):
        return {
            'conversation_id': rid,
            'text': 'synthetic',
            'start': start,
            'end': start + step,
            'segment': {'id': rid},
        }

    window = {'lines': [line('a', T0), line('b', later)], 'finished': True}
    kept = planner.preserve_finished_windows([window], existing, recordings, absorb_late=True, now=later + step)
    assert all(not tile.get('_absorbed_late') for tile in kept)
    assert any([l['conversation_id'] for l in tile['lines']] == ['b'] for tile in kept)


@pytest.mark.parametrize('pause_s', [180, 1])
def test_trusted_tail_meets_the_edge_even_on_the_same_recording(pause_s):
    """A later file on the card's own recording after a pause stays the settle-older hold's case (#26771, owner
    allowlist; scenario sync_second_file_five_minutes_later_unlisted). Only a touching edge joins here."""
    from types import SimpleNamespace

    from utils.conversations.v3 import late_sync

    step = timedelta(seconds=10)
    first_end = T0 + step
    tail_start = first_end + timedelta(seconds=pause_s)
    row = {
        'clock': 'device',
        'client_device_id': 'ios_first',
        'source': 'omi',
        'sync_content_revision': 2,
        'v3_speech_landed_at': tail_start + timedelta(minutes=10),
    }
    card = {'id': 'p', 'started_at': T0, 'finished_at': first_end, 'v3_recording_ids': ['r']}
    lines = [
        {'conversation_id': 'r', 'start': T0, 'end': first_end},
        {'conversation_id': 'r', 'start': tail_start, 'end': tail_start + step},
    ]
    owners = [card, None]
    late_sync.extend_tail(
        owners,
        lines,
        {'r': row},
        {'p': card},
        SimpleNamespace(owner_of=lambda line: None),
        eligible=lambda owner: True,
        reach=timedelta(minutes=5),
        cap=timedelta(hours=2),
    )
    assert (owners[1] is card) is (pause_s == 1)


@pytest.mark.parametrize('same', [True, False])
def test_earlier_estimated_speech_needs_a_shared_anchor(same):
    from utils.conversations.v3 import late_sync

    source = {'capture_time_trust': 'untrusted', 'v3_receipt_file': 'b' * 64}
    clock = late_sync.clock_partition({'v3_recording_ids': ['first']}, {'first': source})
    incoming = {**source, 'v3_receipt_file': ('b' if same else 'c') * 64}
    assert late_sync.can_prepend(clock, incoming) is same
    assert not late_sync.can_prepend(clock, {})
    assert not late_sync.can_prepend(None, incoming)


@pytest.mark.asyncio
@pytest.mark.parametrize('case', ['same_device', 'other_device', 'live', 'pause', 'burst', 'long_pause'])
async def test_independent_sync_file_arrives_between_builder_passes(strict, monkeypatch, case):
    timing(monkeypatch, 300, 300)
    arrival = T0 + timedelta(hours=3)
    put_recording(strict, speech(3), status='completed', landed=arrival)
    first = strict.rows[path('r')]
    first.update(clock='device', client_device_id='ios_first', sync_content_revision=1)
    assert await reconcile_at(strict, monkeypatch, arrival + timedelta(minutes=6)) == 'committed'
    [card] = derived(strict)
    offset = timedelta(seconds={'burst': 154, 'long_pause': 215, 'pause': 140}.get(case, 90))
    second = {
        **first,
        'id': 's',
        'claims': [],
        'v3_pending': True,
        'client_device_id': 'ios_second' if case == 'other_device' else 'ios_first',
        'started_at': T0 + offset,
        'finished_at': first['finished_at'] + offset,
        'v3_speech_landed_at': arrival + timedelta(minutes=9) if case != 'live' else first['finished_at'] + offset,
        'transcript_segments': [{**s, 'text': 'continued ' * 11, 'id': f"next-{s['id']}"} for s in speech(3)],
    }
    if case in {'burst', 'long_pause'}:
        second['v3_speech_landed_at'] = arrival + timedelta(seconds=71)
    strict.rows[path('s')] = second
    assert await reconcile_at(strict, monkeypatch, arrival + timedelta(minutes=16)) == 'committed'
    rows = derived(strict)
    if case in {'same_device', 'burst'}:
        assert len(rows) == 1 and rows[0]['id'] == card['id']
        assert set(rows[0]['v3_recording_ids']) == {'r', 's'}
        assert len(rows[0]['transcript_segments']) == 6
    else:
        assert len(rows) == 2


@pytest.mark.parametrize(
    'case', ['same_origin', 'different_origin', 'unsealed', 'different_device', 'fresh', 'same_recording']
)
def test_closed_batch_live_requires_distinct_late_files_from_one_origin(case):
    from types import SimpleNamespace
    from utils.conversations.v3 import late_sync

    arrival = T0 + timedelta(hours=1)
    source = {
        'id': 'r',
        'source': 'omi',
        'status': 'completed',
        'clock': 'device',
        'record_lane_owner': 'batch_live_v1',
        'sync_live_target': True,
        'record_audio_closed': True,
        'client_device_id': 'test-phone',
        'listen_batch_producer': {'origin_id': 'test-origin'},
        'v3_speech_landed_at': arrival,
    }
    tail = dict(source, id='s', v3_speech_landed_at=arrival + timedelta(seconds=65))
    if case == 'different_origin':
        tail['listen_batch_producer'] = {'origin_id': 'other-origin'}
    if case == 'unsealed':
        tail['record_audio_closed'] = False
    if case == 'different_device':
        tail['client_device_id'] = 'other-phone'
    if case == 'fresh':
        tail['v3_speech_landed_at'] = T0 + timedelta(seconds=110)
    card = {'id': 'card', 'started_at': T0, 'finished_at': T0 + timedelta(seconds=20), 'v3_recording_ids': ['r']}
    lines = [
        {'conversation_id': 'r', 'start': T0, 'end': card['finished_at']},
        {
            'conversation_id': 'r' if case == 'same_recording' else 's',
            'start': T0 + timedelta(seconds=85),
            'end': T0 + timedelta(seconds=110),
        },
    ]
    owners = [card, None]
    late_sync.extend_tail(
        owners,
        lines,
        {'r': source, 's': tail},
        {'card': card},
        SimpleNamespace(owner_of=lambda _: None),
        eligible=lambda _: True,
        reach=timedelta(minutes=5),
        cap=timedelta(hours=2),
    )
    assert (owners[1] is card) is (case == 'same_origin')
    for row in (source, tail):
        current = {**row, 'recording': True}
        snapshot = {**current, '_v3_fence': store.source_fence(current)}
        assert store.speech_moved(snapshot, current) is (case != 'same_origin')


@pytest.mark.parametrize('carried', ['receipt', 'none', 'receipt_only'])
def test_card_that_carried_a_receipt_still_takes_a_batch_live_burst(carried):
    """Panel F2 on #27422: a corroborated receipt part on a batch-live card must not empty its clock partition."""
    from types import SimpleNamespace
    from utils.conversations.v3 import late_sync

    arrival = T0 + timedelta(hours=1)
    source = {
        'id': 'r',
        'source': 'omi',
        'status': 'completed',
        'clock': 'device',
        'record_lane_owner': 'batch_live_v1',
        'sync_live_target': True,
        'record_audio_closed': True,
        'client_device_id': 'test-phone',
        'listen_batch_producer': {'origin_id': 'test-origin'},
        'v3_speech_landed_at': arrival,
    }
    receipt = {
        'id': 'w',
        'source': 'omi',
        'client_device_id': 'test-phone',
        'clock': 'imported',
        'capture_time_trust': 'untrusted',
        'v3_receipt_file': 'a' * 64,
    }
    tail = dict(source, id='s', v3_speech_landed_at=arrival + timedelta(seconds=65))
    ids = {'receipt': ['r', 'w'], 'none': ['r'], 'receipt_only': ['w']}[carried]
    card = {'id': 'card', 'started_at': T0, 'finished_at': T0 + timedelta(seconds=20), 'v3_recording_ids': ids}
    lines = [
        {'conversation_id': ids[0], 'start': T0, 'end': card['finished_at']},
        {'conversation_id': 's', 'start': T0 + timedelta(seconds=85), 'end': T0 + timedelta(seconds=110)},
    ]
    owners = [card, None]
    late_sync.extend_tail(
        owners,
        lines,
        {'r': source, 'w': receipt, 's': tail},
        {'card': card},
        SimpleNamespace(owner_of=lambda _: None),
        eligible=lambda _: True,
        reach=timedelta(minutes=5),
        cap=timedelta(hours=2),
    )
    # A receipt alone has no trusted batch-live clock: it never borrows one from the tail.
    assert (owners[1] is card) is (carried != 'receipt_only')
