"""K0 payload, lost responses and unchanged unpinned admission."""

from dataclasses import replace
import json
from unittest.mock import MagicMock

import pytest

from config.policy import BatchUnitPolicy
from database.batch_engine_pin import EnginePin
from database.batch_pipeline_intake import admit
from database.batch_pipeline_staging import artifact_id
from tests.unit.test_batch_pipeline_scheduler import MemoryStore, MemoryTransaction
from utils.batch_pipeline import go_engine, intake, scheduler
from utils.batch_pipeline.contracts import Priority, ProjectionBinding, WorkItem
from utils.batch_pipeline.provider_stt_admission import SttRoute, provider_enqueue
from utils.batch_pipeline.scheduler import owner_key

POLICY = BatchUnitPolicy(batch_enabled=True)
NAMESPACE = 'batch_pipeline_test_edge'
OWNER = 'synthetic'
KEY = owner_key(OWNER)


def staged_work():
    return [
        WorkItem(
            'first',
            OWNER,
            100.00000000000001,
            'gs://staged/first#21',
            2.0,
            Priority.RECENT,
            'capture_span',
            'assignment',
            0,
            True,
            timing_store='sync',
        ),
        WorkItem(
            'second',
            OWNER,
            102.0,
            'gs://staged/second#22',
            3.5,
            Priority.RECENT,
            'conversation',
            'assignment',
            0,
            capture_source_conversation_id='source',
        ),
    ]


def envelope():
    items = staged_work()
    return go_engine.admission_envelope(
        EnginePin('to_go', 3),
        ProjectionBinding(OWNER, 'bp_original', 'content', ('first', 'second'), privacy_generation=0),
        items,
        lane='backfill',
        total_files=1,
        archive=[{'uri': 'gs://archive/original', 'generation': 17}],
        now=110.0,
        languages={'first': {'stt_language': 'en'}},
        default_language='multi',
        policy=POLICY,
        unit_routes={'second': SttRoute('provider', 'unsupported_language', 'modulate', 'ja')},
        usage_period='2026-12',
    )


def test_admission_wire_preserves_order_capture_generations_and_route(monkeypatch):
    monkeypatch.setattr(go_engine, 'provider_merge_membership_enabled', lambda: True)
    body = envelope()
    assert body == {
        'version': 1,
        'owner_id': OWNER,
        'engine_epoch': 3,
        'privacy_generation': 0,
        'upload_id': 'bp_go_original',
        'content_id': 'content',
        'lane': 'backfill',
        'total_files': 1,
        'archive': [{'uri': 'gs://archive/original', 'generation': 17}],
        'usage_period': '2026-12',
        'binding': {
            'source': 'omi',
            'is_locked': False,
            'private_cloud_sync_enabled': False,
            'data_protection_level': 'enhanced',
        },
        'units': [
            {
                'segment_id': 'first',
                'ordinal': 0,
                'capture_at': 100.00000000000001,
                'duration_seconds': 2.0,
                'unit_kind': 'capture_span',
                'priority': 1,
                'fresh_capture': True,
                'audio': {'uri': 'gs://staged/first', 'generation': 21},
                'custody_deadline': '1970-03-01T00:01:50Z',
                'requires_compute_admission': True,
                'route': 'parakeet',
                'funding': 'platform',
                'recognizer': 'nvidia/parakeet-tdt-0.6b-v3',
                'language': 'en',
                'route_reason': 'none',
                'conversation_id': 'assignment',
                'timing_store': 'sync',
            },
            {
                'segment_id': 'second',
                'ordinal': 1,
                'capture_at': 102.0,
                'duration_seconds': 3.5,
                'unit_kind': 'conversation',
                'priority': 1,
                'fresh_capture': True,
                'audio': {'uri': 'gs://staged/second', 'generation': 22},
                'custody_deadline': '1970-03-01T00:01:50Z',
                'requires_compute_admission': False,
                'route': 'provider',
                'funding': 'platform',
                'recognizer': 'modulate',
                'language': 'ja',
                'route_reason': 'unsupported_language',
                'conversation_id': 'assignment',
                'capture_source_conversation_id': 'source',
            },
        ],
    }


@pytest.mark.parametrize('provider', [False, True])
def test_unpinned_intake_has_identical_documents_response_bytes_and_reads(monkeypatch, provider):
    monkeypatch.setattr(go_engine, 'switch_open', lambda: pytest.fail('unpinned owner consulted Go switch'))
    monkeypatch.setattr(go_engine, 'submit', lambda *a: pytest.fail('unpinned owner called workerd'))
    original_get = MemoryTransaction.get
    reads = []

    def get(tx, table, key):
        reads.append((table, key))
        return original_get(tx, table, key)

    monkeypatch.setattr(MemoryTransaction, 'get', get)
    item = replace(staged_work()[0], requires_compute_admission=not provider, conversation_id=None)
    binding = ProjectionBinding(OWNER, 'bp_original', 'content', ('first',), privacy_generation=0)
    kwargs = {
        'namespace': NAMESPACE,
        'policy': POLICY,
        'intake': {
            'owner_key': KEY,
            'owner_id': OWNER,
            'lane': 'backfill',
            'total_files': 1,
            'content_id': 'content',
            'segment_ids': ['first'],
        },
    }
    if provider:
        route = SttRoute('provider', 'unsupported_language', 'modulate', 'ja')
        outbox = MagicMock()
        outbox.enqueue.return_value.wake_token = None
        kwargs['enqueue'] = provider_enqueue(route, outbox, {})

    def run(admit_upload):
        reads.clear()
        store = MemoryStore()
        outcome = admit_upload(store, [item], binding, 110, **kwargs)
        assert outcome == {'outcome': 'batch', 'job_id': 'bp_original'}
        response = intake.start_response(intake.durable_status(store, OWNER, 'bp_original'))
        return (response.body, dict(response.headers), store.rows, reads[:])

    with monkeypatch.context() as legacy:
        legacy.setattr(scheduler, 'require_python_admission', lambda owner: None)
        baseline = run(admit)
    edge = run(lambda *a, **kw: go_engine.attempt_python_admission(admit, *a, **kw))
    assert baseline == edge
    assert baseline[3].count(('owners', KEY)) == 1


@pytest.mark.parametrize(
    'status,disposition,handle',
    [
        (200, 'accepted', 'bp_first'),
        (200, 'cache_hit', 'bp_first'),
        (409, 'busy', 'bp_first'),
        (422, 'refused_422', None),
        (503, 'retry_503', ''),
    ],
)
def test_oidc_post_uses_k0_receipt_and_single_bounded_attempt(monkeypatch, status, disposition, handle):
    monkeypatch.setenv('GO_BATCH_WORKERD_URL', 'https://synthetic.invalid/')
    monkeypatch.setenv('GO_BATCH_WORKERD_AUDIENCE', 'synthetic-workerd')
    receipt = {'version': 1, 'disposition': disposition, 'upload_id': handle}
    response = MagicMock(status_code=status)
    response.__enter__.return_value = response
    response.raw.read.return_value = json.dumps(receipt).encode()
    send = MagicMock(return_value=response)
    token = MagicMock(return_value='synthetic-oidc')
    body = envelope()
    assert go_engine.submit(body, send=send, token=token) == receipt
    token.assert_called_once_with('synthetic-workerd')
    send.assert_called_once()
    assert send.call_args.args == ('https://synthetic.invalid/internal/batch/admissions',)
    kwargs = send.call_args.kwargs
    assert json.loads(kwargs['data']) == body
    assert kwargs['headers']['Authorization'] == 'Bearer synthetic-oidc'
    assert not kwargs['allow_redirects']
    assert kwargs['timeout'] == (3, 8)
    response.raw.read.assert_called_once_with(4097, decode_content=True)


@pytest.mark.parametrize(
    'raw', [b'private upstream error', b'x' * 4097, b'{"version":1,"disposition":"busy","upload_id":""}']
)
def test_untrusted_or_uncertain_upstream_never_acknowledges_custody(monkeypatch, raw):
    monkeypatch.setenv('GO_BATCH_WORKERD_URL', 'https://synthetic.invalid/')
    monkeypatch.setenv('GO_BATCH_WORKERD_AUDIENCE', 'synthetic-workerd')
    response = MagicMock(status_code=200)
    response.__enter__.return_value = response
    response.raw.read.return_value = raw
    with pytest.raises(go_engine.GoAdmissionUnavailable, match='^unusable workerd admission receipt$'):
        go_engine.submit(envelope(), send=lambda *a, **kw: response, token=lambda _: 'synthetic-oidc')


def test_provider_admission_is_fenced_before_enqueuing_or_waking_work():
    store = MemoryStore()
    store.rows['owners', KEY] = {'batch_engine': 'go', 'batch_engine_epoch': 4}
    item = staged_work()[1]
    binding = ProjectionBinding(OWNER, 'bp_original', 'content', ('second',), privacy_generation=0)
    outbox = MagicMock()
    route = SttRoute('provider', 'unsupported_language', 'modulate', 'ja')
    wakes = {}
    outcome = go_engine.attempt_python_admission(
        admit,
        store,
        [item],
        binding,
        110,
        namespace=NAMESPACE,
        policy=POLICY,
        enqueue=provider_enqueue(route, outbox, wakes),
    )
    assert outcome == EnginePin('go', 4)
    assert set(store.rows) == {('owners', KEY)}
    outbox.enqueue.assert_not_called()
    assert wakes == {}


def test_dispatch_cannot_reclaim_an_artifact_after_the_orphan_reaper_wins():
    store = MemoryStore()
    store.rows['owners', KEY] = {'batch_engine': 'to_go', 'batch_engine_epoch': 3}
    body = envelope()
    for unit in body['units']:
        uri = unit['audio']['uri']
        key = artifact_id(unit['segment_id'], uri)
        store.rows['artifacts', key] = {'owner_id': OWNER, 'uri': uri, 'privacy_generation': 0}
    store.rows['artifacts', key]['cleanup_after'] = 'scheduled for deletion'
    before = {key: row.copy() for key, row in store.rows.items()}
    with pytest.raises(go_engine.GoAdmissionUnavailable, match='staged audio'):
        go_engine.protect_staging(store, body)
    assert store.rows == before


@pytest.mark.parametrize('value,expected', [(100, True), (99, False), (0, False), (None, False)])
def test_ramp_requires_exact_full_open(monkeypatch, value, expected):
    from database import rollout_cohorts
    from utils.rollout import runtime_percent

    ramp = {'envs': {'dev': {'percents': {'go-batch': value}}}} if value is not None else None
    monkeypatch.setattr(runtime_percent, 'deployment_env', lambda: 'dev')
    monkeypatch.setattr(rollout_cohorts, 'read_ramp', lambda: ramp)
    assert go_engine.switch_open() is expected
