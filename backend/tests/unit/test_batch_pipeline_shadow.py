"""Stored shadow jobs must never enter serving paths."""

from unittest.mock import Mock

import pytest

from utils.batch_pipeline.contracts import WorkItem
from utils.batch_pipeline.projection import Projector, ProjectionBlocked
from utils.batch_pipeline.scheduler import Scheduler


def test_projection_and_normal_scheduler_refuse_shadow_before_any_side_effect():
    projector = object.__new__(Projector)
    for method in (projector._persist_read, projector._project_read, projector._assign, projector._finish):
        with pytest.raises(ProjectionBlocked, match='shadow'):
            method('segment', {'shadow': True}, {}, None)
    item = WorkItem('segment', 'synthetic', 1, 'encrypted:shadow', 30, 2, shadow=True)
    with pytest.raises(ValueError, match='shadow'):
        Scheduler.enqueue_in_transaction(Mock(), item, 0)


def test_pre_shadow_normal_job_duplicates_keep_their_immutable_identity():
    from tests.unit.test_batch_pipeline_scheduler import MemoryStore
    from copy import deepcopy

    store = MemoryStore()
    queue = Scheduler(store)
    work = WorkItem('normal-segment', 'synthetic', 1, 'encrypted:normal', 30, 2)
    assert queue.enqueue(work, 1)
    # Live documents stay identical to those persisted before this rollout.
    assert 'shadow' not in store.rows['jobs', work.segment_id]
    before = deepcopy(store.rows)
    assert queue.enqueue(work, 2) is False
    assert store.rows == before


@pytest.mark.parametrize('silent', [None, False, True])
@pytest.mark.parametrize('asr_empty', [False, True])
def test_strict_silent_asr_empty_counter_requires_both_signals(monkeypatch, silent, asr_empty):
    from utils.batch_pipeline import worker_metrics

    counter = Mock()
    monkeypatch.setattr(worker_metrics, 'STRICT_VAD', counter)
    worker_metrics.strict_vad(silent, True, asr_empty=asr_empty)
    labels = [call.args[0] for call in counter.labels.call_args_list]
    assert ('strict_silent_asr_empty' in labels) is (silent is True and asr_empty)
    assert ('strict_silent_pyannote_nonempty' in labels) is (silent is True and not asr_empty)
    assert ('unavailable' in labels) is (silent is None and not asr_empty)
    assert ('evaluated' in labels) is (silent is not None and not asr_empty)
    if asr_empty:
        assert labels == (['strict_silent_asr_empty'] if silent else [])
