"""scripts/migrate_chat_usage.py: the shortfall is stored once and the quota reader sees it."""

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

import scripts.migrate_chat_usage as script
from database import _client, user_usage

NOW = datetime(2026, 6, 23, tzinfo=timezone.utc)
DAY = '2026-06-23'


class _Usage:
    def __init__(self, docs):
        self.docs = docs

    def document(self, doc_id):
        return SimpleNamespace(
            id=doc_id,
            get=lambda transaction=None: SimpleNamespace(
                exists=doc_id in self.docs, to_dict=lambda: dict(self.docs.get(doc_id, {}))
            ),
        )

    def where(self, filter):
        return self

    def stream(self):
        return [SimpleNamespace(id=doc_id, to_dict=lambda d=data: dict(d)) for doc_id, data in self.docs.items()]


class _Db:
    def __init__(self, docs):
        self.usage = _Usage(docs)

    def collection(self, _name):
        return self

    def document(self, _uid):
        return SimpleNamespace(collection=lambda _name: self.usage)


def _install(monkeypatch, docs):
    db = _Db(docs)
    transaction = SimpleNamespace(set=lambda ref, data, merge: docs.setdefault(ref.id, {}).update(data))
    monkeypatch.setattr(script, 'db', db)
    monkeypatch.setattr(user_usage, 'db', db)
    monkeypatch.setattr(script, '_count_user_messages_this_month', lambda *_: 5)
    monkeypatch.setattr(script, 'run_transactional', lambda _client, body, *args: body.to_wrap(transaction, *args))


def test_apply_stores_the_shortfall_once_beside_quota_questions(monkeypatch):
    docs = {DAY: {'backend_chat': {'quota_questions': 2}}}
    _install(monkeypatch, docs)

    first = script._process_user('u', NOW, NOW, NOW, apply=True)
    assert first['status'] == 'migrated'
    assert docs[DAY]['chat.migrated.call_count'] == 3
    assert user_usage.get_monthly_chat_usage('u', now=NOW)['questions'] == 5

    second = script._process_user('u', NOW, NOW, NOW, apply=True)
    assert second['status'] == 'ok'
    assert docs[DAY]['chat.migrated.call_count'] == 3


def test_a_stale_outer_read_does_not_add_twice(monkeypatch):
    docs = {DAY: {'backend_chat': {'quota_questions': 2}, 'chat.migrated.call_count': 3}}
    _install(monkeypatch, docs)

    assert script._add_shortfall.to_wrap(None, _Usage(docs).document(DAY), 'u', 5, NOW, DAY) is False
    assert docs[DAY]['chat.migrated.call_count'] == 3


@pytest.mark.parametrize(
    'doc',
    [
        {'chat.migrated.call_count': 3},
        {'chat': {'migrated': {'call_count': 3}}},
        {'chat.migrated.call_count': 3, 'chat': {'migrated': {'call_count': 3}}},
    ],
)
@pytest.mark.parametrize('quota', [{}, {'backend_chat': {'quota_questions': 2}}])
def test_getter_counts_migrated_once(monkeypatch, doc, quota):
    _install(monkeypatch, {DAY: {**doc, **quota}})
    assert user_usage.get_monthly_chat_usage('u', now=NOW)['questions'] == 3 + (2 if quota else 0)


def test_each_transaction_call_gets_its_own_sdk_wrapper(monkeypatch):
    wrappers = []

    def factory(body):
        wrappers.append(body)
        return lambda transaction, *args: None

    monkeypatch.setattr(_client.firestore, 'transactional', factory)
    for _ in range(2):
        script._add_shortfall(None, None, 'u', 5, NOW, DAY)
    assert len(wrappers) == 2
