"""A failed session-audio due scan must count its error outcome before re-raising."""

from unittest.mock import Mock

import pytest

from database import conversation_batch_purge_jobs as purge_jobs
from database.privacy_check_metrics import SESSION_AUDIO_PURGE_PASSES


def test_a_failed_session_audio_due_scan_counts_an_error():
    failure = RuntimeError('firestore unavailable')
    query = Mock()
    query.order_by.return_value = query
    query.limit.return_value = query
    query.stream.side_effect = failure
    queue = Mock()
    queue.where.return_value = query
    client = Mock()
    client.collection.return_value = queue
    count = lambda result: SESSION_AUDIO_PURGE_PASSES.labels(result)._value.get()

    before = count('error')
    with pytest.raises(RuntimeError, match='firestore unavailable'):
        purge_jobs.due_jobs(firestore_client=client, collection=purge_jobs.SESSION_AUDIO_COLLECTION)

    assert count('error') == before + 1
