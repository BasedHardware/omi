"""An untrusted capture clock never proposes or links a temporal duplicate."""

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from utils.conversations import duplicate_capture

T0 = datetime(2026, 10, 29, 1, 4, tzinfo=timezone.utc)
NOW = datetime(2026, 10, 29, 1, 5, tzinfo=timezone.utc)


def _row(cid, **extra):
    return dict(
        id=cid,
        source='omi',
        started_at=T0,
        finished_at=NOW,
        status='completed',
        transcript_segments=[dict(id=cid + '-s', start=0, end=30, text='Okay.', is_user=True)],
        **extra,
    )


@pytest.mark.parametrize('model', [False, True])
def test_untrusted_span_never_proposes_a_time_duplicate(model, monkeypatch):
    record = _row('receipt-source', capture_time_trust='untrusted')
    candidate = SimpleNamespace(**record) if model else record
    assert duplicate_capture.capture_record(candidate, 'u') is None
    query = Mock()
    monkeypatch.setattr(duplicate_capture.conversations_db, 'get_conversations_finished_after', query)
    duplicate_capture.link_duplicate_captures('u', candidate)
    query.assert_not_called()
