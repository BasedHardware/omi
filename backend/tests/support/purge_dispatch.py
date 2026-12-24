"""The one stand-in for Cloud Tasks in the tests of owed audio erasures."""

import pytest

from utils.conversations import deletion_batch_purge


@pytest.fixture
def purge_tasks(monkeypatch):
    """The tasks the reconciler sent, oldest first. The queue and its consumer are configured and idle."""
    sent = []
    monkeypatch.setattr(deletion_batch_purge, 'is_conversation_batch_purge_dispatch_configured', lambda: True)
    monkeypatch.setattr(deletion_batch_purge, 'conversation_batch_purge_consumer_ready', lambda: True)
    monkeypatch.setattr(deletion_batch_purge, 'conversation_batch_purge_task_pending', lambda *a, **k: False)
    send = lambda job, generation, **kind: sent.append({'job_id': job, 'generation': generation, **kind})
    monkeypatch.setattr(deletion_batch_purge, 'enqueue_conversation_batch_purge', send)
    return sent
