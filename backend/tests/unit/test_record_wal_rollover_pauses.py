"""Replay repeated Opus packets only when anchored and independently source-proven."""

import json
from copy import deepcopy
from types import SimpleNamespace

import pytest

from tests.unit.test_record_wal_handoff import CID, UID, world  # noqa: F401
from tests.unit.test_record_wal_packet_diff import _MemoryBucket, _add_live_opus_pack, _make_opus_pack_bytes
from tests.unit.test_record_wal_rollover import JOB, conflict, observed_post, rollover  # noqa: F401
from tests.unit.test_record_wal_rollover_s1 import ROOT, claim, evidence, manifest, store
from tests.unit.test_sync_capture_time_skew import client  # noqa: F401
from utils.batch_pipeline.record_wal_alignment import Packet
from utils.batch_pipeline.record_wal_duplicate import rollover_qualifier
from utils.batch_pipeline.record_wal_packet_diff import diff


def _install(case, shape, *, issue=None):
    # The existing committed job admits packets 1..10 of a twelve-packet pack.
    payloads = [bytes((0xF8, int(i))) for i in (0, *shape, 5 if issue == 'trim' else 11)]
    bucket = _MemoryBucket(case.pack.bucket.name)
    start = int(case.name.split('_')[-1].split('.')[0])
    pack = _add_live_opus_pack(bucket, UID, CID, 'pack', payloads, float(start))
    assert pack.generation == case.pack.generation
    pack.metadata['capture_session_id'] = 'test'
    case.pack.bucket.blobs.update(bucket.blobs)
    table = json.loads(manifest(case).data)
    frames = table['frames']
    for i, frame in enumerate(frames):
        frame['source'] = dict(capture_root=ROOT, clock_epoch=0, source_frame=i)
    if issue == 'duplicate':
        frames[-1]['source'] = frames[8]['source']
    elif issue == 'wrong_source':
        frames[8]['source']['source_frame'] = 99
    elif issue == 'drift':
        for i in range(6, len(frames)):
            frames[i]['start'] += (i - 5) * 0.001
    store(case, table)
    return payloads[1:-1]


@pytest.mark.parametrize('route', ['sync', 'receipt'])
@pytest.mark.parametrize('shape', ['1234555555', '1111112345', '1234444567'])
def test_exact_pause_replays_only_the_completed_job(rollover, route, shape):
    payloads = _install(rollover, shape)
    before = deepcopy(rollover.rows)
    for _ in range(2):
        response = observed_post(
            rollover, 's1_replayed', route, data=_make_opus_pack_bytes(payloads), headers=evidence(claim(rollover.name))
        )
        assert response.status_code == 202
        assert response.json()['status'] == 'completed'
        assert response.json()['job_id'] == JOB
        assert rollover.rows == before


@pytest.mark.parametrize('route', ['sync', 'receipt'])
@pytest.mark.parametrize(
    'issue', ['no_anchor', 'changed_byte', 'shifted', 'duplicate', 'wrong_source', 'drift', 'trim', 'unanchored_speech']
)
def test_unproven_pause_stays_in_conflict(rollover, route, issue):
    shape = {'no_anchor': '5555555555', 'unanchored_speech': '1234555567'}.get(issue, '1234555555')
    payloads = _install(rollover, shape, issue=issue)
    first = 1
    if issue == 'changed_byte':
        payloads[-1] = bytes((0xF8, 9))
    elif issue == 'shifted':
        first = 2
    elif issue == 'trim':
        payloads = payloads[1:] + [payloads[-1]]
        first = 2
    before = deepcopy(rollover.rows)
    conflict(
        rollover.post(
            route=route,
            data=_make_opus_pack_bytes(payloads),
            headers=evidence(claim(rollover.name, source_frame_start=first)),
        )
    )
    assert before == rollover.rows


@pytest.mark.parametrize('split, allowed', [(7, True), (8, True), (12, False)])
def test_every_pack_needs_its_own_anchor(split, allowed):
    # Moving the boundary can leave a pack with only repeated packets.
    wal = [Packet(digest, 960, i * 960, 40, (ROOT, 0, i + 1)) for i, digest in enumerate('1111234567899999')]
    runs = [wal[:split], wal[split:]]
    covered = {(r, p) for r, run in enumerate(runs) for p in range(len(run))}
    versions = [(SimpleNamespace(metadata={'capture_session_id': 'one'}), None, run) for run in runs]
    budget = SimpleNamespace(timeout=lambda _: None)
    qualify = rollover_qualifier({'qa': claim('qa', frame_count=len(wal))}, runs, covered, versions, budget)
    result = diff([('qa', 0, wal)], runs, budget.timeout, covered, qualify=qualify)
    assert result.state == ('matched' if allowed else 'not_attested')
