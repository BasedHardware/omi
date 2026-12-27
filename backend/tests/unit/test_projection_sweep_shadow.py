"""SCA-6814 Phase 0: sweep shadow counters are metrics only.

The shadow reuses documents the sweep's page queries already streamed. These
run the real sweep and discovery cursors twice over identical contract-model
logs, shadow off and on, and require the same store calls (no extra reads),
the same writes, drains and counts, and bounded identifier-free metrics.
"""

from pathlib import Path
import re
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import yaml
from prometheus_client import CollectorRegistry, generate_latest

from scripts.check_prometheus_gmp_keep import effective_rules
from database.batch_pipeline_store import FirestoreStore
from database.jobstore.dual_store import DualStore
from tests.unit.test_batch_pipeline_owner_chain_projection import ResultLog, projector_for
from tests.unit.test_batch_pipeline_projection_stock_pace import NOW, pace_on, settings  # noqa: F401  (autouse fixture)
from tests.unit.test_batch_pipeline_sweep_owner_chain import Recording
from utils.batch_pipeline import projection, projection_discovery, projection_overlap, projection_sweep_shadow
from utils.batch_pipeline import metrics
from utils.batch_pipeline.metrics import SWEEP_SHADOW_OUTCOMES, SWEEP_SHADOW_READS

FAMILIES = (
    metrics.SWEEP_SHADOW_ROWS,
    metrics.SWEEP_SHADOW_OWNER_SHARD,
    metrics.SWEEP_SHADOW_OWNER_MISSING,
    metrics.SWEEP_SHADOW_LEADER_CAPACITY,
)


def shadow_series():
    # The shadow families alone: collecting the process-wide registry is slow and unrelated.
    return [
        sample
        for family in FAMILIES
        for metric in family.collect()
        for sample in metric.samples
        if not sample.name.endswith('_created')
    ]


from utils.batch_pipeline.projection_discovery import ProjectionDiscovery
from utils.batch_pipeline.projection_sweep_shadow import SweepShadow, owner_shard

NAMESPACE = 'batch_pipeline_prod'
PREFIX = 'omi_batch_pipeline_sweep_shadow'


class Snapshot:
    """Firestore DocumentSnapshot surface the shadow uses: ``get`` raises on a missing field."""

    def __init__(self, row):
        self.row = dict(row)

    def get(self, field):
        return self.row[field]


class SnapshotLog(ResultLog):
    """The contract model's page query, also handing back the documents it read, like FirestoreStore."""

    drop_owner_key: frozenset = frozenset()
    streamed_rows = 0  # rows the queries that carried ``snapshots`` returned: what the shadow must count

    def projection_page(self, limit=100, *, snapshots=None, **scope):
        ids, cursor = super().projection_page(limit, **scope)
        if snapshots is not None:
            self.streamed_rows += len(ids)
            for sid in ids:
                row = {
                    k: v for k, v in self.results[sid].items() if not (k == 'owner_key' and sid in self.drop_owner_key)
                }
                snapshots[sid] = Snapshot(row)
        return ids, cursor


def build(*, shadow: bool):
    log = SnapshotLog()
    for n in range(8):
        # Blocked for good: the owner's watermark names a head that is not in the log.
        log.commit('stuck', 'z', f'old-{n:03d}', ['z'])
    log.owners[projection.owner_key('stuck')] = {'projection_watermark': 'never'}
    for n in range(8):
        log.commit(f'done-owner-{n}', f'd{n}', f'done-{n:03d}', [f'done-{n:03d}'], state='persisted')
    for n in range(6):
        owner = f'owner-{n % 3}'
        log.commit(owner, f'c-{n}', f'mid-{n:03d}', [f'mid-{n:03d}'])
    log.clock = NOW - 30.0  # rows committed from here on fall inside the newest-commits window
    for n in range(4):
        log.commit(f'fresh-owner-{n % 3}', f'f-{n}', f'fresh-{n}', [f'fresh-{n}'])
    recorder = Recording(log)
    projector = projector_for(log)
    projector.store = recorder
    for discovery in (projector.discovery, projector.assignment_discovery, projector.finish_discovery):
        discovery.store = recorder
        discovery.random = lambda: 0.0
    projector.stock_pace.monotonic = lambda: 1_000.0
    projector.clock = lambda: NOW
    projector.sweep_shadow_namespace = NAMESPACE if shadow else None
    return log, recorder, projector


def without_snapshots(calls, *, ordered=True):
    stripped = [(name, args, tuple(item for item in kwargs if item[0] != 'snapshots')) for name, args, kwargs in calls]
    # Prefetch threads interleave per-row reads nondeterministically; compare those as a multiset.
    return stripped if ordered else sorted(map(repr, stripped))


def page_queries(calls):
    return [call for call in calls if call[0].startswith('projection_page') or call[0] == 'projection_pending']


def sample(name, labels=None):
    wanted = f'{PREFIX}_{name}'
    return next((s.value for s in shadow_series() if s.name == wanted and s.labels == (labels or {})), 0.0)


def shadow_samples():
    rows = {
        (r, o): sample('rows_total', {'read': r, 'outcome': o})
        for r in SWEEP_SHADOW_READS
        for o in SWEEP_SHADOW_OUTCOMES
    }
    shards = {s: sample('owner_shard_total', {'shards': '4', 'shard': str(s)}) for s in range(4)}
    missing = {r: sample('owner_missing_total', {'read': r}) for r in SWEEP_SHADOW_READS}
    return rows, shards, missing, sample('leader_capacity_rows_total')


def delta(before, after):
    rows = {k: after[0][k] - before[0][k] for k in after[0] if after[0][k] != before[0][k]}
    shards = sum(after[1].values()) - sum(before[1].values())
    missing = {k: after[2][k] - before[2][k] for k in after[2] if after[2][k] != before[2][k]}
    return rows, shards, missing, after[3] - before[3]


@pytest.fixture
def sketches(monkeypatch):
    registry = CollectorRegistry()
    observer = projection_overlap.OverlapObserver(registry=registry, clock=lambda: 1200.0)
    monkeypatch.setattr(projection_overlap, '_default_observer', observer)
    return observer, registry


def visits(registry, mode):
    return registry.get_sample_value(
        f'{projection_overlap.PREFIX}_visits_total', {'data_namespace': NAMESPACE, 'mode': mode}
    )


@pytest.mark.parametrize('drain', [False, True])
def test_shadow_makes_no_extra_reads_and_changes_no_behaviour(monkeypatch, sketches, drain):
    monkeypatch.setenv('BATCH_PIPELINE_OWNER_DRAIN_ENABLED', 'true' if drain else 'false')
    # Read-ahead runs speculative chain loads on the storage pool, so whether an
    # abandoned one still reaches the store depends on scheduling. That is not
    # this comparison: pin it off so the two runs' reads are call for call.
    monkeypatch.setenv('BATCH_PIPELINE_PROJECTION_PREFETCH', '0')
    _, registry = sketches
    runs = {}
    for shadow in (False, True):
        log, recorder, projector = build(shadow=shadow)
        before = shadow_samples()
        counts = [projector.sweep() for _ in range(2)]
        runs[shadow] = SimpleNamespace(
            log=log,
            calls=recorder.calls,
            counts=counts,
            projector=projector,
            metrics=delta(before, shadow_samples()),
        )
    off, on = runs[False], runs[True]
    # Zero extra Firestore reads: identical page queries and per-row reads, call for call.
    assert without_snapshots(page_queries(on.calls)) == without_snapshots(page_queries(off.calls))
    assert without_snapshots(on.calls, ordered=False) == without_snapshots(off.calls, ordered=False)
    pages = [call for call in on.calls if call[0] == 'projection_page' and dict(call[2]).get('limit', 0) > 1]
    assert pages and all('snapshots' in dict(call[2]) for call in pages)  # the reuse path really ran
    assert not any('snapshots' in dict(call[2]) for call in off.calls)  # off keeps the exact legacy call
    # No behaviour change: same counts, writes, drains, follow-ups and durable rows.
    assert on.counts == off.counts
    assert on.log.persist_order == off.log.persist_order
    assert on.log.results == off.log.results
    assert on.projector.drain_requests == off.projector.drain_requests
    assert on.projector.chain_followups == off.projector.chain_followups
    assert on.projector.has_async_followups == off.projector.has_async_followups
    # The disabled shadow records no observations.
    assert off.metrics == ({}, 0, {}, 0)
    rows, shards, missing, capacity = on.metrics
    assert missing == {}
    assert shards > 0
    assert capacity == 2 * 2 * 100  # two passes, assignment + finish page, at the default page size
    for read, outcome in rows:
        assert read in SWEEP_SHADOW_READS and outcome in SWEEP_SHADOW_OUTCOMES
    assert sum(n for (read, _), n in rows.items() if read == 'finish') > 0
    assert sum(n for (read, _), n in rows.items() if read != 'finish') > 0
    # The outcome counter carries what today only reaches logs (completed + waiting + blocked + error).
    for name in ('completed', 'error'):
        assert sum(n for (_, outcome), n in rows.items() if outcome == name) == sum(c[name] for c in on.counts)
    # Visits are every row the page queries streamed, before the offered-row filter, so at least
    # every row the pass handled.
    assert visits(registry, 'sweep_rows') == on.log.streamed_rows >= sum(n for n in rows.values())
    assert visits(registry, 'sweep_owners') == shards
    # Owners handed to the drain, once per owner per pass; none when the sweep walks chains itself.
    requested = visits(registry, 'sweep_requested')
    assert requested > 0 if drain else requested == 0
    if drain:
        assert set(on.projector.drain_requests) and len(on.projector.drain_requests) <= requested
    exported = generate_latest(registry).decode() + repr(shadow_series())
    assert 'owner-' not in exported and 'fresh-' not in exported and 'stuck' not in exported


def test_rows_without_owner_key_are_counted_missing_by_read(monkeypatch, sketches):
    log, _, projector = build(shadow=True)
    log.drop_owner_key = frozenset(sid for sid in log.results if sid.startswith(('fresh-', 'done-')))
    before = shadow_samples()
    projector.sweep()
    _, _, missing, _ = delta(before, shadow_samples())
    assert missing.get('newest', 0) > 0
    assert missing.get('finish', 0) > 0


def test_disabled_shadow_does_nothing(monkeypatch):
    calls = Mock(side_effect=AssertionError('no observation while off'))
    monkeypatch.setattr(projection_overlap, 'observe_page', calls)
    shadow = SweepShadow(None)
    assert shadow.snapshots() is None
    shadow.page([('a', None, 'main')], 100)
    shadow.row('main', 'completed')
    shadow.request('uid-a')
    shadow.finish()
    assert shadow.rows == {} and shadow.requested == set()


def test_observer_failures_never_reach_the_sweep(monkeypatch, caplog):
    monkeypatch.setattr(projection_overlap, 'observe_page', Mock(side_effect=RuntimeError('boom-uid-a')))
    monkeypatch.setattr(projection_sweep_shadow, '_warned_at', [float('-inf')])
    caplog.set_level('WARNING', logger=projection_sweep_shadow.__name__)
    shadow = SweepShadow(NAMESPACE)
    shadow.page([('a', object(), 'main')], 100)
    shadow.row('main', 'completed')
    shadow.request('uid-a')
    shadow.finish()
    assert shadow.rows == {} and shadow.requested == set()
    # One rate-limited warning for both failures, with no exception payload, row or owner.
    assert [record.getMessage() for record in caplog.records] == [
        'event=batch_projection action=sweep_shadow outcome=observer_error stage=page'
    ]
    assert 'uid-a' not in caplog.text and 'boom' not in caplog.text


@pytest.mark.parametrize('key, shard', [('0' * 64, 0), ('00000003' + 'f' * 56, 3), ('ffffffff', 3)])
def test_owner_shard_of_hex_owner_keys(key, shard):
    assert owner_shard(key) == shard


@pytest.mark.parametrize('key', [None, '', 'abc', 'not-hex-at-all', 12345678])
def test_unusable_owner_keys_have_no_shard(key):
    assert owner_shard(key) is None


def test_projector_reads_namespace_only_from_firestore_and_respects_the_off_switch(monkeypatch):
    store = object.__new__(FirestoreStore)
    store.namespace = NAMESPACE
    assert projection.Projector(store, Mock()).sweep_shadow_namespace == NAMESPACE
    assert projection.Projector(ResultLog(), Mock()).sweep_shadow_namespace is None
    mirror = object.__new__(DualStore)
    mirror.primary = store
    assert projection.Projector(mirror, Mock()).sweep_shadow_namespace is None
    monkeypatch.setenv('BATCH_PIPELINE_PROJECTION_OVERLAP_DIAGNOSTICS', 'off')
    assert projection.Projector(store, Mock()).sweep_shadow_namespace is None


# --- the Firestore query layer: snapshots are the documents already streamed -----------------------


class Query:
    def __init__(self, client):
        self.client = client

    def where(self, *_):
        return self

    order_by = start_at = start_after = where

    def limit(self, n):
        self.n = n
        return self

    def stream(self):
        self.client.streams += 1
        return [
            SimpleNamespace(id=sid, to_dict=lambda row=row: dict(row), get=lambda field, row=row: row[field])
            for sid, row in self.client.rows[: self.n]
        ]


class Client:
    def __init__(self, rows):
        self.rows, self.streams = rows, 0

    def collection(self, _):
        return SimpleNamespace(where=lambda *a: Query(self).where(*a), document=lambda sid: sid)

    def document(self, *_):
        raise AssertionError('no per-document reads')


class QueryStore(FirestoreStore):
    """The real FirestoreStore page queries over a fake client (no stage or credential lookup)."""

    @property
    def client(self):
        return self.fake


@pytest.mark.parametrize('pagination', [False, True])
def test_firestore_page_snapshots_cost_no_extra_stream(monkeypatch, pagination):
    monkeypatch.setattr(projection_discovery, 'projection_pagination_enabled', lambda: pagination)
    monkeypatch.setattr(projection_discovery, 'projection_striping_enabled', lambda: False)
    rows = [(f'seg-{n}', {'committed_at': float(n), 'owner_key': f'{n:064x}'}) for n in range(5)]
    reads = {}
    filled = {}
    for reuse in (None, filled):
        client = Client(rows)
        store = object.__new__(QueryStore)
        store.fake, store.namespace = client, NAMESPACE
        options = {} if reuse is None else {'snapshots': reuse}
        page = ProjectionDiscovery(store).next(limit=100, **options)
        reads[reuse is None] = (page, client.streams)
    assert reads[True] == reads[False] == ([sid for sid, _ in rows], 1)
    # The reuse dict holds exactly the streamed documents, and the shadow reads owner_key off them.
    assert list(filled) == [sid for sid, _ in rows]
    assert [projection_sweep_shadow.snapshot_owner_key(filled[sid]) for sid, _ in rows] == [
        row['owner_key'] for _, row in rows
    ]


def test_blocked_recent_rows_the_newest_read_streams_again_are_still_visits(monkeypatch, sketches):
    """Codex P2 on #27389: rows re-read but not re-offered were read and billed; they are visits."""
    _, registry = sketches
    pace_on(monkeypatch)
    log, recorder, projector = build(shadow=True)
    log.clock = NOW - 20.0
    blocked = [f'recent-stuck-{n}' for n in range(3)]
    for sid in blocked:
        log.commit('recent-stuck', 'rs', sid, ['rs'])
    log.owners[projection.owner_key('recent-stuck')] = {'projection_watermark': 'never'}
    clock = [1_000.0]
    projector.stock_pace.monotonic = lambda: clock[0]
    projector.sweep()  # full pass: the newest read offers the blocked rows once
    assert all(log.results[sid]['projection_state'] == 'pending' for sid in blocked)
    clock[0] += 60  # paced: newest-only
    newest = projector.assignment_discovery.newest
    returned = []

    def recording_newest(*args, **kwargs):
        rows = newest(*args, **kwargs)
        returned.append(rows)
        return rows

    monkeypatch.setattr(projector.assignment_discovery, 'newest', recording_newest)
    rows_before, owners_before = visits(registry, 'sweep_rows'), visits(registry, 'sweep_owners')
    streamed_before, before = log.streamed_rows, shadow_samples()
    projector.sweep()
    assert returned == [[]]  # the newest read returns none of them: already offered
    assert log.streamed_rows - streamed_before == len(blocked)  # but it read them again
    assert visits(registry, 'sweep_rows') - rows_before == len(blocked)
    assert visits(registry, 'sweep_owners') - owners_before == 1
    assert delta(before, shadow_samples())[0] == {}  # nothing handled: rows are metrics only


def test_a_paced_newest_only_pass_records_the_half_page_it_read(monkeypatch, sketches):
    pace_on(monkeypatch)
    log, recorder, projector = build(shadow=True)
    clock = [1_000.0]
    projector.stock_pace.monotonic = lambda: clock[0]
    projector.sweep()  # a new process reads the stock at once: assignment page + finish page
    clock[0] += 60  # stock scan not due
    before, calls = shadow_samples(), len(recorder.calls)
    projector.sweep()
    limits = [dict(call[2]).get('limit') for call in recorder.calls[calls:] if call[0] == 'projection_page']
    assert limits == [50]  # newest-only
    assert delta(before, shadow_samples())[3] == 50


# --- scrape and label bounds --------------------------------------------------------------------


@pytest.mark.parametrize('profile', ['cloud_run_gmp_sync.yaml', 'cloud_run_gmp_backend_sync.yaml'])
def test_shadow_families_survive_the_cloud_run_keep_filter(profile):
    backend = Path(__file__).resolve().parents[2]
    rules = effective_rules(
        yaml.safe_load((backend / 'deploy' / profile).read_text())['spec']['endpoints'][0]['metricRelabeling']
    )
    names = {sample.name for sample in shadow_series()}
    assert {f'{PREFIX}_{n}' for n in ('rows_total', 'owner_shard_total', 'owner_missing_total')} <= names
    assert f'{PREFIX}_leader_capacity_rows_total' in names
    for name in names:
        for rule in rules:
            if rule['action'] == 'keep':
                assert re.fullmatch(rule['regex'], name), name


def test_shadow_series_are_a_small_closed_set():
    series = shadow_series()
    assert len(series) <= len(SWEEP_SHADOW_READS) * (len(SWEEP_SHADOW_OUTCOMES) + 1) + 4 + 1
    allowed = {'read', 'outcome', 'shards', 'shard'}
    assert all(set(sample.labels) <= allowed for sample in series)
    assert projection_sweep_shadow.SWEEP_SHADOW_SHARDS == 4
