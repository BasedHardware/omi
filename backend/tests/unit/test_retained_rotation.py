"""An interrupted daily rotation preserves the cutoff, tail and oldest observation."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from google.api_core.exceptions import FailedPrecondition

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


@pytest.mark.parametrize('existing', [False, True])
@pytest.mark.parametrize('failure', ['index', 'query', 'commit'])
def test_failed_first_page_keeps_the_original_clock(monkeypatch, existing, failure):
    client = Mock()
    cursor = client.collection.return_value.document.return_value
    progress = cursor.get.return_value
    progress.exists = existing
    progress.to_dict.return_value = {'completed': '2026-01-01'} if existing else {}
    batch = client.batch.return_value
    page = Mock(return_value=[])
    if failure == 'commit':
        batch.commit.side_effect = RuntimeError('interrupted')
    else:
        page.side_effect = FailedPrecondition('index') if failure == 'index' else RuntimeError('unavailable')
    monkeypatch.setattr(retained.cap_hold, 'get_firestore_client', lambda: client)
    monkeypatch.setattr(retained.store, 'retained_page', page)
    retained.daily_page()
    opened = cursor.update if existing else cursor.create
    assert set(opened.call_args.args[0]) == {'before'}
    if failure == 'commit':
        assert batch.update.call_args.kwargs['option']._last_update_time == opened.return_value.update_time
    start = opened.call_args.args[0]['before']
    progress.exists = True
    progress.to_dict.return_value = {'before': start}
    monkeypatch.setattr(retained, 'datetime', SimpleNamespace(now=lambda tz: start + timedelta(hours=25)))
    retained.daily_page()
    opened.assert_called_once()
    assert page.call_args.args[0] == start
    assert retained.ROTATION_AGE._value.get() == 25 * 3600


def test_expired_preference_read_does_not_skip_the_pending_tail(pending, monkeypatch):
    row, fresh, lookup, objects = pending
    first = Mock()
    first.reference.path = 'users/other/stt_cap_holds/first'
    first.to_dict.return_value = dict(row, retained_link_pending=False)
    clock = SimpleNamespace(now=0)
    monkeypatch.setattr(retained, 'time', SimpleNamespace(monotonic=lambda: clock.now))

    def read(uid):
        if uid == 'synthetic':
            clock.now += retained.SECONDS
            raise TimeoutError
        return False

    monkeypatch.setattr(retained, '_off_for_day', read)
    last, counts = retained._check([first, fresh])
    assert last is first and counts['unknown_link'] == 1
    assert row['retained_link_attempts'] == 0 and objects
    lookup.assert_not_called()


def test_deadline_after_first_completed_row_does_not_hide_a_truncated_delete(monkeypatch):
    first, second = Mock(), Mock()
    clock = SimpleNamespace(now=0)
    monkeypatch.setattr(retained, 'time', SimpleNamespace(monotonic=lambda: clock.now))

    def visit(snap, *args):
        if snap is first:
            return 'kept'
        clock.now += retained.SECONDS
        raise TimeoutError

    second.to_dict.return_value = {}
    monkeypatch.setattr(retained, '_visit', visit)
    last, _ = retained._check([first, second])
    assert last is first
    last, counts = retained._check([second])
    assert last is second and counts['deferred'] == 1
