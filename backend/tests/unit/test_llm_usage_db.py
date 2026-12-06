"""
Unit tests for LLM usage database operations.
"""

import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import ModuleType
from unittest.mock import MagicMock, patch

import pytest

from testing.import_isolation import AutoMockModule, load_module_fresh, stub_modules

_BACKEND = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module", autouse=True)
def _llm_usage_module():
    google_pkg = ModuleType("google")
    google_pkg.__path__ = []  # type: ignore[attr-defined]
    google_cloud_pkg = ModuleType("google.cloud")
    google_cloud_pkg.__path__ = []  # type: ignore[attr-defined]
    firestore_stub = ModuleType("google.cloud.firestore")
    firestore_stub.Increment = lambda value: value
    firestore_stub.transactional = lambda fn: fn
    client_stub = AutoMockModule("database._client")
    client_stub.db = MagicMock()

    with stub_modules(
        {
            "google": google_pkg,
            "google.cloud": google_cloud_pkg,
            "google.cloud.firestore": firestore_stub,
            "database._client": client_stub,
        }
    ):
        module = load_module_fresh(
            "database.llm_usage",
            os.path.join(str(_BACKEND), "database", "llm_usage.py"),
        )
        globals()["llm_usage"] = module
        yield module


class _FakeDocSnapshot:
    def __init__(self, data, exists=True):
        self._data = data
        self.exists = exists

    def to_dict(self):
        return self._data


class _FakeDocRef:
    def __init__(self):
        self.set_calls = []

    def set(self, data, merge=False):
        self.set_calls.append({"data": data, "merge": merge})

    def get(self):
        return _FakeDocSnapshot({}, exists=False)


class _FakeCollection:
    def __init__(self, doc_ref=None):
        self._doc_ref = doc_ref or _FakeDocRef()

    def document(self, doc_id):
        return self._doc_ref

    def where(self, *args, **kwargs):
        return self


class _FakeUserRef:
    def __init__(self, collection, subscription_plan=None):
        self._collection = collection
        self._subscription_plan = subscription_plan

    def collection(self, name):
        return self._collection

    def get(self, *_args):
        if self._subscription_plan is None:
            return _FakeDocSnapshot({}, exists=False)
        return _FakeDocSnapshot({'subscription': {'plan': self._subscription_plan}})


def test_record_llm_usage_sanitizes_model_with_dots():
    """Test that model names with dots are sanitized."""
    doc_ref = _FakeDocRef()
    collection = _FakeCollection(doc_ref)
    user_ref = _FakeUserRef(collection)

    # Patch the db used by llm_usage module
    with patch.object(llm_usage, 'db') as patched_db:
        patched_db.collection.return_value.document.return_value = user_ref

        llm_usage.record_llm_usage(
            uid="test-user",
            feature="chat",
            model="gpt-4.1-mini",
            input_tokens=100,
            output_tokens=50,
        )

    assert len(doc_ref.set_calls) == 1
    call = doc_ref.set_calls[0]
    assert call["merge"] is True
    # Check that '.' is replaced with '_'
    # Asserted on the STORED SHAPE, not on a dotted key in the payload. These assertions used to read
    # `"chat.gpt-4_1-mini.input_tokens" in call["data"]`, which is why the nesting defect was invisible:
    # the payload was exactly right and Firestore stored it as one field whose NAME contained dots,
    # because a dot is a field path in update() and a literal character in set().
    assert set(call["data"]["chat"]["gpt-4_1-mini"]) >= {"input_tokens", "output_tokens"}


def test_notes_usage_merge_can_use_the_plan_already_read_by_settlement():
    now = datetime(2026, 12, 3, 23, 30, tzinfo=timezone(timedelta(hours=-5)))
    with patch.object(llm_usage, 'db') as db:
        data = llm_usage.build_llm_usage_update(
            'conv_structure', 'omi:auto:conv-structure', 90, 12, now=now, plan_id=None
        )
        assert db.mock_calls == []

    model = 'omi:auto:conv-structure'
    tokens = {'input_tokens': 90, 'output_tokens': 12, 'call_count': 1}
    assert data == {
        'date': '2026-12-04',
        'last_updated': now.astimezone(timezone.utc),
        'conv_structure': {model: tokens},
        'plan_usage': {
            '_unattributed': {
                'conv_structure': {model: tokens},
                '_metadata': {
                    'cost_status_counts': {'missing': 1},
                    'cost_exclusions': {'provider_cost_not_recorded': 1},
                    'last_cost_status': 'missing',
                },
            },
        },
    }


def test_bucket_attribution_maps_legacy_pro_and_omits_unmeasured_cost():
    doc_ref = _FakeDocRef()
    collection = _FakeCollection(doc_ref)
    user_ref = _FakeUserRef(collection, subscription_plan='pro')

    with patch.object(llm_usage, 'db') as patched_db:
        patched_db.collection.return_value.document.return_value = user_ref
        llm_usage.record_llm_usage_bucket('user', input_tokens=10, output_tokens=5)

    data = doc_ref.set_calls[0]['data']
    assert 'cost_usd' not in data.get('desktop_chat', {})
    assert 'cost_usd' not in data.get('desktop_chat_omi', {})
    architect = data['plan_usage']['architect']
    assert architect['desktop_chat']['input_tokens'] == 10
    assert architect['desktop_chat']['output_tokens'] == 5
    assert architect['_metadata']['cost_status_counts']['missing'] == 1


def test_bucket_complete_cost_is_joinable_to_catalog_plan():
    doc_ref = _FakeDocRef()
    collection = _FakeCollection(doc_ref)
    user_ref = _FakeUserRef(collection, subscription_plan='operator')

    with patch.object(llm_usage, 'db') as patched_db:
        patched_db.collection.return_value.document.return_value = user_ref
        llm_usage.record_llm_usage_bucket(
            'user',
            input_tokens=10,
            output_tokens=5,
            cost_usd=0.25,
            cost_status='complete',
        )

    data = doc_ref.set_calls[0]['data']
    assert data['desktop_chat']['cost_usd'] == 0.25
    operator = data['plan_usage']['operator']
    assert operator['desktop_chat']['cost_usd'] == 0.25
    assert operator['_metadata']['cost_status_counts']['complete'] == 1


def test_record_llm_usage_sanitizes_model_with_slash():
    """Test that model names with slashes are sanitized (e.g., google/gemini-flash-1.5-8b)."""
    doc_ref = _FakeDocRef()
    collection = _FakeCollection(doc_ref)
    user_ref = _FakeUserRef(collection)

    with patch.object(llm_usage, 'db') as patched_db:
        patched_db.collection.return_value.document.return_value = user_ref

        llm_usage.record_llm_usage(
            uid="test-user",
            feature="chat",
            model="google/gemini-flash-1.5-8b",
            input_tokens=200,
            output_tokens=100,
        )

    assert len(doc_ref.set_calls) == 1
    call = doc_ref.set_calls[0]
    assert call["merge"] is True
    # Check that both '/' and '.' are replaced with '_'
    assert set(call["data"]["chat"]["google_gemini-flash-1_5-8b"]) >= {"input_tokens", "output_tokens"}


def test_record_llm_usage_skips_zero_tokens():
    """Test that zero token usage is not recorded."""
    doc_ref = _FakeDocRef()

    with patch.object(llm_usage, 'db') as patched_db:
        llm_usage.record_llm_usage(
            uid="test-user",
            feature="chat",
            model="gpt-4.1-mini",
            input_tokens=0,
            output_tokens=0,
        )

    assert len(doc_ref.set_calls) == 0


def test_get_daily_usage_returns_empty_when_not_exists():
    """Test that get_daily_usage returns empty dict when no data exists."""
    mock_doc = _FakeDocSnapshot({}, exists=False)
    doc_ref = MagicMock()
    doc_ref.get.return_value = mock_doc

    with patch.object(llm_usage, 'db') as patched_db:
        patched_db.collection.return_value.document.return_value.collection.return_value.document.return_value = doc_ref

        result = llm_usage.get_daily_usage("test-user")

    assert result == {}


def test_get_daily_usage_returns_data_when_exists():
    """Test that get_daily_usage returns data when it exists."""
    expected_data = {
        "chat": {"gpt-4_1-mini": {"input_tokens": 100, "output_tokens": 50}},
        "last_updated": "2026-01-27T00:00:00Z",
    }
    mock_doc = _FakeDocSnapshot(expected_data, exists=True)
    doc_ref = MagicMock()
    doc_ref.get.return_value = mock_doc

    with patch.object(llm_usage, 'db') as patched_db:
        patched_db.collection.return_value.document.return_value.collection.return_value.document.return_value = doc_ref

        result = llm_usage.get_daily_usage("test-user")

    assert result == expected_data


def test_get_top_features_returns_sorted_list():
    """Test that get_top_features returns features sorted by total tokens."""
    mock_docs = [
        _FakeDocSnapshot(
            {
                "chat": {"gpt-4": {"input_tokens": 100, "output_tokens": 50, "call_count": 5}},
                "rag": {"gpt-4": {"input_tokens": 500, "output_tokens": 200, "call_count": 10}},
                "last_updated": "2026-01-27T00:00:00Z",
                "date": "2026-01-27",
            }
        )
    ]

    with patch.object(llm_usage, 'db') as patched_db:
        patched_db.collection.return_value.document.return_value.collection.return_value.where.return_value.stream.return_value = iter(
            mock_docs
        )

        result = llm_usage.get_top_features("test-user", days=30, limit=2)

    assert len(result) == 2
    # RAG should be first (700 total tokens vs 150)
    assert result[0]["feature"] == "rag"
    assert result[0]["total_tokens"] == 700
    assert result[1]["feature"] == "chat"
    assert result[1]["total_tokens"] == 150


def test_record_llm_usage_sanitizes_all_special_chars():
    """Test that all Firestore-disallowed characters are sanitized: . / ~ * [ ] `."""
    doc_ref = _FakeDocRef()
    collection = _FakeCollection(doc_ref)
    user_ref = _FakeUserRef(collection)

    with patch.object(llm_usage, 'db') as patched_db:
        patched_db.collection.return_value.document.return_value = user_ref

        llm_usage.record_llm_usage(
            uid="test-user",
            feature="chat",
            model="foo/bar~baz*qux[quux]corge`grault.garply",
            input_tokens=10,
            output_tokens=5,
        )

    assert len(doc_ref.set_calls) == 1
    call = doc_ref.set_calls[0]
    # All special chars should be replaced with '_'
    assert "input_tokens" in call["data"]["chat"]["foo_bar_baz_qux_quux_corge_grault_garply"]


def test_record_llm_usage_nonzero_input_only():
    """Test that usage is recorded when only input tokens are non-zero."""
    doc_ref = _FakeDocRef()
    collection = _FakeCollection(doc_ref)
    user_ref = _FakeUserRef(collection)

    with patch.object(llm_usage, 'db') as patched_db:
        patched_db.collection.return_value.document.return_value = user_ref

        llm_usage.record_llm_usage(
            uid="test-user",
            feature="rag",
            model="gpt-4",
            input_tokens=100,
            output_tokens=0,
        )

    assert len(doc_ref.set_calls) == 1


def test_record_llm_usage_nonzero_output_only():
    """Test that usage is recorded when only output tokens are non-zero."""
    doc_ref = _FakeDocRef()
    collection = _FakeCollection(doc_ref)
    user_ref = _FakeUserRef(collection)

    with patch.object(llm_usage, 'db') as patched_db:
        patched_db.collection.return_value.document.return_value = user_ref

        llm_usage.record_llm_usage(
            uid="test-user",
            feature="rag",
            model="gpt-4",
            input_tokens=0,
            output_tokens=50,
        )

    assert len(doc_ref.set_calls) == 1


def test_get_top_features_limit_boundary_exact():
    """Test get_top_features with limit=1 returns exactly one feature."""
    mock_docs = [
        _FakeDocSnapshot(
            {
                "chat": {"gpt-4": {"input_tokens": 100, "output_tokens": 50, "call_count": 5}},
                "rag": {"gpt-4": {"input_tokens": 500, "output_tokens": 200, "call_count": 10}},
                "date": "2026-01-27",
            }
        )
    ]

    with patch.object(llm_usage, 'db') as patched_db:
        patched_db.collection.return_value.document.return_value.collection.return_value.where.return_value.stream.return_value = iter(
            mock_docs
        )

        result = llm_usage.get_top_features("test-user", days=30, limit=1)

    assert len(result) == 1
    assert result[0]["feature"] == "rag"


def test_get_top_features_limit_exceeds_available():
    """Test get_top_features when limit > number of features returns all features."""
    mock_docs = [
        _FakeDocSnapshot(
            {
                "chat": {"gpt-4": {"input_tokens": 100, "output_tokens": 50, "call_count": 5}},
                "date": "2026-01-27",
            }
        )
    ]

    with patch.object(llm_usage, 'db') as patched_db:
        patched_db.collection.return_value.document.return_value.collection.return_value.where.return_value.stream.return_value = iter(
            mock_docs
        )

        result = llm_usage.get_top_features("test-user", days=30, limit=10)

    assert len(result) == 1
    assert result[0]["feature"] == "chat"


def test_get_top_features_no_data_returns_empty():
    """Test get_top_features returns empty list when no usage data exists."""
    with patch.object(llm_usage, 'db') as patched_db:
        patched_db.collection.return_value.document.return_value.collection.return_value.where.return_value.stream.return_value = iter(
            []
        )

        result = llm_usage.get_top_features("test-user", days=30, limit=3)

    assert result == []


def test_get_usage_summary_aggregates_multiple_days():
    """Test that get_usage_summary aggregates data across multiple days."""
    mock_docs = [
        _FakeDocSnapshot(
            {
                "chat": {"gpt-4": {"input_tokens": 100, "output_tokens": 50, "call_count": 5}},
                "date": "2026-01-26",
            }
        ),
        _FakeDocSnapshot(
            {
                "chat": {"gpt-4": {"input_tokens": 200, "output_tokens": 100, "call_count": 10}},
                "date": "2026-01-27",
            }
        ),
    ]

    with patch.object(llm_usage, 'db') as patched_db:
        patched_db.collection.return_value.document.return_value.collection.return_value.where.return_value.stream.return_value = iter(
            mock_docs
        )

        result = llm_usage.get_usage_summary("test-user", days=30)

    assert "chat" in result
    assert result["chat"]["input_tokens"] == 300
    assert result["chat"]["output_tokens"] == 150
    assert result["chat"]["call_count"] == 15


def test_get_usage_summary_aggregates_multiple_models():
    """Test that get_usage_summary aggregates usage from different models within same feature."""
    mock_docs = [
        _FakeDocSnapshot(
            {
                "chat": {
                    "gpt-4": {"input_tokens": 100, "output_tokens": 50, "call_count": 5},
                    "gpt-3_5": {"input_tokens": 200, "output_tokens": 80, "call_count": 20},
                },
                "date": "2026-01-27",
            }
        ),
    ]

    with patch.object(llm_usage, 'db') as patched_db:
        patched_db.collection.return_value.document.return_value.collection.return_value.where.return_value.stream.return_value = iter(
            mock_docs
        )

        result = llm_usage.get_usage_summary("test-user", days=30)

    assert result["chat"]["input_tokens"] == 300
    assert result["chat"]["output_tokens"] == 130
    assert result["chat"]["call_count"] == 25


def test_get_usage_summary_skips_date_field():
    """Test that get_usage_summary does not include 'date' as a feature."""
    mock_docs = [
        _FakeDocSnapshot(
            {
                "chat": {"gpt-4": {"input_tokens": 100, "output_tokens": 50, "call_count": 5}},
                "date": "2026-01-27",
                "last_updated": "2026-01-27T12:00:00Z",
            }
        ),
    ]

    with patch.object(llm_usage, 'db') as patched_db:
        patched_db.collection.return_value.document.return_value.collection.return_value.where.return_value.stream.return_value = iter(
            mock_docs
        )

        result = llm_usage.get_usage_summary("test-user", days=30)

    assert "date" not in result
    assert "last_updated" not in result
    assert "chat" in result


def test_get_global_top_features_aggregates_across_users():
    """Test that get_global_top_features aggregates usage across all users."""
    mock_docs = [
        _FakeDocSnapshot(
            {
                "chat": {"gpt-4": {"input_tokens": 100, "output_tokens": 50, "call_count": 5}},
                "date": "2026-01-27",
            }
        ),
        _FakeDocSnapshot(
            {
                "chat": {"gpt-4": {"input_tokens": 200, "output_tokens": 100, "call_count": 10}},
                "rag": {"gpt-4": {"input_tokens": 50, "output_tokens": 25, "call_count": 2}},
                "date": "2026-01-27",
            }
        ),
    ]

    with patch.object(llm_usage, 'db') as patched_db:
        patched_db.collection_group.return_value.where.return_value.stream.return_value = iter(mock_docs)

        result = llm_usage.get_global_top_features(days=30, limit=3)

    assert len(result) == 2
    # Chat should be first (450 total vs 75)
    assert result[0]["feature"] == "chat"
    assert result[0]["total_tokens"] == 450
    assert result[1]["feature"] == "rag"
    assert result[1]["total_tokens"] == 75


def test_get_global_top_features_respects_limit():
    """Test that get_global_top_features respects the limit parameter."""
    mock_docs = [
        _FakeDocSnapshot(
            {
                "chat": {"gpt-4": {"input_tokens": 300, "output_tokens": 100, "call_count": 10}},
                "rag": {"gpt-4": {"input_tokens": 200, "output_tokens": 50, "call_count": 5}},
                "notifications": {"gpt-4": {"input_tokens": 100, "output_tokens": 20, "call_count": 2}},
                "date": "2026-01-27",
            }
        ),
    ]

    with patch.object(llm_usage, 'db') as patched_db:
        patched_db.collection_group.return_value.where.return_value.stream.return_value = iter(mock_docs)

        result = llm_usage.get_global_top_features(days=30, limit=2)

    assert len(result) == 2
    assert result[0]["feature"] == "chat"
    assert result[1]["feature"] == "rag"
