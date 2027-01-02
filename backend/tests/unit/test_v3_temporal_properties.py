"""Synthetic recorded time vs arrival time. Each pytest node ID includes its replay seed."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
import random

import pytest

from database import capture_groups, conversations_v3
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore, StrictFirestoreSnapshot
from utils.conversations import duplicate_capture
from utils.conversations.v3 import outline, planner

UID = 'synthetic'
DEVICE = 'ios_0123abcd'


def at(seconds):
    return datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=seconds)


def card(group, members):
    (window,) = planner.windows([group], [outline.fallback(group)])
    return planner.build(UID, window, {r['id']: r for r in members})


@pytest.mark.parametrize('seed', range(200), ids='seed-{}'.format)
def test_reconnect_finish_and_late_sync(seed):
    rng = random.Random(seed)
    # Beyond the silence timeout but inside the next socket's capture window.
    now = rng.randrange(460, 1049)

    def recording(rid, start):
        segments = [
            {'id': f'{rid}-{i}', 'text': f'{rid} word {i}', 'start': i * 10, 'end': i * 10 + rng.randrange(2, 9)}
            for i in range(rng.randrange(2, 9))
        ]
        rng.shuffle(segments)
        return {
            'id': rid,
            'recording': True,
            'source': 'omi',
            'status': 'completed',
            'client_device_id': DEVICE,
            'started_at': at(start),
            'finished_at': at(start + 80),
            'transcript_segments': segments,
        }

    previous = recording('a', 0)
    previous.update(finished_at=at(150), record_sealed_at=at(150).timestamp())
    end = rng.randrange(130, 151)
    previous['transcript_segments'] = [{'text': 'start', 'start': 0, 'end': end}]
    assert conversations_v3._live_cut(previous, at(now)) == at(end)
    successor = recording('b', 150)
    capturing = StrictFirestoreSnapshot(
        dict(successor, status='in_progress', record_lane_owner='batch_live_v1', transcript_segments=[])
    )
    capturing.id = 'b'
    conversations_v3._hold_on_first(previous, [capturing], DEVICE, at(now), lambda *_: False)
    (waiting,) = outline.stretches([previous], at(now))
    assert not waiting['finished'] and not waiting['locked']

    # Out-of-order speech, a duplicate capture and a second tap still yield one ended card.
    members = [previous, successor]
    cut = at(230 + rng.randrange(0, 15))
    (ended,) = outline.stretches(members, at(now), manual_cuts=[cut], continuity=True)
    assert ended['manual_end'] and ended['finished'] and ended['locked']
    first = card(ended, members)
    members.append(dict(deepcopy(successor), id='copy'))
    rng.shuffle(members)
    (replay,) = outline.stretches(
        members, at(now + 900), manual_cuts=[cut, cut + timedelta(milliseconds=500)], continuity=True
    )
    repeated = card(replay, members)
    assert replay['locked'] and repeated['manual_end']
    assert repeated['id'] == first['id']
    assert repeated['transcript_segments'] == first['transcript_segments']
    assert len(repeated['transcript_segments']) == 1 + len(successor['transcript_segments'])

    # Two adjacent, older sync files land in either order behind newer speech.
    # The second arrival moves the deadline even if its speech was earlier.
    files = [recording('left', -4000), recording('right', -3920)]
    rng.shuffle(files)
    arrival = at(now + 1000)
    last = arrival + timedelta(seconds=rng.randrange(1, 600))
    options = dict(settle_on_landing=True, settle_older=True)
    files[0].update(sync_content_revision=1, v3_speech_landed_at=arrival)
    (newer,) = outline.stretches([successor, files[0]], arrival, **options)
    assert outline.group_rids(newer) == {'b'}
    assert files[0][outline.SETTLE_UNTIL] == arrival + timedelta(minutes=10)
    files[1].update(sync_content_revision=1, v3_speech_landed_at=last)
    timeline = [successor, *files]
    rng.shuffle(timeline)
    due = last + timedelta(minutes=10)
    (newer,) = outline.stretches(timeline, due - timedelta(microseconds=1), **options)
    assert outline.group_rids(newer) == {'b'}
    assert all(file[outline.SETTLE_UNTIL] == due for file in files)
    old, newer = outline.stretches(timeline, due, **options)
    assert old['locked'] and old['finished'] and outline.group_rids(old) == {'left', 'right'}
    assert all(outline.SETTLE_UNTIL not in file for file in files)
    segments = card(old, timeline)['transcript_segments']
    assert [s['id'] for s in segments] == [
        f'{file["id"]}-{i}'
        for file in sorted(files, key=lambda f: f['started_at'])
        for i in range(len(file['transcript_segments']))
    ]


@pytest.mark.parametrize('seed', range(16))
def test_capture_join_rechecks_recorded_span_but_fences_stored_window(seed, monkeypatch):
    rng = random.Random(seed)
    store = StrictFirestore()
    monkeypatch.setattr(capture_groups, 'get_firestore_client', lambda: store)
    monkeypatch.setattr(duplicate_capture.conversations_db, 'get_firestore_client', lambda: store)

    def path(cid):
        return ('users', UID, 'conversations', cid)

    own = store.rows[path('phone')] = {
        'id': 'phone',
        'source': 'omi',
        'status': 'completed',
        'started_at': at(0),
        'finished_at': at(600),
        'recorded_start': at(0),
        'recorded_end': at(600),
        'transcript_segments': [{'start': 0, 'end': 60, 'text': ' '.join(f'word{i}' for i in range(50))}],
    }
    other = store.rows[path('desktop')] = dict(
        own,
        id='desktop',
        source='desktop',
        clock='imported',
        recorded_start=at(rng.uniform(0, 1)),
        recorded_end=at(rng.uniform(580, 599)),
    )

    def snapshot(uid, cid):
        current = store.rows[path(cid)]
        return deepcopy(current), capture_groups.transcript_fingerprint(current)

    monkeypatch.setattr(duplicate_capture.conversations_db, 'get_conversation_for_capture_check', snapshot)
    candidate, match = (duplicate_capture.capture_record(r, UID) for r in (own, other))
    assert match.finished_at != other['finished_at']
    if seed % 2:
        other['recorded_end'] += timedelta(seconds=1)
    duplicate_capture._group_confirmed_captures(UID, own, candidate, [match])
    groups = [store.rows[path(cid)].get('capture_group', {}).get('id') for cid in ('phone', 'desktop')]
    if seed % 2:
        assert groups == [None, None]
    else:
        assert groups[0] and groups[0] == groups[1]
