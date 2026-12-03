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

    def reject(attempt):
        def commit(tx):
            attempt(tx)
            raise RuntimeError('commit refused')

        return commit

    @flow.track_queue_transaction(reject)
    def operation(tx):
        flow.stage_queue_rows(tx, 'conversation_finalization', 'done')

    with pytest.raises(RuntimeError, match='commit refused'):
        operation(object())
    assert observed == []
