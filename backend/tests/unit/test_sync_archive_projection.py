"""Exercise archive outcomes via the real projection and cached result paths."""

from unittest.mock import Mock

import pytest

from database import archive_links as links
from database.batch_pipeline_projection import ProjectionStore
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestoreSnapshot
from tests.unit.test_batch_pipeline_quarantine_recovery import (
    PARTIAL_ACCOUNTING,
    ledger_row,
    row,
    setup,
    _freeze_disabled_snapshot,
)
from tests.unit.test_sync_archive_links import snapshot
from utils.batch_pipeline import archive_followup as follow


@pytest.mark.parametrize('case', ['erased', 'superseded', 'superseded_visible', 'privacy_visible', 'partial'])
def test_projected_and_cached_evidence(setup, monkeypatch, case):
    client, store, binding, _, _, recovery = setup
    uid = binding.owner_id
    monkeypatch.setattr(StrictFirestoreSnapshot, 'update_time', 1, raising=False)
    client.write_option = Mock(return_value=None)
    client.rows[('users', uid, 'conversations', 'destination')] = {'id': 'destination', 'deleted': False}
    ref = links.pending(client, uid, binding.content_id)
    initial = {
        'owner': uid,
        'content': binding.content_id,
        'paths': [f'raw-mobile-batch/{uid}/synthetic'],
        'state': 'waiting',
        'since': 1,
        'waiting_since': 1,
    }
    client.rows[ref.path] = dict(initial)
    blob = Mock(metadata={}, generation=4, metageneration=7)
    blob.name = initial['paths'][0]
    bucket = Mock(blob=Mock(return_value=blob))
    projection = ProjectionStore(store)
    partial = case == 'partial'
    good = row(client, 'results', 'good')
    if case == 'erased':
        good['projection_state'] = 'erased'
    elif case == 'superseded':
        good['projection']['disposition'] = 'superseded'
    else:
        good['projection']['conversation_id'] = 'destination'
    if partial:
        _freeze_disabled_snapshot(monkeypatch, recovery, binding)
        projection.complete_partial(binding, 101, PARTIAL_ACCOUNTING)
        follow.deliver(client, bucket, snapshot(ref))
        assert blob.metadata[links.UNCERTAIN] == 'true' and client.rows[ref.path]['state'] == 'waiting'
        assert ledger_row(client, binding)['status'] == 'partial'
        snap = snapshot(ref)
        snap.reference = Mock()
        follow.deliver(client, bucket, snap)
        snap.reference.delete.assert_not_called()
        monkeypatch.setenv('BATCH_PIPELINE_RECOVERY_ALL_ADMITTED', 'true')
    assert recovery.recover('bad', uid) == 'recovered'
    row(client)['state'] = 'committed'
    entry = client.rows[('batch_pipeline_prod_results', 'bad')] = {
        'protocol_version': 1,
        'segment_id': 'bad',
        'owner_key': good['owner_key'],
        'capture_at': 1,
        'previous_segment_id': 'good',
        'late_capture': True,
        'result': row(client)['result'],
        'projection_state': 'pending',
    }
    binding = projection.read('bad')[2]
    session = projection.session('bad', binding, 102)

    def assign(tx):
        session.prepare(tx)
        session.speech_seconds = 2 if partial else 0
        session.persist(tx)

    projection.run(assign)
    projection.ready('bad', binding, 103)
    if case in ('superseded_visible', 'privacy_visible'):
        entry['projection']['disposition'] = 'superseded' if case.startswith('superseded') else 'assigned'
        if case == 'privacy_visible':
            good['projection'].update(privacy_reason='conversation_deleted', conversation_id=None)
            entry['projection'].update(conversation_id='destination', created=False)
    elif not partial:
        row(client)['result']['outcome'] = entry['result']['outcome'] = 'silence'
    accounting = {
        **PARTIAL_ACCOUNTING,
        'seconds': 5 if partial else 0 if case == 'erased' else 3,
        'charged': 3 if partial else 0,
    }
    result = projection.complete('bad', binding, 104, accounting)
    assert result == ledger_row(client, binding)['result']
    assert links.evidence(result) == ('linked' if partial else links.INCOMPLETE)
    if case == 'erased':
        assert result['erased_segments'] == 1
    for cached in (False, True):
        if cached:
            blob.metadata = {}
            client.rows[ref.path] = dict(initial)
            snap = snapshot(ref)
            snap.reference = Mock()
            follow.deliver(client, bucket, snap)
            client.transaction().update(ref, snap.reference.update.call_args.args[0])
        follow.deliver(client, bucket, snapshot(ref))
        assert ref.path not in client.rows
        assert blob.metadata.get(links.FINAL) != '[]'
        assert blob.metadata[links.UNCERTAIN] == ('true' if partial else links.INCOMPLETE)
        assert any(r.get('state') == 'missed' for r in client.rows.values()) is not partial
        assert links.final_ids(blob.metadata) == ({'destination'} if case.endswith('visible') or partial else set())


@pytest.mark.parametrize('enabled', [False, True])
@pytest.mark.parametrize('case', ['erased', 'privacy', 'output'])
def test_partial_result_unchanged_across_versions(setup, monkeypatch, case, enabled):
    from copy import deepcopy

    client, store, binding, *_ = setup
    monkeypatch.setenv('SYNC_ARCHIVE_FOLLOWUP_ENABLED', str(enabled).lower())
    ref = links.pending(client, binding.owner_id, binding.content_id)
    client.rows[ref.path] = {'state': 'waiting', 'since': 1, 'waiting_since': 1}
    row(client)['recovery_state'] = 'failed_held'
    good = row(client, 'results', 'good')
    if case == 'erased':
        good['projection_state'] = 'erased'
    elif case == 'privacy':
        good['projection']['privacy_reason'] = 'conversation_deleted'
    else:
        good['projection']['disposition'] = 'output_deleted'
    projection = ProjectionStore(store)
    accounting = {**PARTIAL_ACCOUNTING, 'seconds': 0 if case == 'erased' else 3}
    expected = {
        'new_memories': [],
        'updated_memories': [],
        'failed_segments': 1,
        'held_segments': 1,
        'total_segments': 2,
        'errors': [],
        'outcome': 'partial',
    }
    result, steps = projection.complete_partial(binding, 101, accounting)
    ledger = deepcopy(ledger_row(client, binding))
    assert result == ledger['result'] == expected
    assert client.rows[ref.path].get('suppressed', False) is enabled
    assert projection.complete_partial(binding, 105, accounting) == (result, steps)
    assert ledger_row(client, binding) == ledger
