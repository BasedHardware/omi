"""SCA-7495 Phase C: Python Batch sweep reads and custody stock by lane, from rows already read."""

import ast
import asyncio
import re
from pathlib import Path

import pytest
import yaml
from google.cloud.firestore_v1.document import DocumentSnapshot
from prometheus_client import REGISTRY

from scripts.check_prometheus_gmp_keep import effective_rules
from database import batch_custody_lane as lane_module
from database import firestore_document_probe as probe
from database.batch_custody_lane import (
    CUSTODY_STOCK,
    LANES,
    SWEEP_LOOPS,
    SWEEP_READS,
    WAL_JOB_PREFIX,
    lane_of,
    observe,
    observe_stock_pass,
)
from database.firestore_read_origin import read_origin
from database.record_wal_handoff import JOB_PREFIX

BACKEND = Path(__file__).resolve().parents[2]
PROFILES = (
    BACKEND / 'deploy/cloud_run_gmp_sync.yaml',
    BACKEND / 'deploy/cloud_run_gmp_backend_sync.yaml',
    BACKEND / 'deploy/cloud_run_gmp_sidecar.yaml',
)
FAMILIES = (
    'omi_batch_python_sweep_reads_total',
    'omi_batch_python_custody_stock',
    'omi_batch_python_custody_stock_observed_at_seconds',
)
JOBS = 'batch_pipeline_prod_jobs'


class _NoFirestore:
    """A reference that fails the test if anything tries to read through it."""

    def __init__(self, path):
        self.path = path
        self._path = tuple(path.split('/'))

    def __getattr__(self, name):
        raise AssertionError(f'attribution touched the Firestore reference: {name}')


def _snapshot(doc_id, data, collection=JOBS, exists=True):
    return DocumentSnapshot(_NoFirestore(f'{collection}/{doc_id}'), data, exists, None, None, None)


def _reads(loop, lane):
    return SWEEP_READS.labels(loop, lane)._value.get()


ROWS = {
    'byok': {'policy': {'provider_reason': 'byok'}, 'projection_binding': {'job_id': 'bp_x', 'native_record': True}},
    'wal': {'projection_binding': {'job_id': WAL_JOB_PREFIX + 'abc'}},
    'coalesced': {'coalescing': {'group_id': 'g', 'members': []}},
    'native_record': {'projection_binding': {'job_id': 'bp_x', 'native_record': True}},
    'native_record_origin': {'projection_binding': {'job_id': 'bp_x'}, 'record_origin': True},
    'old_upload': {'projection_binding': {'job_id': 'bp_x'}, 'policy': {'provider_reason': None}},
    'other': {'state': 'ready'},
}


@pytest.mark.parametrize('key, row', ROWS.items())
def test_lane_is_closed_and_read_from_existing_fields(key, row):
    expected = 'native_record' if key == 'native_record_origin' else key
    assert lane_of(row) == expected
    assert lane_of(_snapshot('s1', row)) == expected


@pytest.mark.parametrize('row', [None, {}, {'projection_binding': 'bad', 'policy': 7}, object()])
def test_unclassifiable_rows_are_other(row):
    assert lane_of(row) == 'other'


def test_label_sets_are_closed_and_carry_no_identifiers():
    assert LANES == ('old_upload', 'native_record', 'wal', 'coalesced', 'byok', 'other')
    assert sorted(SWEEP_LOOPS.values()) == sorted(
        [
            'batch_pipeline_serving',
            'batch_projection_followup',
            'batch_commit_wake',
            'batch_projection_owner_drain',
            'provider_owner_drain',
        ]
    )
    assert all(origin == f'task:{loop}' for origin, loop in SWEEP_LOOPS.items())
    assert SWEEP_READS._labelnames == ('loop', 'lane')
    assert CUSTODY_STOCK._labelnames == ('lane',)
    # Every child exists before any read, and nothing else can be minted.
    children = {labels for labels in SWEEP_READS._metrics}
    assert children == {(loop, lane) for loop in SWEEP_LOOPS.values() for lane in LANES}


def test_wal_prefix_matches_the_handoff_job_ids():
    assert WAL_JOB_PREFIX == JOB_PREFIX


def test_only_sweep_origins_and_custody_rows_are_counted():
    before = {(loop, lane): _reads(loop, lane) for loop in SWEEP_LOOPS.values() for lane in LANES}
    observe('task:batch_shadow_late_take', JOBS, 1, _snapshot('a', ROWS['wal']))
    observe('http:/v2/batch-pipeline/reconcile', JOBS, 1, _snapshot('a', ROWS['wal']))
    observe('task:batch_commit_wake', 'users/conversations', 1, _snapshot('a', ROWS['wal'], 'users'))
    observe('task:batch_commit_wake', JOBS, 1, None)
    observe('task:batch_commit_wake', JOBS, 1, _snapshot('a', None, exists=False))
    after = {(loop, lane): _reads(loop, lane) for loop in SWEEP_LOOPS.values() for lane in LANES}
    assert after == before


def test_probe_streamed_rows_are_counted_by_loop_and_lane_with_no_extra_reads():
    """The probe's own query wrapper classifies what it already yielded; billed reads are unchanged."""

    class _Query:
        _parent = _NoFirestore(JOBS)
        _offset = None

    rows = [_snapshot(f's{i}', ROWS[key]) for i, key in enumerate(['wal', 'byok', 'old_upload', 'other'])]
    billed = lambda: probe.FIRESTORE_BILLED_READS_BY_ORIGIN.labels(
        origin='task:provider_owner_drain', collection=JOBS, kind='query'
    )._value.get()
    billed_before = billed()
    before = {lane: _reads('provider_owner_drain', lane) for lane in LANES}
    with read_origin('task:provider_owner_drain'):
        yielded = list(probe.observe_query_stream(_Query(), iter(rows), caller='database.batch_pipeline_store:due'))
    assert yielded == rows
    assert billed() - billed_before == len(rows)
    delta = {lane: _reads('provider_owner_drain', lane) - before[lane] for lane in LANES}
    assert delta == {'old_upload': 1, 'native_record': 0, 'wal': 1, 'coalesced': 0, 'byok': 1, 'other': 1}


def test_probe_lookup_rows_are_counted_without_another_read():
    calls = []

    def original(self, *args, **kwargs):
        calls.append(1)
        return _snapshot('job-1', ROWS['native_record'])

    class _Ref:
        _path = (JOBS, 'job-1')

    get = probe._wrap_lookup_get(original)
    before = _reads('batch_projection_owner_drain', 'native_record')
    with read_origin('task:batch_projection_owner_drain'):
        get(_Ref())
    assert calls == [1]
    assert _reads('batch_projection_owner_drain', 'native_record') - before == 1


def test_stock_pass_publishes_distinct_rows_and_upgrades_projected_rows():
    async def pass_body():
        with read_origin('task:batch_pipeline_serving'):
            observe('task:batch_pipeline_serving', JOBS, 1, _snapshot('j1', {'state': 'ready'}))  # select()ed
            observe('task:batch_pipeline_serving', JOBS, 1, _snapshot('j1', ROWS['native_record']))  # full read
            observe('task:batch_pipeline_serving', JOBS, 1, _snapshot('j1', ROWS['native_record']))  # same row again
            observe('task:batch_pipeline_serving', JOBS, 1, _snapshot('j2', ROWS['wal']))
            observe('task:batch_pipeline_serving', JOBS, 1, _snapshot('j3', {'state': 'ready'}))
            # Results rows are reads, not custody stock.
            observe('task:batch_pipeline_serving', 'batch_pipeline_prod_results', 1, _snapshot('r1', ROWS['byok']))
            # Run in a worker thread as reconcile_async does.
            await asyncio.to_thread(observe, 'task:batch_pipeline_serving', JOBS, 1, _snapshot('j4', ROWS['coalesced']))
        return 'done'

    assert asyncio.run(observe_stock_pass(pass_body())) == 'done'
    stock = {lane: CUSTODY_STOCK.labels(lane)._value.get() for lane in LANES}
    assert stock == {'old_upload': 0, 'native_record': 1, 'wal': 1, 'coalesced': 1, 'byok': 0, 'other': 1}
    assert REGISTRY.get_sample_value('omi_batch_python_custody_stock_observed_at_seconds') > 0


def test_failed_or_overflowing_pass_keeps_the_last_reading(monkeypatch):
    CUSTODY_STOCK.labels('wal').set(7)
    lane_module.CUSTODY_STOCK_OBSERVED_AT.set(1.0)

    async def failing():
        observe('task:batch_pipeline_serving', JOBS, 1, _snapshot('x', ROWS['wal']))
        raise RuntimeError('pass failed')

    with pytest.raises(RuntimeError):
        asyncio.run(observe_stock_pass(failing()))

    monkeypatch.setattr(lane_module, 'MAX_STOCK_ROWS', 1)

    async def overflowing():
        for name in ('x', 'y'):
            observe('task:batch_pipeline_serving', JOBS, 1, _snapshot(name, ROWS['old_upload']))

    asyncio.run(observe_stock_pass(overflowing()))
    assert CUSTODY_STOCK.labels('wal')._value.get() == 7
    assert REGISTRY.get_sample_value('omi_batch_python_custody_stock_observed_at_seconds') == 1.0


def test_rows_outside_a_pass_do_not_reach_the_stock():
    CUSTODY_STOCK.labels('byok').set(0)
    observe('task:batch_pipeline_serving', JOBS, 1, _snapshot('loose', ROWS['byok']))
    assert CUSTODY_STOCK.labels('byok')._value.get() == 0


def test_the_module_cannot_read_firestore():
    tree = ast.parse(Path(lane_module.__file__).read_text())
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {alias.name.split('.')[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            imported.add((node.module or '').split('.')[0])
    assert imported == {'contextvars', 'threading', 'time', 'typing', 'prometheus_client'}


def test_new_families_are_registered_on_the_scraped_registry():
    names = {metric.name for metric in REGISTRY.collect()}
    # prometheus_client strips the _total suffix from a counter family name.
    assert {'omi_batch_python_sweep_reads', 'omi_batch_python_custody_stock'} <= names
    assert 'omi_batch_python_custody_stock_observed_at_seconds' in names


def _kept(name, profile):
    relabels = effective_rules(yaml.safe_load(profile.read_text())['spec']['endpoints'][0]['metricRelabeling'])
    for rule in relabels:
        if rule['sourceLabels'] != ['__name__']:
            continue
        matched = re.fullmatch(rule['regex'], name)
        if (rule['action'] == 'keep' and not matched) or (rule['action'] == 'drop' and matched):
            return False
    return True


@pytest.mark.parametrize('profile', PROFILES, ids=lambda path: path.name)
@pytest.mark.parametrize('name', FAMILIES)
def test_every_new_family_survives_each_scrape_profile(profile, name):
    assert _kept(name, profile)
    assert not _kept(name + '_created', profile) or profile.name == 'cloud_run_gmp_sidecar.yaml'
