"""_add_sample_transaction pads/aligns speech_sample_transcripts.

database.users binds ``db`` at import (``from ._client import db``) and pulls the
``google.cloud.firestore_v1`` chain at top level, so the fake ``database._client``
must be active before the module is exec'd. This is the sanctioned Tier-2 "fake
must precede import" case: see backend/docs/test_isolation.md and
testing.import_isolation.load_module_fresh.
"""

import os
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import MagicMock

import pytest
from google.api_core import retry as api_retry

from testing.import_isolation import load_module_fresh, stub_import_gaps, stub_modules

_BACKEND = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def users_db():
    """Load a fresh database.users against stubbed database._client + firestore chain."""
    # Resolve the import-pure codec before this fixture closes SDK package paths.
    from database import transcript_pointer

    client_stub = ModuleType("database._client")
    client_stub.db = MagicMock(name="db")
    client_stub.delete_collection_recursive = MagicMock(name="delete_collection_recursive")
    client_stub.document_id_from_seed = MagicMock(name="document_id_from_seed")
    client_stub.get_firestore_client = MagicMock(name="get_firestore_client", return_value=client_stub.db)
    client_stub.get_customer_firestore_client = MagicMock(
        name="get_customer_firestore_client", return_value=client_stub.db
    )
    client_stub.get_data_plane_firestore_client = MagicMock(
        name="get_data_plane_firestore_client", return_value=client_stub.db
    )
    client_stub.data_plane_db = client_stub.db
    client_stub.run_transactional = MagicMock()
    client_stub.is_expired_transaction_error = lambda error: False

    firestore_stub = ModuleType("google.cloud.firestore")
    google_pkg = ModuleType("google")
    google_pkg.__path__ = []  # type: ignore[attr-defined]
    google_cloud_pkg = ModuleType("google.cloud")
    google_cloud_pkg.__path__ = []  # type: ignore[attr-defined]

    google_exceptions_stub = ModuleType("google.cloud.exceptions")

    class NotFound(Exception):
        pass

    google_exceptions_stub.NotFound = NotFound

    firestore_stub.transactional = lambda func: func
    firestore_stub.DELETE_FIELD = object()
    firestore_stub.Increment = MagicMock()

    fv1_stub = ModuleType("google.cloud.firestore_v1")
    fv1_stub.FieldFilter = MagicMock()
    fv1_stub.transactional = lambda func: func
    client_stub.transactional = fv1_stub.transactional

    fakes = {
        "database.transcript_pointer": transcript_pointer,
        "database._client": client_stub,
        "google": google_pkg,
        "google.api_core.retry": api_retry,
        "google.cloud": google_cloud_pkg,
        "google.cloud.firestore": firestore_stub,
        "google.cloud.exceptions": google_exceptions_stub,
        "google.cloud.firestore_v1": fv1_stub,
        "stripe": MagicMock(),
        "firebase_admin": MagicMock(),
        "firebase_admin.auth": MagicMock(),
    }
    users_path = os.path.join(str(_BACKEND), "database", "users.py")
    # Name every import the hand-built stubs above stop serving, instead of an ImportError at setup.
    assert stub_import_gaps("database.users", users_path, fakes) == []
    with stub_modules(fakes):
        module = load_module_fresh("database.users", users_path)
        yield module


class _FakeSnapshot:
    def __init__(self, data, exists=True):
        self._data = data
        self.exists = exists

    def to_dict(self):
        return self._data


class _FakePersonRef:
    def __init__(self, data, exists=True):
        self._data = data
        self._exists = exists
        self.parent = SimpleNamespace(parent=MagicMock())

    def get(self, transaction=None):
        return _FakeSnapshot(self._data, exists=self._exists)


class _FakeTransaction:
    def __init__(self):
        self.updated_ref = None
        self.updated_data = None
        self._read_only = False
        self._max_attempts = 1
        self._id = None
        self.committed = False
        self.rolled_back = False

    def update(self, person_ref, update_data):
        self.updated_ref = person_ref
        self.updated_data = update_data

    def set(self, person_ref, update_data, merge=False):
        if set(update_data) == {'generation'}:
            self.generation_ref = person_ref
            self.generation_data = update_data
        else:
            self.updated_ref = person_ref
            self.updated_data = update_data
            self.merge = merge

    def _clean_up(self):
        self._id = None

    def _begin(self, retry_id=None):
        self._id = retry_id or "txn-1"

    def _commit(self):
        self.committed = True

    def _rollback(self):
        self.rolled_back = True


def test_add_sample_transaction_pads_transcripts_for_v1_samples(users_db):
    person_data = {
        "speech_samples": ["sample-a.wav", "sample-b.wav"],
        "speech_sample_transcripts": [],
    }
    person_ref = _FakePersonRef(person_data)
    transaction = _FakeTransaction()

    result = users_db.add_sample_transaction(
        transaction,
        person_ref,
        "sample-c.wav",
        transcript="we ride at dawn",
        max_samples=5,
    )

    assert result is True
    assert transaction.updated_data["speech_samples"] == [
        "sample-a.wav",
        "sample-b.wav",
        "sample-c.wav",
    ]
    assert transaction.updated_data["speech_sample_transcripts"] == [
        "",
        "",
        "we ride at dawn",
    ]
    assert transaction.updated_data["speech_samples_version"] == 3
    assert "updated_at" in transaction.updated_data


def test_add_sample_transaction_already_aligned_transcripts(users_db):
    person_data = {
        "speech_samples": ["sample-a.wav", "sample-b.wav"],
        "speech_sample_transcripts": ["first", "second"],
    }
    person_ref = _FakePersonRef(person_data)
    transaction = _FakeTransaction()

    result = users_db.add_sample_transaction(
        transaction,
        person_ref,
        "sample-c.wav",
        transcript="third",
        max_samples=5,
    )

    assert result is True
    assert transaction.updated_data["speech_samples"] == [
        "sample-a.wav",
        "sample-b.wav",
        "sample-c.wav",
    ]
    assert transaction.updated_data["speech_sample_transcripts"] == [
        "first",
        "second",
        "third",
    ]
    assert transaction.updated_data["speech_samples_version"] == 3


def test_byok_activation_replaces_existing_provider_fingerprints(users_db, monkeypatch):
    monkeypatch.setattr(users_db, 'require_active_account', lambda *_: None)
    user_ref = _FakePersonRef(
        {'byok': {'fingerprints': {'openai': 'openai-fingerprint', 'gemini': 'gemini-fingerprint'}}}
    )
    user_ref.id = 'u'
    transaction = _FakeTransaction()

    users_db._set_byok_active_transaction(transaction, object(), user_ref, {'openrouter': 'openrouter-fingerprint'})

    assert transaction.updated_ref is user_ref
    assert transaction.merge is True
    fingerprints = transaction.updated_data['byok']['fingerprints']
    assert fingerprints['openrouter'] == 'openrouter-fingerprint'
    assert fingerprints['openai'] is users_db.firestore.DELETE_FIELD
    assert fingerprints['gemini'] is users_db.firestore.DELETE_FIELD
    assert set(fingerprints) == {'openrouter', 'openai', 'gemini'}
    assert transaction.updated_data['byok']['active'] is True


def test_add_sample_transaction_max_samples_reached(users_db):
    person_data = {
        "speech_samples": ["a.wav", "b.wav"],
        "speech_sample_transcripts": ["a", "b"],
    }
    person_ref = _FakePersonRef(person_data)
    transaction = _FakeTransaction()

    result = users_db.add_sample_transaction(
        transaction,
        person_ref,
        "c.wav",
        transcript="c",
        max_samples=2,
    )

    assert result is False
    assert transaction.updated_data is None


def test_add_sample_transaction_person_not_found(users_db):
    person_ref = _FakePersonRef({}, exists=False)
    transaction = _FakeTransaction()

    result = users_db.add_sample_transaction(
        transaction,
        person_ref,
        "sample-x.wav",
        transcript="ghost",
        max_samples=5,
    )

    assert result is False
    assert transaction.updated_data is None
