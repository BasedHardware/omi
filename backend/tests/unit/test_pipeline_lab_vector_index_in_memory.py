"""The product chain entries keep the run's vector index in memory and never write it to the run dir.

A day's index (3072-d float vectors for the whole start state) dumped as ``vector_index.json`` was
600-770 MB per run, and the orchestrator copied it into each chain stage-cache entry as an artifact.
Nothing reads it back, so neither entry gives the index a path.

Hermetic: synthetic corpus day, fake embedder, the product replay swapped for a stub that upserts.
"""

import asyncio
from contextlib import contextmanager
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from testing.pipeline_lab import cli
from testing.pipeline_lab.contracts import RunRecord
from testing.pipeline_lab.seed.synthetic import write_synthetic_snapshot
from testing.pipeline_lab.store import Store
from testing.pipeline_lab.vector.index import NumericVectorIndex

DAY = '2026-03-14'
DIMENSION = 8


@pytest.fixture()
def lab(tmp_path, monkeypatch):
    root = tmp_path / 'store'
    monkeypatch.setenv('OMI_PIPELINE_LAB_ROOT', str(root))
    monkeypatch.setenv('OMI_PIPELINE_LAB_VERDICTS', str(tmp_path / 'verdicts'))
    monkeypatch.setenv('OMI_PIPELINE_LAB_LLM_PROXY_URL', 'http://127.0.0.1:9')  # never called: the replay is stubbed
    monkeypatch.setenv('OMI_PIPELINE_LAB_EMBEDDER', 'fake')
    monkeypatch.setenv('OMI_PIPELINE_LAB_EMBED_DIMENSION', str(DIMENSION))
    snap = write_synthetic_snapshot(tmp_path / 'snap', day=DAY)
    assert cli.main(['--json', 'corpus', 'add-day', '--snapshot', str(snap), '--date', DAY, '--timezone', 'UTC']) == 0
    store = Store(root=root, verdicts_root=tmp_path / 'verdicts')
    (day,) = [d for d in store.list_days() if d.date == DAY]
    store.create_run(RunRecord(run_id='run-1', day_id=day.day_id, ref='HEAD'))
    return store


def _stub_replay(seen):
    async def replay(spec):
        index = spec.vector_index
        index.upsert(vectors=[('v-1', [1.0] + [0.0] * (DIMENSION - 1), {'uid': 'u'})], namespace='ns1')
        seen.append(index)
        return {}

    return replay


def test_classic_entry_index_is_in_memory_only(lab, monkeypatch):
    from testing.pipeline_lab.chain import entry
    from testing.pipeline_lab.chain import run as chain_run

    seen = []
    monkeypatch.setattr(chain_run, 'replay_chain', _stub_replay(seen))
    entry.run(lab.root, 'run-1', 'product')

    (index,) = seen
    assert index.path is None and index.dimension == DIMENSION and index.count('ns1') == 1
    assert not list(lab.run_dir('run-1').rglob('vector_index*'))


def test_v3_entry_index_is_in_memory_only(lab, monkeypatch):
    from testing.pipeline_lab.v3 import corpus as v3_corpus
    from testing.pipeline_lab.v3 import entry
    from testing.pipeline_lab.v3 import run as v3_run
    from testing.pipeline_lab.scenario import budget

    monkeypatch.setattr(budget, 'install', lambda *args: args[-1])

    seen = []
    monkeypatch.setattr(v3_run, 'replay_v3', _stub_replay(seen))
    monkeypatch.setattr(v3_corpus, 'read_day_recordings', lambda store, day_id: [])
    entry.run(lab.root, 'run-1', 'product')

    (index,) = seen
    assert index.path is None and index.dimension == DIMENSION and index.count('ns1') == 1
    assert not list(lab.run_dir('run-1').rglob('vector_index*'))


def _stub_replay_env(monkeypatch, module):
    @contextmanager
    def fake_env(*args, **kwargs):
        yield SimpleNamespace(
            firestore=object(),
            redis=object(),
            network=SimpleNamespace(refusals=[]),
            decisions=SimpleNamespace(rows=[], record=lambda *a, **k: None),
        )

    @contextmanager
    def fake_clock(*args, **kwargs):
        yield

    class FakeSinks:
        def __init__(self, *args, **kwargs):
            self.notifications = []
            self.egress = []

        def install(self, stack):
            return self

    class FakeBarrier:
        def instrument_product(self, stack):
            return {}

    monkeypatch.setattr(module, 'lab_environment', fake_env)
    monkeypatch.setattr(module, 'CaptureSinks', FakeSinks)
    monkeypatch.setattr(module, 'ExecutorBarrier', FakeBarrier)
    monkeypatch.setattr(module, '_record_processing_failures', lambda *a, **k: None)
    monkeypatch.setattr(module, 'installed_clock', fake_clock)


def _path_backed_spy_index(path):
    index = NumericVectorIndex.open(path, dimension=DIMENSION)
    index.upsert(vectors=[('v-1', [1.0] + [0.0] * (DIMENSION - 1), {'uid': 'u'})], namespace='ns1')
    save_calls = []

    def spy_save(*args, **kwargs):
        save_calls.append((args, kwargs))
        raise AssertionError('replay teardown must not save vector_index.json')

    index.save = spy_save
    return index, save_calls


def test_replay_chain_teardown_never_saves_vector_index(tmp_path, monkeypatch):
    from testing.pipeline_lab import vector as lab_vector
    from testing.pipeline_lab.chain import run as chain_run

    _stub_replay_env(monkeypatch, chain_run)
    monkeypatch.setattr(lab_vector, 'install_vector_index', lambda stack, idx: None)
    monkeypatch.setattr(chain_run, 'ProductChainStore', lambda: object())
    monkeypatch.setattr(chain_run, 'ProductFinalizer', lambda fs: object())

    class FakeChainDriver:
        def __init__(self, *args, **kwargs):
            pass

        async def run(self, items):
            return SimpleNamespace(as_dict=lambda: {}, export_seconds=0.0)

    monkeypatch.setattr(chain_run, 'ChainDriver', FakeChainDriver)

    index, save_calls = _path_backed_spy_index(tmp_path / 'vector_index.json')
    spec = chain_run.ChainRunSpec(
        run_dir=tmp_path,
        day_start=datetime(2026, 3, 14, tzinfo=timezone.utc),
        conversations=[],
        start_state=None,
        vector_index=index,
    )
    asyncio.run(chain_run.replay_chain(spec))

    assert save_calls == []
    assert not list(tmp_path.rglob('vector_index*'))


def test_replay_v3_teardown_never_saves_vector_index(tmp_path, monkeypatch):
    from testing.pipeline_lab import vector as lab_vector
    from testing.pipeline_lab.v3 import run as v3_run
    from testing.pipeline_lab.scenario import budget

    monkeypatch.setattr(budget, 'install', lambda *args: args[-1])

    _stub_replay_env(monkeypatch, v3_run)
    monkeypatch.setattr(lab_vector, 'install_vector_index', lambda stack, idx: None)
    monkeypatch.setattr(v3_run, 'ProductChainStore', lambda: object())
    monkeypatch.setattr(v3_run, 'ProductFinalizer', lambda fs: object())
    monkeypatch.setattr(v3_run, 'install_attribution', lambda stack: None)
    monkeypatch.setattr(v3_run, 'install_emulator_size_errors', lambda stack: None)
    monkeypatch.setattr(v3_run, 'install_planner_trace', lambda stack, target: None)
    monkeypatch.setattr(v3_run, 'admit', lambda uid: {'admitted': True})
    monkeypatch.setattr(v3_run, 'clear_admission', lambda uid: None)
    monkeypatch.setattr(v3_run, 'read_v3_rows', lambda uid: ([], []))
    monkeypatch.setattr(v3_run, 'export_conversations', lambda *a, **k: [])

    class FakeTasks:
        created = 0
        duplicates = 0

        def __init__(self, *args, **kwargs):
            pass

        def install(self, stack):
            return {}

        def pending(self):
            return 0

    class FakeV3Driver:
        def __init__(self, *args, **kwargs):
            pass

        async def run(self, arrivals):
            return SimpleNamespace(
                warnings=[],
                summary=lambda: {'status': 'ok'},
                as_dict=lambda: {'events': []},
            )

    monkeypatch.setattr(v3_run, 'LoopbackTasks', FakeTasks)
    monkeypatch.setattr(v3_run, 'V3Driver', FakeV3Driver)

    index, save_calls = _path_backed_spy_index(tmp_path / 'vector_index.json')
    spec = v3_run.V3RunSpec(
        run_dir=tmp_path,
        day_start=datetime(2026, 3, 14, tzinfo=timezone.utc),
        day_end=datetime(2026, 3, 15, tzinfo=timezone.utc),
        recordings=[],
        start_state=None,
        vector_index=index,
    )
    asyncio.run(v3_run.replay_v3(spec))

    assert save_calls == []
    assert not list(tmp_path.rglob('vector_index*'))
