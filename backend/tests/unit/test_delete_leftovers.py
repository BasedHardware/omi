"""The daily count of deleted conversations whose row is still stored."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import fakeredis

from database import delete_leftovers


class _Rows:
    """Deletion records of the counted day and the rows they name."""

    def __init__(self, markers, rows):
        self.markers, self.rows, self.filters = markers, rows, []

    def collection_group(self, name):
        assert name == 'deleted_conversations'
        return self

    def where(self, *, filter):
        self.filters.append((filter.op_string, filter.value))
        return self

    def order_by(self, *args):
        return self

    select = limit = order_by

    def stream(self, timeout):
        for key, fields in self.markers.items():
            owner = SimpleNamespace(collection=lambda name: SimpleNamespace(document=lambda cid: cid))
            reference = SimpleNamespace(parent=SimpleNamespace(parent=owner))
            yield SimpleNamespace(id=key, reference=reference, to_dict=lambda fields=fields: fields)

    def get_all(self, refs, field_paths):
        for ref in refs:
            row = self.rows.get(ref)
            yield SimpleNamespace(exists=row is not None, to_dict=lambda row=row: row)


def test_the_daily_count_names_only_what_should_be_gone():
    markers = {key: {} for key in ('gone', 'visible', 'hidden', 'recording', 'merged')}
    markers['held'] = {'legal_hold_deferred': True}
    store = _Rows(
        markers,
        {
            'visible': {},
            'hidden': {'deleted': True},
            'recording': {'recording': True},
            'merged': {'sync_merged_into': 'x'},
            'held': {'deleted': True},
        },
    )
    now = datetime(2026, 12, 25, 12, tzinfo=timezone.utc)
    assert delete_leftovers.count_leftovers(now=now, firestore_client=store) == {
        'checked': 6,
        'visible': 1,
        'hidden': 1,
    }
    assert store.filters == [('>=', now - timedelta(hours=26)), ('<', now - timedelta(hours=2))]


def test_one_count_a_day_for_all_processes(monkeypatch):
    redis, calls = fakeredis.FakeRedis(), []

    def count():
        calls.append(1)
        return {'checked': 9, 'visible': 2, 'hidden': 1}

    monkeypatch.setattr(delete_leftovers, '_redis_client', lambda: redis)
    monkeypatch.setattr(delete_leftovers, 'count_leftovers', count)
    for _process in range(3):
        monkeypatch.setattr(delete_leftovers, '_last_refresh', -1e9)
        delete_leftovers.publish_delete_leftovers()
    assert calls == [1]
    assert json.loads(redis.get(delete_leftovers._RESULT_KEY))['visible'] == 2
    assert delete_leftovers.LEFTOVERS.labels('visible')._value.get() == 2
