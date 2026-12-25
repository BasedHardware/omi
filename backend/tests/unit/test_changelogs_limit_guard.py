"""Changelog limits are clamped at the data layer: `changelogs[:limit]` with a negative limit
would return all but the last entry under a "maximum number" contract.

apid serves ``GET /v1/announcements/changelogs``; this covers the Python data function.
"""

from types import SimpleNamespace

import database.announcements as ann_db


class _Query:
    def __init__(self, docs):
        self._docs = docs

    def where(self, **kwargs):
        return self

    def stream(self):
        return iter(self._docs)


class _Collection:
    def __init__(self, docs):
        self._docs = docs

    def where(self, **kwargs):
        return _Query(self._docs)


class _DB:
    def __init__(self, docs):
        self._docs = docs

    def collection(self, name):
        return _Collection(self._docs)


def test_negative_limit_is_clamped_at_the_data_layer(monkeypatch):
    docs = [
        SimpleNamespace(to_dict=lambda v=v: {'type': 'changelog', 'active': True, 'app_version': v})
        for v in ('1.0.0', '1.1.0', '1.2.0')
    ]
    monkeypatch.setattr(ann_db, 'db', _DB(docs))

    assert ann_db.get_recent_changelogs(limit=-1) == []
    assert len(ann_db.get_recent_changelogs(limit=2)) == 2
