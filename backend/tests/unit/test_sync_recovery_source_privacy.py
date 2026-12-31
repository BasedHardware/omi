from database.batch_pipeline_privacy import BatchPrivacyBlocked
from tests.unit.test_batch_pipeline_scheduler import MemoryTransaction


def test_unchanged_gpu_lease_checks_retained_source_on_cpu_compute_admission(monkeypatch):
    from tests.unit.test_batch_pipeline_admission import setup, tokens, authorize

    jobs, queue, lease, reserve = setup(monkeypatch)
    jobs.rows['jobs', 'segment']['capture_source_conversation_id'] = 'deleted-original'
    observed = []

    def check(tx, uid, conversation_ids=(), expected_generation=None):
        observed.extend(conversation_ids)
        if 'deleted-original' in conversation_ids:
            raise BatchPrivacyBlocked('conversation_deleted')
        return 0

    monkeypatch.setattr(MemoryTransaction, 'check_privacy', check)
    answer = authorize(jobs, tokens(lease), now=1)
    assert 'deleted-original' in observed
    assert answer['allowed'] == []
    assert answer['held_reason']['segment'] == 'privacy_blocked'
    reserve.assert_not_called()


def test_privacy_source_round_trips_without_changing_ordinary_worker_envelopes():
    from dataclasses import replace
    from utils.batch_pipeline.contracts import WorkItem, Priority

    ordinary = WorkItem('segment', 'owner', 1, 'gs://test/audio', 1, Priority(0))
    assert 'capture_source_conversation_id' not in ordinary.to_dict(include_nulls=True)
    isolated = replace(ordinary, capture_source_conversation_id='original')
    assert WorkItem(**isolated.to_dict()).capture_source_conversation_id == 'original'
    assert isolated.conversation_id is None
