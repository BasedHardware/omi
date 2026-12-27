"""An interrupted daily rotation preserves the cutoff, tail and oldest observation."""

from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

from tests.unit.test_held_content_deletion import artifacts, authority, settled_source  # noqa: F401
from tests.unit.test_retained_link_retry import pending  # noqa: F401
from utils.sync import retained_sources as retained


def test_rotation_age_survives_restart_and_resets_only_on_commit(monkeypatch):
    client = Mock()
    cursor = client.collection.return_value.document.return_value
    progress = cursor.get.return_value
    progress.exists = True
    start = datetime.now(timezone.utc) - timedelta(hours=25)
    progress.to_dict.return_value = {'before': start, 'totals': {}}
    batch = client.batch.return_value
    batch.commit.side_effect = [RuntimeError('interrupted'), None]
    monkeypatch.setattr(retained.cap_hold, 'get_firestore_client', lambda: client)
    monkeypatch.setattr(retained.store, 'retained_page', lambda *a, **kw: [])
    retained.daily_page()
    assert retained.ROTATION_AGE._value.get() >= 25 * 3600
    retained.daily_page()
    assert retained.ROTATION_AGE._value.get() == 0


def test_deadline_resumes_pending_tail_across_midnight_and_preserves_oldest(pending, monkeypatch):
    row, fresh, lookup, objects = pending
    client = Mock()
    progress = client.collection.return_value.document.return_value.get.return_value
    progress.exists = True
    before = datetime.now(timezone.utc) - timedelta(days=1)
    row['retained_at'] = before - timedelta(hours=1)
    progress.to_dict.return_value = {'before': before}
    first = Mock()
    first.reference.path = 'users/synthetic/stt_cap_holds/first'
    first.to_dict.return_value = dict(row, retained_at=before - timedelta(days=8))
    page = Mock(side_effect=[[first, fresh], [fresh], [fresh]])
    monkeypatch.setattr(retained.store, 'retained_page', page)
    monkeypatch.setattr(retained.cap_hold, 'get_firestore_client', lambda: client)
    monkeypatch.setattr(retained, '_deleted', lambda *a: set())
    monkeypatch.setattr(retained.rpc_deadline, 'remaining', lambda: 0.4)
    for _ in range(2):
        retained.daily_page()
        fields = client.batch.return_value.update.call_args.args[1]
        assert fields['after']['path'] == first.reference.path
        assert fields['before'] == before and fields['completed'] is None
        assert fields['oldest'] == int(first.to_dict()['retained_at'].timestamp())
        progress.to_dict.return_value = fields
    lookup.assert_not_called()
    assert row['retained_link_attempts'] == 0
    monkeypatch.setattr(retained.rpc_deadline, 'remaining', lambda: 25)
    retained.daily_page()
    fields = client.batch.return_value.update.call_args.args[1]
    assert page.call_args.kwargs['after']['path'] == first.reference.path
    assert fields['completed'] and fields['after'] is None
    assert fields['last_oldest'] == int(first.to_dict()['retained_at'].timestamp())
    assert row['retained_links_complete'] and lookup.call_count == 1 and objects
