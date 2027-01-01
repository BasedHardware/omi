"""Rollover custody requires one unambiguous recording interval on upload and retry."""

from copy import deepcopy
from datetime import timedelta

import pytest

from database import record_wal_handoff as receipts
from tests.unit.test_record_wal_handoff import Blob, CID, NS, ROW_PATH, UID, world  # noqa: F401
from tests.unit.test_record_wal_original import (  # noqa: F401
    archived,
    chunks,
    client,
    rollover,
    selected_s1,
)
from tests.unit.test_record_wal_rollover import FIRST, conflict, outcomes
from tests.unit.test_record_wal_rollover_s1 import claim, evidence
from utils.sync import provenance


@pytest.mark.parametrize('route', ['sync', 'receipt'])
@pytest.mark.parametrize('shift', [0, 120])
def test_live_receipt_clocks_must_agree(chunks, world, route, shift):
    start = int(chunks.capture.timestamp())
    chunks.name = f"audio_omi_opus_16000_1_fs320_{start}.547125_wr{'a' * 32}_{start + shift}.547125.bin"
    before = deepcopy(chunks.rows)
    response = chunks.post(headers=evidence(claim(chunks.name)), route=route)
    if shift:
        conflict(response)
        assert chunks.rows == before and world.bucket.attempts == 0
    else:
        assert response.status_code == 202 and world.bucket.attempts == 1


@pytest.mark.parametrize('route', ['sync', 'receipt'])
@pytest.mark.parametrize('case', ['first_only', 'first_tail', 'spanning_start', 'spanning_end', 'missing', 'naive'])
def test_ambiguous_original_never_reserves(chunks, world, route, case, monkeypatch):
    from routers import sync

    # Exercise the real manifest time check. Its 30-minute allowance cannot assign custody.
    monkeypatch.setattr(sync, '_capture_matches_server_conversation', provenance.capture_matches_server_conversation)
    monkeypatch.setattr(
        provenance, 'read_metadata', lambda db, uid, cid, **kw: chunks.rows['users', uid, 'conversations', cid]
    )
    first, target = chunks.rows[FIRST], chunks.rows[ROW_PATH]
    if case == 'first_only':
        first['finished_at'] = chunks.capture + timedelta(minutes=1)
        target.update(
            started_at=chunks.capture + timedelta(minutes=10), finished_at=chunks.capture + timedelta(minutes=11)
        )
    elif case == 'first_tail':
        first['finished_at'] = chunks.capture - timedelta(seconds=40)
        target['started_at'] = chunks.capture - timedelta(seconds=20)
    elif case == 'spanning_start':
        target['started_at'] = chunks.capture + timedelta(milliseconds=100)
    elif case == 'spanning_end':
        target['finished_at'] = chunks.capture + timedelta(milliseconds=199)
    elif case == 'missing':
        del first['started_at']
    else:
        first['started_at'] = first['started_at'].replace(tzinfo=None)
    before = deepcopy(chunks.rows)
    counts = outcomes()
    conflict(chunks.post(headers=chunks.signed, route=route))
    assert outcomes() - counts == {(route, 's1_authority_refused'): 1}
    assert chunks.rows == before and not world.bucket.rows and world.bucket.attempts == 0


@pytest.mark.parametrize('route', ['sync', 'receipt'])
def test_exact_file_bounds_and_retry_after_timing_change(chunks, world, route):
    chunks.rows[ROW_PATH].update(started_at=chunks.capture, finished_at=chunks.capture + timedelta(milliseconds=200))
    response = chunks.post(headers=chunks.signed, route=route)
    assert response.status_code == 202
    job = response.json()['job_id']
    assert receipts.read_status(world.client, NS, UID, job, poll=True)['reason_code'] == 'original_stored'
    chunks.rows[FIRST]['finished_at'] = chunks.capture - timedelta(seconds=20)
    conflict(chunks.post(headers=chunks.signed, route=route))
    with pytest.raises(receipts.HandoffConflict, match='interval'):
        receipts.read_status(world.client, NS, UID, job, poll=True)
    assert receipts.read_original_audio(world.client, NS, UID, CID, job)
    assert world.bucket.attempts == 1


def test_interval_rechecked_after_poll_download(chunks, world, monkeypatch):
    job = chunks.post(headers=chunks.signed).json()['job_id']
    read = Blob.download_as_bytes

    def shorten(self, **opts):
        chunks.rows[ROW_PATH]['finished_at'] = chunks.capture + timedelta(milliseconds=100)
        return read(self, **opts)

    monkeypatch.setattr(Blob, 'download_as_bytes', shorten)
    with pytest.raises(receipts.HandoffConflict, match='interval'):
        receipts.read_status(world.client, NS, UID, job, poll=True)
