"""The product chain entries keep the run's vector index in memory and never write it to the run dir.

A day's index (3072-d float vectors for the whole start state) dumped as ``vector_index.json`` was
600-770 MB per run, and the orchestrator copied it into each chain stage-cache entry as an artifact.
Nothing reads it back, so neither entry gives the index a path.

Hermetic: synthetic corpus day, fake embedder, the product replay swapped for a stub that upserts.
"""

import pytest

from testing.pipeline_lab import cli
from testing.pipeline_lab.contracts import RunRecord
from testing.pipeline_lab.seed.synthetic import write_synthetic_snapshot
from testing.pipeline_lab.store import Store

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

    seen = []
    monkeypatch.setattr(v3_run, 'replay_v3', _stub_replay(seen))
    monkeypatch.setattr(v3_corpus, 'read_day_recordings', lambda store, day_id: [])
    entry.run(lab.root, 'run-1', 'product')

    (index,) = seen
    assert index.path is None and index.dimension == DIMENSION and index.count('ns1') == 1
    assert not list(lab.run_dir('run-1').rglob('vector_index*'))
