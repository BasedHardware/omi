"""scripts/backfill_mcp_key_full_access.py: no write without a bounded, count-confirmed apply."""

import sys
from types import SimpleNamespace

import pytest

import scripts.backfill_mcp_key_full_access as script


class _Keys:
    def __init__(self, docs, limit=None):
        self._docs = docs
        self._limit = limit

    def select(self, _fields):
        return self

    def limit(self, limit):
        return _Keys(self._docs, limit)

    def stream(self):
        return self._docs[: self._limit]


@pytest.fixture
def writes(monkeypatch):
    written = []
    docs = [SimpleNamespace(id=key_id, reference=key_id, to_dict=lambda: {'user_id': 'u'}) for key_id in ('k1', 'k2')]
    db = SimpleNamespace(collection=lambda _name: _Keys(docs))
    monkeypatch.setattr(script, 'get_firestore_client', lambda: db)
    monkeypatch.setattr(script, '_read_key_grant', lambda *_: None)
    monkeypatch.setattr(script, '_write_full_access', lambda _db, _uid, _ref, key_id, *_: written.append(key_id))
    return written


def _run(monkeypatch, *argv):
    monkeypatch.setattr(sys, 'argv', ['backfill', *argv])
    script.main()


@pytest.mark.parametrize(
    'argv',
    [
        ['--apply'],
        ['--apply', '--limit', '1'],
        ['--apply', '--limit', '1', '--confirm-count', '2'],
        ['--apply', '--limit', '101', '--confirm-count', '2'],
        ['--apply', '--confirm-count', '2'],
    ],
)
def test_unconfirmed_apply_exits_2_without_writing(monkeypatch, writes, argv):
    with pytest.raises(SystemExit) as exit_info:
        _run(monkeypatch, *argv)
    assert exit_info.value.code == 2
    assert writes == []


def test_confirmed_apply_writes_the_counted_keys(monkeypatch, writes):
    _run(monkeypatch, '--apply', '--limit', '1', '--confirm-count', '1')
    assert writes == ['k1']
