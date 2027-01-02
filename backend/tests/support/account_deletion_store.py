"""Test ownership: an in-memory Firestore for the account-gated writers.

It keeps the strict read-before-write order and adds what those writers need: a merge on any path, plain
document updates, a collection stream, and a deletion marker that cannot be read.
"""

from contextlib import nullcontext
from copy import deepcopy
from unittest.mock import MagicMock

import pytest
from google.api_core.exceptions import AlreadyExists, ServiceUnavailable

from database import (
    batch_pipeline_purge,
    chat,
    daily_summaries,
    device_pairing_state,
    notifications,
    shopify_prepaid_grants,
    users,
    x_posts,
)
from tests.unit.fixtures import strict_firestore_transaction as strict
from utils import x_connector


class _Transaction(strict.StrictFirestoreTransaction):
    """The strict read-before-write order, with a flat merge on any path."""

    def create(self, ref, data):
        if ref.path in self._database.rows:
            raise AlreadyExists('document already exists')
        super().create(ref, data)

    def set(self, ref, data, *, merge=False):
        self._assert_reference_belongs(ref)
        self.has_written = True
        self._database.rows[ref.path] = {**(self._database.rows.get(ref.path) or {} if merge else {}), **deepcopy(data)}


class _Document(strict.StrictFirestoreDocument):
    def collection(self, name):
        return _Collection(self._database, (*self.path, name))

    def get(self, transaction=None, *, field_paths=None, **kwargs):
        if self.path[0] == 'account_deletions' and self._database.unreadable:
            raise ServiceUnavailable('marker unreadable')
        return super().get(transaction, **kwargs)

    def update(self, fields):
        self._database.transaction().update(self, fields)


class _Collection(strict.StrictFirestoreCollection):
    def stream(self):
        return [self.document(path[-1]).get() for path in list(self._database.rows) if path[:-1] == self._path]

    def document(self, name):
        return _Document(self._database, (*self._path, name))

    def where(self, *, filter):
        return _Query(self._database, lambda path: path[:-1] == self._path).where(filter=filter)


class _Query:
    def __init__(self, database, in_scope):
        self._database, self._in_scope = database, in_scope

    def where(self, *, filter):
        self._filter = filter
        return self

    def stream(self):
        return [
            MagicMock(id=path[-1], reference=_Document(self._database, path))
            for path, row in list(self._database.rows.items())
            if self._in_scope(path) and row.get(self._filter.field_path) == self._filter.value
        ]


class _Store(strict.StrictFirestore):
    unreadable = projected = False

    def collection(self, name):
        return _Collection(self, (name,))

    def transaction(self, max_attempts=None):
        return _Transaction(self)

    def collection_group(self, name):
        return _Query(self, lambda path: path[-2] == name)

    def written(self, uid):
        """Rows that belong to ``uid``, without the seeded grant and deletion marker."""
        return {
            path: row
            for path, row in self.rows.items()
            if uid in path and path[0] != 'account_deletions' or row.get('claimed_by_uid') == uid
        }


@pytest.fixture
def store(monkeypatch):
    fake = _Store()
    for module in (users, notifications, chat, daily_summaries, x_posts, x_connector):
        monkeypatch.setattr(module, 'db', fake)
    monkeypatch.setattr(users, 'get_firestore_client', lambda: fake)
    monkeypatch.setattr(daily_summaries, 'get_firestore_client', lambda: fake)
    monkeypatch.setattr(users, 'get_data_plane_firestore_client', lambda: fake)
    monkeypatch.setattr(users, 'try_acquire_client_device_write_lock', lambda *_: True)
    monkeypatch.setattr(users, 'try_acquire_user_platform_write_lock', lambda *_: True)
    monkeypatch.setattr(notifications, 'get_memory_cache', MagicMock)
    monkeypatch.setattr(users, 'invalidate', lambda *_: None)
    monkeypatch.setattr(users, 'legacy_projection_enabled', lambda: fake.projected)
    monkeypatch.setattr(users, 'account_authority_writer_enabled', lambda: False)
    monkeypatch.setattr(batch_pipeline_purge, 'purge_batch_owner', lambda *_, **__: None)
    monkeypatch.setattr(device_pairing_state, '_resolve_account_created_at', lambda *_: None)
    monkeypatch.setattr(device_pairing_state, '_has_prior_non_untrusted_conversation', lambda _: False)
    monkeypatch.setattr(shopify_prepaid_grants, 'writing', lambda *_: nullcontext())
    monkeypatch.setattr(shopify_prepaid_grants.go_paid_release, 'owe', lambda *_: None)
    monkeypatch.setattr(x_posts, 'account_deletion_blocks_user_work', lambda _: False)
    return fake
