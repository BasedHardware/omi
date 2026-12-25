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


@pytest.mark.parametrize(
    'case',
    [
        'erased',
        'superseded',
        'superseded_visible',
        'privacy_visible',
        'partial',
        'cut_visible',
        'cut_silent',
        'cut_partial',
        'mixed',
        'speech',
        'replay',
    ],
)
def test_projected_and_cached_evidence(setup, monkeypatch, case):
    client, store, binding, _, _, recovery = setup
    uid = binding.owner_id
    ledger_row(client, binding).update(archive_cut=False)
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
    partial = case in ('partial', 'cut_partial')
    cut = case.startswith('cut')
    if cut:
        from database.batch_pipeline_intake import admit
        from tests.unit.test_batch_pipeline_scheduler import MemoryStore
        from utils.batch_pipeline.contracts import Priority, WorkItem

        monkeypatch.setenv('BATCH_PIPELINE_ENABLED', 'true')
        monkeypatch.setenv('BATCH_PIPELINE_UID_ALLOWLIST', uid)
        intake_store = MemoryStore()
        intake = {
            'owner_id': uid,
            'content_id': binding.content_id,
            'segment_ids': list(binding.segment_ids),
            'wal_overlap_repair': {'cuts': {'0': [1, 2]}, 'conversation_ids': ['prior']},
        }
        admit(
            intake_store,
            [
                WorkItem(sid, uid, i + 1, 'gs://synthetic/audio', 5, Priority.FRESH, privacy_generation=0)
                for i, sid in enumerate(binding.segment_ids)
            ],
            binding,
            100,
            namespace='batch_pipeline_prod',
            intake=intake,
        )
        ledger_row(client, binding).update(
            links.cut_fields(intake_store.rows['content', f'{uid}/{binding.content_id}'])
        )
        assert ledger_row(client, binding)['archive_cut_ids'] == ['prior']
        client.rows[('users', uid, 'conversations', 'prior')] = {'deleted': False}
    good = row(client, 'results', 'good')
    if case in ('mixed', 'speech', 'cut_silent'):
        good['result']['outcome'] = 'silence'
        good['projection']['speech_seconds'] = 0
    elif case == 'erased':
        good['projection_state'] = 'erased'
    elif case in ('superseded', 'replay'):
        good['projection']['disposition'] = 'superseded'
    else:
        good['projection']['conversation_id'] = 'destination'
    if partial:
        _freeze_disabled_snapshot(monkeypatch, recovery, binding)
        projection.complete_partial(binding, 101, PARTIAL_ACCOUNTING)
        follow.deliver(client, bucket, snapshot(ref))
        assert (
            blob.metadata[links.UNCERTAIN] == (links.INCOMPLETE if cut else 'true')
            and client.rows[ref.path]['state'] == 'waiting'
        )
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
    elif case in ('mixed', 'speech'):
        row(client)['result']['outcome'] = entry['result']['outcome'] = 'no_recoverable_speech'
        if case == 'speech':
            row(client)['measured_held_vad_speech_seconds'] = 30
    elif not partial:
        row(client)['result']['outcome'] = entry['result']['outcome'] = 'silence'
    accounting = {
        **PARTIAL_ACCOUNTING,
        'seconds': 5 if partial else 0 if case in ('erased', 'mixed', 'speech', 'cut_silent') else 3,
        'charged': 3 if partial else 0,
    }
    result = projection.complete('bad', binding, 104, accounting)
    assert result == ledger_row(client, binding)['result']
    assert result['archive_evidence_version'] == 1
    if case == 'replay':
        result.pop('superseded_segments')
        result.pop('archive_evidence_version')
        ledger_row(client, binding)['result'] = dict(result)
        client.rows[ref.path] = dict(initial)
        assert projection.complete('bad', binding, 105, accounting) == result
        assert ledger_row(client, binding)['result'] == result
        follow.deliver(client, bucket, snapshot(ref))
        assert blob.metadata[links.UNCERTAIN] == links.INCOMPLETE
        return
    if case == 'speech':
        assert links.evidence(result) == 'unknown'
        snap = snapshot(ref)
        snap.reference = Mock()
        follow.deliver(client, bucket, snap)
        assert client.rows[ref.path]['state'] == 'waiting'
        blob.patch.assert_not_called()
        return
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
        if case == 'mixed':
            assert blob.metadata[links.FINAL] == '[]'
            continue
        assert blob.metadata.get(links.FINAL) != '[]'
        assert blob.metadata[links.UNCERTAIN] == ('true' if partial and not cut else links.INCOMPLETE)
        assert any(r.get('state') == 'missed' for r in client.rows.values()) == (not partial or cut)
        assert links.final_ids(blob.metadata) == (
            ({'destination'} if case.endswith('visible') or partial else set()) | ({'prior'} if cut else set())
        )


@pytest.mark.parametrize('enabled', [False, True])
@pytest.mark.parametrize('case', ['erased', 'privacy', 'output'])
def test_partial_result_unchanged_across_versions(setup, monkeypatch, case, enabled):
    from copy import deepcopy

    client, store, binding, *_ = setup
    monkeypatch.setenv('SYNC_ARCHIVE_FOLLOWUP_ENABLED', str(enabled).lower())
    ref = links.pending(client, binding.owner_id, binding.content_id)
    client.rows[ref.path] = {'state': 'waiting', 'since': 1, 'waiting_since': 1}
    ledger_row(client, binding).update(archive_cut=False)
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
