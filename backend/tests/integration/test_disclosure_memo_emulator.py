"""Real loopback reads and Commit hooks with a disposable Redis cell."""

from concurrent.futures import Future
from datetime import timedelta
import json
import time
from unittest.mock import Mock

import fakeredis
import pytest
from google.cloud import firestore

from database import (
    batch_privacy_write_fence as fence,
    disclosure_memo as memo,
    disclosure_redis,
    fsr_read_cache,
    privacy_check_metrics,
)
from database.batch_privacy_attempt import batch_privacy_attempt, token_version
from testing.firestore_read_budget import delta_reads, snapshot_reads
from tests.integration.test_conversations_v3_fewer_requests_firestore import DAY, pair as pair, recording
from tests.integration.test_recording_intervals_emulator import client_for, span
from tests.unit.test_conversations_v3_sync_repeats import LIVE_LINE
from utils.conversations import media_disclosure as media, recording_intervals as intervals
from utils.other.list_budget import ListReadBudget

SERVE = '{"disclosure_memo":100}'


class Inline:
    @staticmethod
    def submit(fn, *args, **kwargs):
        result = Future()
        result.set_result(fn(*args, **kwargs))
        return result


@pytest.fixture
def world(pair, monkeypatch):
    arm = pair.old
    uid = arm.user.id
    token = arm.client.collection(memo.PRIVACY_COLLECTION).document(memo.privacy_owner_key(uid))
    token.set({'generation': 4}, merge=True)
    cache = fakeredis.FakeRedis()
    monkeypatch.setattr(disclosure_redis, 'client', lambda: cache)
    monkeypatch.setenv('REDIS_DB_HOST', '127.0.0.1')
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', SERVE)
    row: dict = recording('copy', DAY, 1)
    row['transcript_segments'][0].update(text=LIVE_LINE, speaker_id_scope='sync:wal')
    return arm, token, cache, row


def prefetch(uid, row):
    budget = ListReadBudget(deadline_monotonic=time.monotonic() + 10)
    probes = intervals.page_probes(uid, [row], budget, True)
    probes.prefetch(Inline(), intervals.probe, media.has_markers, budget, True)
    return probes, budget


def test_home_shares_one_signed_cell_and_request_token(world):
    arm, token, cache, row = world
    uid = arm.user.id
    before = snapshot_reads()
    probes, budget = prefetch(uid, row)
    assert media.page_views(uid, [row], budget, Mock(), prefetched=probes) == {}
    assert budget.docs_scanned == delta_reads(before).reads == 4
    (key,) = cache.keys()
    assert json.loads(cache.get(key))[0][-1] == dict(cuts_clean=True, cut_windows=[], markers_clean=True)
    before = snapshot_reads()
    probes, budget = prefetch(uid, row)
    assert media.page_views(uid, [row], budget, Mock(), prefetched=probes) == {}
    assert budget.docs_scanned == delta_reads(before).reads == 1
    assert token_version(token.get()) is not None


@pytest.mark.asyncio
async def test_existing_live_get_is_consumed_once_not_reused_for_reload(world):
    arm, token, cache, row = world
    uid = arm.user.id
    intervals.evidence(uid, [row])
    async for _ in fsr_read_cache.request_read_scope():
        before = snapshot_reads()
        assert privacy_check_metrics.read_snapshot('tombstone', token, uid=uid).exists
        assert intervals.evidence(uid, [row]) == {}
        assert delta_reads(before).reads == 1
        assert intervals.evidence(uid, [row]) == {}
        assert delta_reads(before).reads == 2
        assert privacy_check_metrics.read_snapshot('tombstone', token, uid=uid).exists
        token.set({'generation': 5}, merge=True)
        assert not cache.keys()
        before = snapshot_reads()
        intervals.evidence(uid, [row])
        assert delta_reads(before).reads == 3


@pytest.mark.parametrize(
    'field,masked',
    [
        ('deleted_spans', False),
        ('send_blocked_spans', False),
        ('markers', False),
        ('deleted_spans', True),
        ('send_blocked_spans', True),
    ],
)
def test_dropped_invalidation_cannot_release_speech(world, field, masked, monkeypatch):
    arm, token, cache, row = world
    uid = arm.user.id
    marker = arm.user.collection('deleted_conversations').document('part')
    source = arm.coll.document('live')
    original: dict = recording('live', DAY, 1, owner_uid=uid)
    original['transcript_segments'][0].update(text=LIVE_LINE, speaker_id_scope='socket:0')
    source.set(original)
    if field != 'markers':
        marker.set({'erases_voice_samples': True})
    probes, _ = prefetch(uid, row)
    probes.finish_page()
    (key,) = cache.keys()
    raw = cache.get(key)
    before = token_version(token.get())
    dropped = Mock(side_effect=TimeoutError)
    monkeypatch.setattr(fence, 'invalidate_disclosure_memo', dropped)
    if field == 'markers':
        marker.set({'erases_voice_samples': True})
    elif masked:
        # This branch exercises the expanded field contract ahead of the writer rollout.
        monkeypatch.setattr(
            fence, '_CONVERSATION_FIELDS', fence.CONVERSATION_AUTHORITY_FIELDS.union(intervals.PROBE_FIELDS)
        )
        source.update({field: [span(0, 6)]})
    else:
        source.set({**original, field: [span(0, 6)]})
    dropped.assert_called_once()
    after = token_version(token.get())
    assert before and after and cache.get(key) == raw and after[0] != before[0]
    if field == 'markers':
        current, _ = prefetch(uid, row)
        assert current['markers'] is True and not current.skipped
    else:
        sources = intervals.evidence(uid, [row])
        assert 'live' in sources and intervals.selection(row, sources, new_card=True)[1]


def test_real_transaction_and_planning_fence_are_live(world, monkeypatch):
    arm, _, cache, row = world
    uid = arm.user.id
    intervals.evidence(uid, [row])
    monkeypatch.setattr(cache, 'get', Mock())
    versions = {}
    before = snapshot_reads()
    intervals.evidence(uid, [row], versions=versions)

    @firestore.transactional
    def recheck(tx):
        return intervals.evidence(uid, [], versions=dict(versions), transaction=tx)

    assert recheck(arm.client.transaction()) == {}
    assert delta_reads(before).reads == 4
    cache.get.assert_not_called()


@pytest.mark.parametrize('count,overlap', [(0, False), (5, False), (5, True), (65, False)])
def test_probe_read_cost(world, count, overlap, monkeypatch):
    arm, _, cache, row = world
    uid = arm.user.id
    start = DAY if overlap else DAY - timedelta(days=7)
    batch = arm.client.batch()
    for i in range(count):
        cut = dict(start=start, end=start + timedelta(seconds=5), conversation_id='part')
        batch.set(
            arm.coll.document(f'source-{i}'), recording(f'source-{i}', start, 1, owner_uid=uid, deleted_spans=[cut])
        )
    if count:
        batch.commit()

    def measure(mode):
        monkeypatch.setenv('FIRESTORE_READ_LEVERS', mode)
        before = snapshot_reads()
        probes, _ = prefetch(uid, row)
        sources = intervals.evidence(uid, [row], cards=True, prefetched=probes)
        assert bool(sources) == overlap and not intervals.unavailable(sources)
        return delta_reads(before).reads

    off = measure('{}')
    cold = measure(SERVE)
    warm = measure(SERVE)
    print(f'cuts={count} overlap={overlap} off={off} cold={cold} warm={warm}')
    assert cold == off + 1
    if count == 65:
        assert not cache.keys() and warm == cold
    elif overlap:
        assert warm == off
    else:
        assert warm == 1


@pytest.mark.asyncio
@pytest.mark.parametrize('sibling', [False, True])
async def test_home_route_hits_then_observes_marker(world, monkeypatch, sibling):
    arm, _, cache, row = world
    uid = arm.user.id
    row.update(
        recording=False,
        v3_pending=False,
        v3_derived=True,
        v3_recording_ids=['source'],
        deleted=False,
        discarded=False,
        structured={'title': 'Synthetic'},
    )
    arm.coll.document('copy').set(row)
    claims = [span(0, 6, 'copy')]
    if sibling:
        claims.append(span(8, 14, 'sibling'))
    arm.coll.document('source').set(recording('source', DAY, 2, claims=claims))
    markers = Mock(wraps=media.has_markers)
    monkeypatch.setattr(media, 'has_markers', markers)
    async with client_for(uid, monkeypatch) as client:
        for _ in range(2):
            response = await client.get('/v1/conversations?limit=50')
            assert response.status_code == 200 and [r['id'] for r in response.json()] == ['copy']
        assert markers.call_count == 1 and cache.keys()
        arm.user.collection('deleted_conversations').document('source').set({'erases_voice_samples': True})
        response = await client.get('/v1/conversations?limit=50')
        assert response.status_code == 200 and markers.call_count >= 2
        monkeypatch.setenv('FIRESTORE_READ_LEVERS', '{}')
        live = await client.get('/v1/conversations?limit=50')
        assert live.status_code == 200 and response.json() == live.json()
        if sibling:
            assert not response.json()


def test_attempt_shares_one_authority_read_only_within_the_pass(world):
    arm, token, _, row = world
    uid = arm.user.id
    intervals.evidence(uid, [row])
    before = snapshot_reads()
    with batch_privacy_attempt():
        assert privacy_check_metrics.read_snapshot('batch', token, uid=uid).exists
        assert intervals.evidence(uid, [row]) == {}
        assert delta_reads(before).reads == 1
        assert privacy_check_metrics.read_snapshot('batch', token, uid=uid).exists
    assert intervals.evidence(uid, [row]) == {}
    assert delta_reads(before).reads == 3
