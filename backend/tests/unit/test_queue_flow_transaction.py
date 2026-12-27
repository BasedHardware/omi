"""Committed queue counts survive SDK retries without charging rolled-back attempts."""

import pytest

from utils.observability import queue_flow_transaction as flow


def test_retries_publish_only_final_attempt(monkeypatch):
    observed = []
    monkeypatch.setattr(flow, 'record_queue_rows', lambda *args: observed.append(args))

    def retry_once(attempt):
        def commit(tx):
            attempt(tx, 8)
            return attempt(tx, 3)

        return commit

    @flow.track_queue_transaction(retry_once)
    def operation(tx, changed):
        flow.stage_queue_rows(tx, 'memory_outbox', 'in', changed)
        flow.stage_queue_rows(tx, 'memory_outbox', 'in', 1)
        return changed

    assert operation(object()) == 3
    assert observed == [('memory_outbox', 'in', 4)]


def test_refused_commit_publishes_nothing(monkeypatch):
    observed = []
    monkeypatch.setattr(flow, 'record_queue_rows', lambda *args: observed.append(args))

    monkeypatch.setattr(flow, 'observe_drain_age', lambda *args: observed.append(args))

    def reject(attempt):
        def commit(tx):
            attempt(tx)
            raise RuntimeError('commit refused')

        return commit

    @flow.track_queue_transaction(reject)
    def operation(tx):
        flow.stage_queue_rows(tx, 'conversation_finalization', 'done', accepted_at=10)

    with pytest.raises(RuntimeError, match='commit refused'):
        operation(object())
    assert observed == []


def test_drain_age_uses_only_the_committed_attempt_and_observation_time(monkeypatch):
    from utils.observability import queue_flow

    clock = [100]
    samples = []
    monkeypatch.setattr(queue_flow, '_log_export', lambda: False)
    monkeypatch.setattr(queue_flow, 'epoch_time', lambda: clock[0])
    monkeypatch.setattr(queue_flow.DRAIN_AGE.labels('memory_outbox', 'retired'), 'observe', samples.append)

    def retry_and_commit(attempt):
        def commit(tx):
            attempt(tx, 10)
            attempt(tx, 60)
            assert not samples
            clock[0] = 150

        return commit

    @flow.track_queue_transaction(retry_and_commit)
    def write(tx, immutable_admission):
        flow.stage_queue_rows(tx, 'memory_outbox', 'done', accepted_at=immutable_admission, disposition='retired')

    write(object())
    assert samples == [90]


def test_staged_counter_is_bound_to_committed_attempt():
    from unittest.mock import Mock

    rejected, committed, unrelated = Mock(), Mock(), Mock()

    def retry(attempt):
        def run(tx):
            attempt(tx, rejected)
            return attempt(tx, committed)

        return run

    @flow.track_queue_transaction(retry)
    def work(tx, counter):
        flow.stage_counter(object(), unrelated)
        flow.stage_counter(tx, counter)
        counter.inc.assert_not_called()
        return True

    assert work(object())
    rejected.inc.assert_not_called()
    unrelated.inc.assert_not_called()
    committed.inc.assert_called_once_with()


def test_staged_counter_cannot_change_commit_result():
    from unittest.mock import Mock

    counter = Mock()
    counter.inc.side_effect = RuntimeError('unavailable')

    def reject(attempt):
        def run(tx):
            attempt(tx)
            raise ValueError('failed commit')

        return run

    def work(tx):
        flow.stage_counter(tx, counter)
        return True

    with pytest.raises(ValueError, match='failed commit'):
        flow.track_queue_transaction(reject)(work)(object())
    counter.inc.assert_not_called()
    assert flow.track_queue_transaction(lambda operation: operation)(work)(object())
    counter.inc.assert_called_once_with()
