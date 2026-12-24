"""Regression test for #20025: a tombstoned row with no ``created_at`` must not
crash ``get_mcp_conversation_cards_page`` with an unhandled ``ValueError``.

Before the fix, every raw doc in a scanned batch (visible or not) overwrote
``last_position`` with ``(raw.get('created_at'), doc.id)``. If the last doc in
a non-exhausted batch was a tombstone missing ``created_at``, the next scan
iteration unpacked ``last_position`` and raised
``ValueError('conversation keyset timestamp is invalid')`` -- an unhandled
crash from a single legitimate first-page request, no malformed external
cursor required.
"""

import time
from datetime import datetime, timezone
from unittest.mock import MagicMock

from google.api_core.exceptions import DeadlineExceeded

from database import mcp_conversation_pages
from utils.other.list_budget import ListReadBudget

T1 = datetime(2026, 6, 1, tzinfo=timezone.utc)
T0 = datetime(2026, 5, 1, tzinfo=timezone.utc)


class _FakeDoc:
    def __init__(self, doc_id, data):
        self.id = doc_id
        self._data = data
        self.update_time = None

    def to_dict(self):
        return dict(self._data)


def _self_returning_query():
    query = MagicMock()
    for method in ('where', 'order_by', 'select', 'limit', 'start_after'):
        getattr(query, method).return_value = query
    return query


def test_tombstone_without_created_at_stops_scan_instead_of_raising(monkeypatch):
    monkeypatch.setattr(mcp_conversation_pages, 'deleted_ids', lambda uid, ids, **kwargs: set())
    client = MagicMock()
    query = _self_returning_query()
    client.collection.return_value.document.return_value.collection.return_value = query

    # One batch of limit+1 raw docs: a visible row, an invisible-but-timestamped
    # row, then a tombstone with no created_at. Not enough visible rows to stop
    # the scan on this batch alone, so the old code would advance last_position
    # to (None, 'conv-c') and raise on the next loop iteration.
    query.stream.return_value = [
        _FakeDoc('conv-a', {'id': 'conv-a', 'created_at': T1, 'discarded': False}),
        _FakeDoc('conv-b', {'id': 'conv-b', 'created_at': T0, 'discarded': True}),
        _FakeDoc('conv-c', {'id': 'conv-c', 'discarded': False}),
    ]

    page, resume = mcp_conversation_pages.get_mcp_conversation_cards_page(
        'u1',
        limit=2,
        firestore_client=client,
    )

    assert [conversation['id'] for conversation in page] == ['conv-a']
    # No valid keyset position survives the tombstone -- pagination ends safely
    # rather than handing back a cursor the next page would reject.
    assert resume is None


def test_keyset_returns_partial_stream_and_resumes_after_last_scanned(monkeypatch):
    monkeypatch.setattr(mcp_conversation_pages, 'deleted_ids', lambda uid, ids, **kwargs: set())
    client = MagicMock()
    query = _self_returning_query()
    client.collection.return_value.document.return_value.collection.return_value = query
    query.document.side_effect = lambda cid: cid

    def slow_stream():
        yield _FakeDoc('first', {'created_at': T1})
        yield _FakeDoc('hidden', {'created_at': T0, 'deleted': True})
        raise DeadlineExceeded('synthetic query timeout')

    query.stream.side_effect = [slow_stream(), [_FakeDoc('last', {'created_at': T0})]]
    budget = ListReadBudget(deadline_monotonic=time.monotonic() + 10)
    rows, resume = mcp_conversation_pages.get_mcp_conversation_cards_page(
        'u1', limit=3, firestore_client=client, budget=budget
    )
    assert budget.truncated
    assert [row['id'] for row in rows] == ['first']
    assert resume == (T0, 'hidden')
    next_rows, after = mcp_conversation_pages.get_mcp_conversation_cards_page(
        'u1', limit=3, firestore_client=client, after=resume
    )
    assert query.start_after.call_args.args[0] == {'created_at': T0, '__name__': 'hidden'}
    assert [row['id'] for row in next_rows] == ['last']
    assert after is None


def test_marker_batch_stops_after_probe_or_failure_consumes_transcript_deadline(monkeypatch):
    import pytest
    from database import conversation_markers, transcript_multipart

    for probe in (True, False):
        clock = [100.0]
        monkeypatch.setattr(transcript_multipart, 'monotonic', lambda: clock[0])
        deadline = transcript_multipart.ReadDeadline.start(0.5)
        client = MagicMock()
        markers = client.collection.return_value.document.return_value.collection.return_value
        stream = markers.select.return_value.limit.return_value.stream

        def expire(*args, **kwargs):
            assert 0 < kwargs['timeout'] <= 0.5
            clock[0] += 1.0
            if not probe:
                raise DeadlineExceeded('marker timeout')
            return [object()]

        stream.side_effect = client.get_all.side_effect = expire
        with pytest.raises(transcript_multipart.MultipartReadExpired):
            conversation_markers.deleted_ids(
                'u', [str(i) for i in range(10 if probe else 1)], client=client, read_deadline=deadline
            )
        assert stream.call_count == int(probe)
        assert client.get_all.call_count == int(not probe)
