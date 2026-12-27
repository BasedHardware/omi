"""R9: real transactional silence receipts, privacy fences and zero-speech completion."""

from copy import deepcopy
from dataclasses import asdict, replace
from datetime import datetime, timezone
from pathlib import Path
import re
from types import SimpleNamespace

import pytest
import yaml
from prometheus_client import REGISTRY

from scripts.check_prometheus_gmp_keep import effective_rules
from config.batch_pipeline import silence_read_skip_enabled
from config.policy import ProjectionPolicy
from database import pipeline_ledger
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from database.batch_pipeline_projection import ProjectionBlocked, ProjectionStore
from database.batch_pipeline_projection_protocol import ProjectionReplay
from database.sync_ledger import sync_content_ledger_ref
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore, StrictFirestoreDocument
from utils.batch_pipeline.contracts import ProjectionBinding, WorkItem
from utils.batch_pipeline.projection import Projector, WalkHint
from utils import fair_use  # Import the legacy metering dependency during collection, outside the call CPU budget.
from utils.stt import allowance_batch
from utils.batch_pipeline.scheduler import owner_key
from utils.sync.capture import chunk_identity

SKIP_METRIC = 'omi_batch_pipeline_silent_read_skips_total'
AVOIDED_METRIC = 'omi_batch_pipeline_silent_read_skip_reads_avoided_total'


@pytest.fixture
def lane(monkeypatch):
    monkeypatch.setenv('OMI_ENV_STAGE', 'local')
    client = StrictFirestore()
    store = ProjectionStore(SimpleNamespace(client=client, namespace='batch_silence_test'))
    monkeypatch.setattr(store, 'run', lambda operation, **kw: operation(client.transaction()))
    monkeypatch.setattr(store, '_mirror', lambda *a, **k: None)
    monkeypatch.setattr(store, 'mirror_assignment', lambda *a, **k: None)
    binding = ProjectionBinding('synthetic-owner', 'job', 'content', ('a', 'b'))
    user = client.collection('users').document(binding.owner_id)
    user.create({'data_protection_level': 'standard'})
    store.ref('owners', owner_key(binding.owner_id)).create({'projection_watermark': None})
    for i, sid in enumerate(binding.segment_ids):
        result = {'outcome': 'silence', 'result_uri': f'gs://synthetic/{sid}-result'}
        store.ref('jobs', sid).create(
            {
                'segment_id': sid,
                'priority': 2,
                'policy_parts': {'projection': ProjectionPolicy().to_dict()},
                'projection_binding': asdict(binding),
                'owner_id': binding.owner_id,
                'capture_at': 1000 + i * 30,
                'duration_seconds': 30,
                'privacy_generation': 0,
                'result': result,
                'state': 'committed',
                'audio_uri': f'gs://synthetic/{sid}-audio#1',
            }
        )
        store.ref('results', sid).create(
            {
                'owner_key': owner_key(binding.owner_id),
                'protocol_version': 1,
                'segment_id': sid,
                'capture_at': 1000 + i * 30,
                'committed_at': 2000,
                'previous_segment_id': None if i == 0 else binding.segment_ids[i - 1],
                'result': result,
                'projection_state': 'pending',
            }
        )
    ledger = sync_content_ledger_ref(client, binding.owner_id, binding.content_id)
    ledger.create(
        {
            'dispatch_protocol': 'batch_v1',
            'status': 'processing',
            'job_id': binding.job_id,
            'batch_pipeline': {
                'protocol_version': 1,
                'namespace': store.store.namespace,
                'segment_ids': list(binding.segment_ids),
            },
        }
    )
    return SimpleNamespace(
        client=client, store=store, binding=binding, user=user, ledger=ledger, policy=ProjectionPolicy()
    )


def assign(lane, sid, *, fast=True):
    return lane.store.session(sid, lane.binding, 10000, policy=lane.policy).persist_empty(silence=fast)


def complete(lane, accounting=None):
    return lane.store.complete('b', lane.binding, 10000, accounting, policy=lane.policy)


def silent_read_samples():
    return {
        (sample.name, tuple(sorted(sample.labels.items()))): sample.value
        for metric in REGISTRY.collect()
        for sample in metric.samples
        if sample.name in {SKIP_METRIC, AVOIDED_METRIC}
    }


def assert_silent_read_deltas(before, stages, outcome, *, avoided=0):
    deltas = {
        key: value - before.get(key, 0) for key, value in silent_read_samples().items() if value != before.get(key, 0)
    }
    expected = {(SKIP_METRIC, (('outcome', outcome), ('stage', stage))): 1 for stage in stages}
    if avoided:
        expected[(AVOIDED_METRIC, (('stage', 'completion_snapshot'),))] = avoided
    assert deltas == expected


@pytest.mark.parametrize('profile', ['sidecar', 'sync'])
def test_silent_read_metrics_survive_cloud_run_scrape(profile):
    config = Path(__file__).resolve().parents[2] / 'deploy' / f'cloud_run_gmp_{profile}.yaml'
    rules = effective_rules(yaml.safe_load(config.read_text())['spec']['endpoints'][0]['metricRelabeling'])
    (keep,) = [rule for rule in rules if rule['action'] == 'keep']
    assert keep['sourceLabels'] == ['__name__']
    for metric in (SKIP_METRIC, AVOIDED_METRIC):
        assert re.fullmatch(keep['regex'], metric)
        for rule in rules:
            if rule['action'] == 'drop':
                # These counters have no component label. A new match key needs an explicit test value.
                assert set(rule['sourceLabels']) <= {'__name__', 'component'}
                labels = {'__name__': metric}
                value = ';'.join(labels.get(label, '') for label in rule['sourceLabels'])
                assert not re.fullmatch(rule['regex'], value)


@pytest.mark.parametrize(
    'enabled,result_outcome,successor,expected',
    [
        ('true', 'silence', False, 'skipped'),
        ('false', 'silence', False, 'disabled'),
        ('true', 'success', False, 'not_silent'),
        ('true', 'silence', True, 'skipped'),
    ],
)
def test_assignment_silent_read_counters(lane, monkeypatch, enabled, result_outcome, successor, expected):
    monkeypatch.setenv('BATCH_PIPELINE_SILENCE_READ_SKIP_ENABLED', enabled)
    for table in ('jobs', 'results'):
        lane.client.rows[lane.store.ref(table, 'a').path]['result']['outcome'] = result_outcome
    projector = Projector.__new__(Projector)
    projector.store, projector.clock = lane.store, lambda: 10000
    projector.assign_parts = lambda *args, **kwargs: None  # Speech assignment is outside the read-skip gate.
    job, entry, binding = lane.store.read('a')
    before = silent_read_samples()
    projector._assign('a', job, entry, binding, hint=WalkHint(successor=successor))
    stages = ['projection_ready']
    if not successor:
        stages.append('projection_session_prepare')
    assert_silent_read_deltas(before, stages, expected)
    if result_outcome == 'silence':
        receipt = lane.store.ref('results', 'a').get().to_dict()['projection']
        assert receipt['state'] == ('ready' if enabled == 'true' else 'persisted')


@pytest.mark.parametrize(
    'enabled,speech_unit,refused,expected',
    [
        ('true', None, False, 'skipped'),
        ('false', None, False, 'disabled'),
        ('true', 'b', False, 'not_silent'),
        ('true', 'a', False, 'not_silent'),  # The completing unit is silent but its sibling is not.
        ('true', None, True, 'not_silent'),  # A speculative completion may fall back after the scan.
    ],
)
def test_completion_silent_read_counters(lane, monkeypatch, enabled, speech_unit, refused, expected):
    monkeypatch.setenv('BATCH_PIPELINE_SILENCE_READ_SKIP_ENABLED', enabled)
    for sid in lane.binding.segment_ids:
        assign(lane, sid)
    if speech_unit:
        for table in ('jobs', 'results'):
            lane.client.rows[lane.store.ref(table, speech_unit).path]['result']['outcome'] = 'success'
    if refused:
        complete_content = lane.store.complete
        monkeypatch.setattr(
            lane.store,
            'complete',
            lambda segment, binding, now, accounting, **kwargs: (
                None if accounting is None else complete_content(segment, binding, now, accounting, **kwargs)
            ),
        )
    projector = Projector.__new__(Projector)
    projector.store, projector.clock = lane.store, lambda: 10000
    projector.publish_completion = lambda binding, result, **kw: result
    transaction_reads = []
    original_get = StrictFirestoreDocument.get

    def counted_get(document, transaction=None, **kwargs):
        if transaction is not None:
            transaction_reads.append(document.path)
        return original_get(document, transaction=transaction, **kwargs)

    monkeypatch.setattr(StrictFirestoreDocument, 'get', counted_get)
    before = silent_read_samples()
    assert projector.complete_content('b', lane.binding, policy=lane.policy, silence=speech_unit != 'b') is not None
    # Both paths fence every sibling. The fast commit reuses the completing unit's
    # job and result and skips the separate, upload-sized speech-seconds recheck.
    assert transaction_reads.count(lane.store.ref('jobs', 'a').path) == 1
    assert transaction_reads.count(lane.store.ref('jobs', 'b').path) == (1 if expected == 'skipped' else 2)
    assert transaction_reads.count(lane.store.ref('results', 'b').path) == (1 if expected == 'skipped' else 3)
    assert_silent_read_deltas(
        before,
        ['prepare_accounting', 'completion_snapshot', 'privacy_read'],
        expected,
        avoided=2 if expected == 'skipped' else 0,
    )


@pytest.mark.parametrize('enabled,expected', [('true', 'not_silent'), ('false', 'disabled')])
def test_unready_upload_only_records_accounting(lane, monkeypatch, enabled, expected):
    monkeypatch.setenv('BATCH_PIPELINE_SILENCE_READ_SKIP_ENABLED', enabled)
    assign(lane, 'a')
    projector = Projector.__new__(Projector)
    projector.store, projector.clock = lane.store, lambda: 10000
    before = silent_read_samples()
    assert projector.complete_content('a', lane.binding, policy=lane.policy, silence=True) is None
    assert_silent_read_deltas(before, ['prepare_accounting'], expected)


def test_ready_silence_preserves_custody_and_completes_once(lane):
    audio = {sid: lane.store.ref('jobs', sid).get().to_dict()['audio_uri'] for sid in ('a', 'b')}
    assert assign(lane, 'a')['state'] == 'ready'
    assert complete(lane) is None  # An unassigned sibling still owes its receipt.
    assert assign(lane, 'b')['state'] == 'ready'
    result = complete(lane)
    assert result == {
        'archive_evidence_version': 1,
        'new_memories': [],
        'updated_memories': [],
        'failed_segments': 0,
        'total_segments': 2,
        'errors': [],
        'outcome': 'expected_silence',
    }
    assert lane.ledger.get().to_dict()['usage_committed_seconds'] == 0
    checkpoints = [
        patch['processed_segment_ids'].values
        for tx in lane.client.transactions
        for path, patch in tx.updates
        if path == lane.ledger.path and 'processed_segment_ids' in patch
    ]
    assert checkpoints == [['a'], ['b']]
    before = deepcopy(lane.client.rows)
    assert complete(lane) == result
    assert lane.client.rows == before
    for sid in ('a', 'b'):
        job = lane.store.ref('jobs', sid).get().to_dict()
        assert job['audio_uri'] == audio[sid]
        assert 'expires_at' not in job  # Only the existing retention path arms cleanup.
    with pytest.raises(ProjectionReplay):
        assign(lane, 'a')


@pytest.mark.parametrize('fence', ['account', 'source', 'generation', 'ledger'])
def test_silent_assignment_keeps_live_privacy_and_ownership_fences(lane, fence):
    if fence == 'account':
        lane.client.rows[('account_deletions', lane.binding.owner_id)] = {'status': 'pending'}
    elif fence == 'source':
        cid = chunk_identity(lane.binding.owner_id, lane.binding.source, None, False, 1000)
        lane.user.collection('deleted_conversations').document(cid).create({'deleted': True})
    elif fence == 'generation':
        lane.client.rows[('batch_pipeline_privacy', owner_key(lane.binding.owner_id))] = {'generation': 1}
    else:
        lane.client.rows[lane.ledger.path]['job_id'] = 'new-owner'
    before = deepcopy(lane.client.rows)
    with pytest.raises((BatchPrivacyBlocked, ProjectionBlocked)):
        assign(lane, 'a')
    assert lane.client.rows == before


@pytest.mark.parametrize('change', ['speech', 'output', 'partial', 'charged', 'erased', 'binding'])
def test_zero_accounting_refuses_mixed_or_changed_receipts(lane, change):
    assign(lane, 'a')
    assign(lane, 'b')
    if change == 'speech':
        lane.client.rows[lane.store.ref('results', 'a').path]['result']['outcome'] = 'success'
    elif change == 'output':
        lane.client.rows[lane.store.ref('results', 'a').path]['projection']['conversation_id'] = 'output'
    elif change == 'partial':
        lane.client.rows[lane.ledger.path]['status'] = 'partial'
    elif change == 'charged':
        lane.client.rows[lane.ledger.path]['usage_committed_seconds'] = 4
    elif change == 'erased':
        lane.client.rows[lane.store.ref('results', 'a').path]['projection_state'] = 'erased'
    else:
        lane.client.rows[lane.store.ref('jobs', 'a').path]['projection_binding']['content_id'] = 'different'
    before = deepcopy(lane.client.rows)
    if change == 'binding':
        with pytest.raises(ProjectionBlocked):
            complete(lane)
    else:
        assert complete(lane) is None
    assert lane.client.rows == before


def test_off_keeps_legacy_persisted_receipt(lane, monkeypatch):
    monkeypatch.setenv('BATCH_PIPELINE_SILENCE_READ_SKIP_ENABLED', 'false')
    assert not silence_read_skip_enabled()
    assert assign(lane, 'a', fast=False)['state'] == 'persisted'
    monkeypatch.delenv('BATCH_PIPELINE_SILENCE_READ_SKIP_ENABLED')
    assert silence_read_skip_enabled()


def test_speech_cannot_use_silent_receipt(lane):
    for table in ('jobs', 'results'):
        lane.client.rows[lane.store.ref(table, 'a').path]['result']['outcome'] = 'success'
    before = deepcopy(lane.client.rows)
    with pytest.raises(ProjectionBlocked):
        assign(lane, 'a')
    assert lane.client.rows == before


def test_post_classification_reads_halved_without_caching(lane, monkeypatch):
    seed = deepcopy(lane.client.rows)
    reads = []
    original_get = StrictFirestoreDocument.get

    def counted_get(self, *args, **kwargs):
        reads.append(self.path)
        return original_get(self, *args, **kwargs)

    monkeypatch.setattr(StrictFirestoreDocument, 'get', counted_get)
    projector = Projector.__new__(Projector)
    projector.store, projector.clock = lane.store, lambda: 10000
    projector.publish_completion = lambda binding, result, **kw: result
    counts = {}
    for fast in (False, True):
        lane.client.rows = deepcopy(seed)
        monkeypatch.setenv('BATCH_PIPELINE_SILENCE_READ_SKIP_ENABLED', 'true' if fast else 'false')
        reads.clear()
        for sid in lane.binding.segment_ids:
            job = lane.store.ref('jobs', sid).get().to_dict()
            entry = lane.store.ref('results', sid).get().to_dict()
            projector._assign(sid, job, entry, lane.binding)
            receipt = lane.store.ref('results', sid).get().to_dict()['projection']
            item = WorkItem(**{k: job[k] for k in WorkItem.__dataclass_fields__ if k in job})
            projector.finish_part(item, lane.binding, receipt, None, policy=lane.policy)
        result = projector.complete_content('b', lane.binding, policy=lane.policy, silence=True)
        assert result['outcome'] == 'expected_silence'
        counts[fast] = len(reads)
    print(f'post-classification document lookups, two silent units: {counts}')
    assert counts[True] <= counts[False] / 2


@pytest.mark.parametrize('fence', ['account', 'source', 'generation'])
def test_silence_completion_rechecks_privacy_after_assignment(lane, fence):
    assign(lane, 'a')
    assign(lane, 'b')
    if fence == 'account':
        lane.client.rows[('account_deletions', lane.binding.owner_id)] = {'status': 'pending'}
    elif fence == 'source':
        cid = chunk_identity(lane.binding.owner_id, lane.binding.source, None, False, 1030)
        lane.user.collection('deleted_conversations').document(cid).create({'deleted': True})
    else:
        lane.client.rows[('batch_pipeline_privacy', owner_key(lane.binding.owner_id))] = {'generation': 1}
    before = deepcopy(lane.client.rows)
    with pytest.raises(BatchPrivacyBlocked):
        complete(lane)
    assert lane.client.rows == before


def test_silent_completion_keeps_zero_usage_observers_and_replay_generation(lane, monkeypatch):
    lane.binding = replace(lane.binding, target_conversation_id='capture')
    lane.user.collection('conversations').document('capture').create({'id': 'capture'})
    for sid in lane.binding.segment_ids:
        lane.client.rows[lane.store.ref('jobs', sid).path]['projection_binding'] = asdict(lane.binding)
    settlements, transcriptions = [], []

    def settled(client, owner, content, generation, segments, now):
        ledger = lane.ledger.get().to_dict()
        assert ledger['status'] == 'completed'
        assert ledger['usage_committed_seconds'] == ledger['allowance_billed_seconds'] == 0
        assert client is lane.client
        assert (owner, content, segments) == (lane.binding.owner_id, lane.binding.content_id, lane.binding.segment_ids)
        settlements.append((generation, now))

    monkeypatch.setattr(allowance_batch, 'observe_billed_batch', settled)
    monkeypatch.setattr(pipeline_ledger, 'advance', lambda *args, **kwargs: transcriptions.append((args, kwargs)))
    assign(lane, 'a')
    assert complete(lane) is None
    assert not settlements and not transcriptions
    assign(lane, 'b')
    result = complete(lane)
    assert result['outcome'] == 'expected_silence'
    stamp = datetime.fromtimestamp(10000, timezone.utc)
    assert settlements == [(stamp, 10000)]
    args, kwargs = transcriptions.pop()
    assert args == (lane.binding.owner_id, 'capture', pipeline_ledger.TRANSCRIBED)
    assert kwargs['speech_seconds'] == 0 and kwargs['has_speech'] is False
    assert kwargs['now'] == 10000 and kwargs['firestore_client'] is lane.client
    before = deepcopy(lane.client.rows)
    assert lane.store.complete('b', lane.binding, 11000, None, policy=lane.policy) == result
    assert settlements == [(stamp, 10000), (stamp, 11000)]
    assert not transcriptions
    assert lane.client.rows == before


@pytest.mark.parametrize('mismatch', [None, 'owner', 'generation', 'target', 'content', 'missing'])
def test_silent_completion_preserves_coalesced_original_receipts(lane, mismatch):
    member = {'job_id': 'original-job', 'content_id': 'original-content', 'original_units': 3}
    lane.client.rows[lane.ledger.path]['coalescing'] = {'group_id': 'group', 'members': [member]}
    intake = lane.store.ref('intakes', member['job_id'])
    original = sync_content_ledger_ref(lane.client, lane.binding.owner_id, member['content_id'])
    intake.create(
        {
            **member,
            'owner_id': lane.binding.owner_id,
            'conversation_id': lane.binding.target_conversation_id,
            'privacy_generation': lane.binding.privacy_generation,
            'coalesce_group': 'group',
        }
    )
    original.create({'job_id': member['job_id'], 'dispatch_protocol': 'batch_v1', 'status': 'processing'})
    assign(lane, 'a')
    assign(lane, 'b')
    if mismatch:
        if mismatch == 'missing':
            del lane.client.rows[intake.path]
        else:
            field, value = {
                'owner': ('owner_id', 'foreign'),
                'generation': ('privacy_generation', 1),
                'target': ('coalesce_target', 'foreign'),
                'content': ('content_id', 'foreign'),
            }[mismatch]
            lane.client.rows[intake.path][field] = value
        before = deepcopy(lane.client.rows)
        with pytest.raises(ValueError, match='identity'):
            complete(lane)
        assert lane.client.rows == before
        return
    result = complete(lane)
    assert result['outcome'] == 'expected_silence'
    row = original.get().to_dict()
    assert row['status'] == 'completed'
    assert row['result'] == {**result, 'total_segments': 3}
    assert intake.get().to_dict()['coalesce_target'] == lane.binding.job_id
    before = deepcopy(lane.client.rows)
    assert lane.store.complete('b', lane.binding, 11000, None, policy=lane.policy) == result
    assert lane.client.rows == before  # Replays do not extend original retention.


@pytest.mark.parametrize('failure', [False, True])
def test_silent_completion_emits_completion_phase(lane, caplog, monkeypatch, failure):
    monkeypatch.setenv('BATCH_PIPELINE_SILENCE_READ_SKIP_ENABLED', 'true')
    for sid in lane.binding.segment_ids:
        assign(lane, sid)
    projector = Projector.__new__(Projector)
    projector.store, projector.clock = lane.store, lambda: 10000
    projector.publish_completion = lambda binding, result, **kw: result
    if failure:

        def blocked(*args, **kwargs):
            raise ProjectionBlocked('synthetic completion fence')

        monkeypatch.setattr(lane.store, 'complete', blocked)
    caplog.set_level('INFO', logger='utils.batch_pipeline.projection')
    policy = replace(lane.policy, projection_timing=True)
    if failure:
        with pytest.raises(ProjectionBlocked):
            projector.complete_content('b', lane.binding, policy=policy, silence=True)
    else:
        assert (
            projector.complete_content('b', lane.binding, policy=policy, silence=True)['outcome'] == 'expected_silence'
        )
    messages = [record.getMessage() for record in caplog.records]
    assert any('phase=completion outcome=started' in message for message in messages)
    outcome = 'error' if failure else 'completed'
    assert any(f'phase=completion outcome={outcome}' in message for message in messages)
    assert not any('phase=accounting ' in message for message in messages)
