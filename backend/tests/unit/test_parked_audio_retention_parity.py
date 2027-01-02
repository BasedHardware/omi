"""PL-1134: run the same parked-audio redrive vectors as the Go adapter."""

import json
from copy import deepcopy
from pathlib import Path

import pytest

from database import batch_pipeline_store
from database.batch_pipeline_quarantine_recovery import RecoveryStore
from tests.unit.test_batch_pipeline_quarantine_recovery import row, setup as setup

VECTORS = json.loads(
    (
        Path(__file__).resolve().parents[3]
        / 'backend-go/internal/adapters/pipelinehttpstore/testdata/parked_retention.json'
    ).read_text()
)


@pytest.mark.parametrize('case', VECTORS['cases'], ids=lambda case: case['name'])
def test_pl1134_parked_audio_redrive(setup, monkeypatch, case):
    # StrictFirestore exercises the writes and fences. Start with an empty service frontier.
    monkeypatch.setattr(batch_pipeline_store, "service_frontier", lambda *_args, **_kwargs: 0.0)
    client, store, _, _, _, _ = setup
    job = row(client)
    job.update(state='quarantine_parked', recovery_state='parked', quarantine_parked_at=1, **case['job'])
    original_audio_uri = job['audio_uri']
    before = deepcopy(client.rows)
    recovery = RecoveryStore(store)

    assert recovery.requeue_quarantined('bad', VECTORS['now']) is case['requeue']
    if not case['requeue']:
        assert client.rows == before
        return

    requeued = row(client)
    assert requeued['state'] == 'ready'
    assert requeued['merge_pending'] is True
    assert requeued['audio_uri'] == original_audio_uri
    assert 'recovery_state' not in requeued
    assert 'quarantine_parked_at' not in requeued

    settled = deepcopy(client.rows)
    assert not recovery.requeue_quarantined('bad', VECTORS['now'])
    assert client.rows == settled
