"""Events deleted, canceled or deselected on the phone stop reaching chat and meeting linking.

The phone sends its complete event-ID snapshot for the future part of each sync window;
the server tombstones (``removed_at``) future device meetings missing from it and never
deletes. A later upsert of the same event clears the tombstone.
"""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

import database.calendar_meetings as calendar_db
import routers.calendar_meetings as calendar_router

NOW = datetime.now(timezone.utc)


def _request(**overrides):
    fields = {
        'calendar_source': 'ios_calendar',
        'window_start': NOW - timedelta(days=1),
        'window_end': NOW + timedelta(days=14),
        'live_event_ids': ['keep'],
    }
    fields.update(overrides)
    return calendar_router.ReconcileDeviceMeetingsRequest(**fields)


def test_reconcile_refuses_non_device_sources():
    with pytest.raises(HTTPException) as raised:
        calendar_router.reconcile_device_calendar_meetings(_request(calendar_source='google_calendar'), uid='owner')
    assert raised.value.status_code == 422


def test_reconcile_only_touches_the_future_and_caps_the_window(monkeypatch):
    calls = []

    def mark(uid, source, start, end, live, now):
        calls.append((uid, source, start, end, live, now))
        return 2

    monkeypatch.setattr(calendar_db, 'mark_device_meetings_removed', mark)
    result = calendar_router.reconcile_device_calendar_meetings(
        _request(window_end=NOW + timedelta(days=400)), uid='owner'
    )

    assert result.removed == 2
    uid, source, start, end, live, now = calls[0]
    assert (uid, source, live) == ('owner', 'ios_calendar', {'keep'})
    assert start >= now - timedelta(seconds=1)
    assert end <= now + timedelta(days=31)


def test_reconcile_with_a_past_window_does_nothing(monkeypatch):
    monkeypatch.setattr(calendar_db, 'mark_device_meetings_removed', lambda *a: pytest.fail('no read expected'))
    result = calendar_router.reconcile_device_calendar_meetings(
        _request(window_start=NOW - timedelta(days=3), window_end=NOW - timedelta(days=2)), uid='owner'
    )
    assert result.removed == 0


class _Doc:
    def __init__(self, doc_id, data):
        self.id = doc_id
        self._data = data
        self.reference = SimpleNamespace(id=doc_id)

    def to_dict(self):
        return dict(self._data)


class _Query:
    def __init__(self, docs):
        self.docs = docs
        self.orders = []
        self.page_size = None

    def where(self, **_kwargs):
        return self

    def order_by(self, field, **_kwargs):
        self.orders.append(field)
        return self

    def limit(self, n):
        self.page_size = n
        return self

    def start_after(self, cursor):
        assert self.orders == ['start_time', '__name__']
        cursor_key = self._key(cursor)
        page = _Query([doc for doc in self.docs if self._key(doc) > cursor_key])
        page.orders = self.orders
        return page.limit(self.page_size)

    @staticmethod
    def _key(doc):
        return doc.to_dict().get('start_time', NOW), doc.id

    def stream(self):
        return iter(sorted(self.docs, key=self._key)[: self.page_size])


class _Batch:
    def __init__(self):
        self.updates = []
        self.committed = False

    def update(self, ref, data):
        self.updates.append((ref.id, data))

    def commit(self):
        self.committed = True


def test_mark_device_meetings_removed_tombstones_only_missing_same_source_rows(monkeypatch):
    docs = [
        _Doc('a', {'calendar_source': 'ios_calendar', 'calendar_event_id': 'keep'}),
        _Doc('b', {'calendar_source': 'ios_calendar', 'calendar_event_id': 'gone'}),
        _Doc('c', {'calendar_source': 'google_calendar', 'calendar_event_id': 'gone-too'}),
        _Doc('d', {'calendar_source': 'ios_calendar', 'calendar_event_id': 'old', 'removed_at': NOW}),
    ]
    batch = _Batch()
    monkeypatch.setattr(calendar_db, '_get_meetings_collection', lambda _uid: _Query(docs))
    monkeypatch.setattr(calendar_db, 'db', SimpleNamespace(batch=lambda: batch))

    marked = calendar_db.mark_device_meetings_removed(
        'owner', 'ios_calendar', NOW, NOW + timedelta(days=14), {'keep'}, NOW
    )

    assert marked == 1
    assert batch.updates == [('b', {'removed_at': NOW})]
    assert batch.committed


def test_reconcile_reaches_removed_events_after_a_full_page_with_the_same_start(monkeypatch):
    docs = [
        _Doc(doc_id, {'calendar_source': 'ios_calendar', 'calendar_event_id': doc_id, 'start_time': NOW})
        for doc_id in ('e', 'd', 'c', 'b', 'a')
    ]
    batches = []

    def create_batch():
        batch = _Batch()
        batches.append(batch)
        return batch

    monkeypatch.setattr(calendar_db, '_get_meetings_collection', lambda _uid: _Query(docs))
    monkeypatch.setattr(calendar_db, 'db', SimpleNamespace(batch=create_batch))

    marked = calendar_db.mark_device_meetings_removed(
        'owner', 'ios_calendar', NOW, NOW + timedelta(days=14), {'a', 'b', 'd'}, NOW, scan_limit=2
    )

    assert marked == 2
    assert [batch.updates for batch in batches if batch.committed] == [
        [('c', {'removed_at': NOW})],
        [('e', {'removed_at': NOW})],
    ]


def test_tombstoned_meetings_are_left_out_of_linking_and_listing(monkeypatch):
    live = {'calendar_event_id': 'live', 'title': 'Standup', 'start_time': NOW, 'duration_minutes': 30}
    gone = {**live, 'calendar_event_id': 'gone', 'title': 'Canceled', 'removed_at': NOW}
    monkeypatch.setattr(
        calendar_db, '_get_meetings_collection', lambda _uid: _Query([_Doc('1', live), _Doc('2', gone)])
    )
    assert [m['title'] for m in calendar_db.get_meetings_in_time_range('owner', NOW, NOW)] == ['Standup']

    monkeypatch.setattr(calendar_db, 'list_meetings', lambda *a, **k: [live, gone])
    assert [m.title for m in calendar_router.list_calendar_meetings(uid='owner')] == ['Standup']


def test_upsert_clears_a_tombstone(monkeypatch):
    stored = {}
    monkeypatch.setattr(calendar_db, 'get_meeting_id_by_calendar_event', lambda *a: 'm-1')
    monkeypatch.setattr(calendar_db, 'update_meeting', lambda uid, mid, data: stored.update(data) or True)
    request = calendar_router.StoreMeetingRequest(
        calendar_event_id='e-1',
        calendar_source='ios_calendar',
        title='Dinner',
        start_time=NOW + timedelta(days=1),
        end_time=NOW + timedelta(days=1, hours=1),
    )
    calendar_router.store_calendar_meeting(request, uid='owner')
    assert 'removed_at' in stored and stored['removed_at'] is None
