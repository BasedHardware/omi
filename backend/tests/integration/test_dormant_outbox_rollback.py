"""Rollback-read guard for the dormant claim-attempt rule (R-20261203-08)."""

import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from database.outbox import Outcome
from database.outbox_firestore import FirestoreEnrichmentOutbox
from testing.finalization_replay.corpus import unpack
from tests.integration.test_sync_reprocess_emulator import loopback_only_network, store  # noqa: F401
from utils.enrichment.consumer import EnrichmentConsumer
from utils.sync import reprocess
from utils.workers.consumer import run_push


@pytest.mark.integration
@pytest.mark.parametrize('lane', ['python', 'go'])
@pytest.mark.parametrize('swap_counter', [False, True])
def test_case040_dormant_outbox_rollback(store, monkeypatch, lane, swap_counter):  # noqa: F811
    client, uid, _ = store
    monkeypatch.setenv('ENRICHMENT_MAX_AGE_HOURS', '0')
    fixture = Path(__file__).resolve().parents[1] / 'fixtures' / 'dormant_outbox_rollback.json'
    [case] = json.loads(fixture.read_text())['cases']
    observation = case[lane]
    rows = [
        unpack(row)
        for path, row in observation['derived_documents'].items()
        if path.startswith(f'{reprocess.COLLECTION}/') and row is not None
    ]
    assert len(rows) == 1
    row = rows[0]
    assert row['dormant'] and row['owner'] is None and row['lease_until'] == 0
    assert ('claim_attempts' in row) is (lane == 'python')
    if swap_counter:
        if lane == 'python':
            del row['claim_attempts']
        else:
            python_row = next(iter(case['python']['derived_documents'].values()))
            row['claim_attempts'] = python_row['claim_attempts']

    # Transplant the synthetic owner binding into the isolated fixture account.
    source_id = observation['conversation_id']
    row_id = reprocess.key(uid, source_id)
    if row.get('uid') is not None:
        row['uid'] = uid
    if 'document_id' in row:
        row['document_id'] = row_id
    source = client.document(f'users/{uid}/conversations/{source_id}')
    source_data = unpack(observation['conversation'])
    if 'owner_uid' in source_data:
        source_data['owner_uid'] = uid
    source.set(source_data)
    reference = client.collection(reprocess.COLLECTION).document(row_id)
    reference.set(row)
    before = reference.get()
    callback = Mock(side_effect=AssertionError('dormant ciphertext row reached the callback'))
    wake = Mock(side_effect=AssertionError('dormant ciphertext row was re-armed'))
    outbox = FirestoreEnrichmentOutbox(client, create_wake=wake)
    consumer = EnrichmentConsumer(outbox, process=callback)
    try:
        assert outbox.claim(1, 120, now=10_000_000_000) == []
        result = run_push(consumer, outbox, row_id, row['task_token'], now=10_000_000_000)
        assert result.outcome is Outcome.STALE
        assert reference.get().update_time == before.update_time
        callback.assert_not_called()
        wake.assert_not_called()
    finally:
        reference.delete()
        source.delete()
