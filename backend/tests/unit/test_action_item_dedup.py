"""
Tests for find_similar_action_items — the helper that powers semantic dedup
during conversation extraction.

Critical contract: the helper must (a) return [] when Pinecone isn't
configured, (b) filter matches below the threshold, (c) swallow Pinecone
exceptions except an explicit query throttle and return [] (so a Pinecone outage degrades to "no dedup
context" rather than failing the whole conversation pipeline), and
(d) preserve match order from Pinecone (most-similar first).

database.vector_db binds ``embeddings`` at import (``from utils.llm.clients
import embeddings``) and ``from pinecone import Pinecone``, and its
transitive imports pull in database._client -> google.cloud.firestore and
firebase_admin.auth. Those heavy deps must be faked *before* the module is
exec'd. This is the sanctioned Tier-2 "fake must precede import" case: see
backend/docs/test_isolation.md and testing/import_isolation.load_module_fresh.
"""

import os
from contextlib import contextmanager
from pathlib import Path
from types import ModuleType
from unittest.mock import MagicMock

from pinecone import PineconeApiException
import httpx
import pytest


from testing.import_isolation import load_module_fresh, stub_modules

_BACKEND = Path(__file__).resolve().parents[2]


class _FakeFirestoreClient:
    def collection(self, *a, **kw):
        return MagicMock()

    def batch(self):
        return MagicMock()


@pytest.fixture(scope="module")
def vector_db():
    """Load a fresh database.vector_db against stubbed heavy deps.

    Stubs pinecone / firebase_admin / google.cloud.firestore (transitively
    pulled by database._client) and utils.llm.clients (binds ``embeddings``
    eagerly). The module is exec'd fresh inside the stub block so the fakes
    are active at import time. Everything is restored on teardown.
    """
    pinecone_stub = ModuleType("pinecone")
    pinecone_stub.Pinecone = MagicMock
    pinecone_stub.PineconeApiException = PineconeApiException

    firebase_auth_stub = ModuleType("firebase_admin.auth")
    firebase_auth_stub.InvalidIdTokenError = type("InvalidIdTokenError", (Exception,), {})
    firebase_stub = ModuleType("firebase_admin")
    firebase_stub.auth = firebase_auth_stub

    google_pkg = ModuleType("google")
    google_pkg.__path__ = []  # type: ignore[attr-defined]
    google_cloud_pkg = ModuleType("google.cloud")
    google_cloud_pkg.__path__ = []  # type: ignore[attr-defined]
    firestore_stub = ModuleType("google.cloud.firestore")
    firestore_stub.Client = _FakeFirestoreClient
    firestore_stub.ArrayUnion = MagicMock()
    firestore_stub.ArrayRemove = MagicMock()
    firestore_stub.Increment = MagicMock()
    firestore_stub.SERVER_TIMESTAMP = object()
    firestore_stub.DELETE_FIELD = object()
    firestore_stub.FieldFilter = MagicMock()
    firestore_stub.Query = MagicMock()
    google_cloud_pkg.firestore = firestore_stub

    clients_stub = ModuleType("utils.llm.clients")
    clients_stub.embeddings = MagicMock()

    legal_holds_stub = ModuleType("database.legal_holds")

    @contextmanager
    def allow_external_provider_write(uid, *, kind, firestore_client):
        assert uid
        assert kind == "external_data_write"
        yield "writer-token"

    legal_holds_stub.destructive_operation_gate = allow_external_provider_write
    legal_holds_stub.external_write_fence = allow_external_provider_write

    fakes = {
        "pinecone": pinecone_stub,
        "firebase_admin": firebase_stub,
        "firebase_admin.auth": firebase_auth_stub,
        "google": google_pkg,
        "google.cloud": google_cloud_pkg,
        "google.cloud.firestore": firestore_stub,
        "database.legal_holds": legal_holds_stub,
        "utils.llm.clients": clients_stub,
    }
    with stub_modules(fakes):
        module = load_module_fresh(
            "action_item_dedup_vector_db",
            os.path.join(str(_BACKEND), "database", "vector_db.py"),
        )
        yield module


def _setup_mocks(
    monkeypatch,
    vector_db,
    *,
    index_none=False,
    query_response=None,
    embed_raises=None,
    query_raises=None,
):
    fake_index = MagicMock()
    if query_raises is not None:
        fake_index.query = MagicMock(side_effect=query_raises)
    else:
        fake_index.query = MagicMock(return_value=query_response or {'matches': []})
    monkeypatch.setattr(vector_db, 'index', None if index_none else fake_index)
    monkeypatch.setattr(vector_db, 'owner_index', lambda raw, uid, **kwargs: raw)

    fake_embeddings = MagicMock()
    if embed_raises is not None:
        fake_embeddings.embed_query = MagicMock(side_effect=embed_raises)
    else:
        fake_embeddings.embed_query = MagicMock(return_value=[0.1, 0.2, 0.3])
    monkeypatch.setattr(vector_db, 'embeddings', fake_embeddings)
    return fake_index, fake_embeddings


class TestFindSimilarActionItems:
    def test_returns_empty_when_pinecone_not_configured(self, monkeypatch, vector_db):
        """No-op cleanly when Pinecone isn't initialized (tests, local dev, env-var-missing)."""
        _, fake_embeddings = _setup_mocks(monkeypatch, vector_db, index_none=True)

        result = vector_db.find_similar_action_items('uid-abc', 'buy milk')

        assert result == []
        # Embedding call must not happen — no point spending OpenAI tokens if Pinecone is down.
        fake_embeddings.embed_query.assert_not_called()

    def test_filters_below_threshold(self, monkeypatch, vector_db):
        """Threshold defines what counts as a candidate; everything below is dropped."""
        response = {
            'matches': [
                {'metadata': {'action_item_id': 'a1'}, 'score': 0.92},
                {'metadata': {'action_item_id': 'a2'}, 'score': 0.71},
                {'metadata': {'action_item_id': 'a3'}, 'score': 0.45},  # below default 0.6
                {'metadata': {'action_item_id': 'a4'}, 'score': 0.10},  # below default 0.6
            ]
        }
        _setup_mocks(monkeypatch, vector_db, query_response=response)

        result = vector_db.find_similar_action_items('uid-abc', 'buy milk')

        assert [r['action_item_id'] for r in result] == ['a1', 'a2']
        assert [r['score'] for r in result] == [0.92, 0.71]

    def test_threshold_param_is_respected(self, monkeypatch, vector_db):
        """Caller can tighten or loosen by passing threshold."""
        response = {
            'matches': [
                {'metadata': {'action_item_id': 'a1'}, 'score': 0.92},
                {'metadata': {'action_item_id': 'a2'}, 'score': 0.71},
                {'metadata': {'action_item_id': 'a3'}, 'score': 0.45},
            ]
        }
        _setup_mocks(monkeypatch, vector_db, query_response=response)

        result = vector_db.find_similar_action_items('uid-abc', 'buy milk', threshold=0.85)

        assert [r['action_item_id'] for r in result] == ['a1']

    def test_limit_param_passed_to_pinecone(self, monkeypatch, vector_db):
        """limit drives top_k on the Pinecone query."""
        fake_index, _ = _setup_mocks(monkeypatch, vector_db, query_response={'matches': []})

        vector_db.find_similar_action_items('uid-abc', 'buy milk', limit=25)

        kwargs = fake_index.query.call_args.kwargs
        assert kwargs['top_k'] == 25
        assert kwargs['namespace'] == vector_db.ACTION_ITEMS_NAMESPACE
        assert kwargs['filter'] == {'uid': 'uid-abc'}

    def test_pinecone_exception_returns_empty(self, monkeypatch, vector_db):
        """A Pinecone outage must not fail the conversation pipeline."""
        _setup_mocks(monkeypatch, vector_db, query_raises=RuntimeError('pinecone is down'))

        result = vector_db.find_similar_action_items('uid-abc', 'buy milk')

        assert result == []

    def test_query_429_signals_throttle_without_retry(self, monkeypatch, vector_db):
        index, embeddings = _setup_mocks(monkeypatch, vector_db, query_raises=PineconeApiException(status=429))
        with pytest.raises(vector_db.ActionItemQueryThrottled):
            vector_db.find_similar_action_items('uid-abc', 'buy milk')
        index.query.assert_called_once()
        embeddings.embed_query.assert_called_once()

    @pytest.mark.parametrize(
        'error',
        [
            {'embed_raises': PineconeApiException(status=429)},
            {'query_raises': PineconeApiException(status=503)},
            {'query_raises': RuntimeError('429')},
        ],
    )
    def test_only_a_query_throttle_signals_recovery(self, monkeypatch, vector_db, error):
        _setup_mocks(monkeypatch, vector_db, **error)
        assert vector_db.find_similar_action_items('uid-abc', 'buy milk') == []

    def test_embedding_exception_returns_empty(self, monkeypatch, vector_db):
        """An OpenAI embeddings outage must not fail the conversation pipeline."""
        _setup_mocks(monkeypatch, vector_db, embed_raises=RuntimeError('openai is down'))

        result = vector_db.find_similar_action_items('uid-abc', 'buy milk')

        assert result == []

    def test_empty_or_blank_query_skips_the_embedding_call(self, monkeypatch, vector_db):
        """GH #13505: empty input is exactly what the embeddings gateway 400s on.

        The helper validates before embedding — an empty or blank query returns
        "no candidates" without spending the gateway call.
        """
        _, fake_embeddings = _setup_mocks(monkeypatch, vector_db, query_response={'matches': []})

        assert vector_db.find_similar_action_items('uid-abc', '') == []
        assert vector_db.find_similar_action_items('uid-abc', '   ') == []
        fake_embeddings.embed_query.assert_not_called()

    def test_preserves_pinecone_match_order(self, monkeypatch, vector_db):
        """Pinecone returns matches sorted by relevance; we must not re-order."""
        response = {
            'matches': [
                {'metadata': {'action_item_id': 'first'}, 'score': 0.95},
                {'metadata': {'action_item_id': 'second'}, 'score': 0.85},
                {'metadata': {'action_item_id': 'third'}, 'score': 0.70},
            ]
        }
        _setup_mocks(monkeypatch, vector_db, query_response=response)

        result = vector_db.find_similar_action_items('uid-abc', 'something')

        assert [r['action_item_id'] for r in result] == ['first', 'second', 'third']

    def test_drops_matches_with_missing_action_item_id(self, monkeypatch, vector_db):
        """A malformed Pinecone match (missing/empty action_item_id metadata) must be
        dropped per-match, not poison the whole dedup context. Returning None as an id
        would crash get_action_items_by_ids downstream."""
        response = {
            'matches': [
                {'metadata': {'action_item_id': 'good-1'}, 'score': 0.90},
                {'metadata': {}, 'score': 0.85},  # missing action_item_id
                {'metadata': {'action_item_id': None}, 'score': 0.80},  # explicit None
                {'metadata': {'action_item_id': ''}, 'score': 0.75},  # empty string
                {'metadata': {'action_item_id': 'good-2'}, 'score': 0.70},
            ]
        }
        _setup_mocks(monkeypatch, vector_db, query_response=response)

        result = vector_db.find_similar_action_items('uid-abc', 'q')

        assert [r['action_item_id'] for r in result] == ['good-1', 'good-2']
        assert all(r['action_item_id'] for r in result)


def _gateway_400() -> Exception:
    request = httpx.Request('POST', 'http://llm-gateway.internal/v1/embeddings')
    response = httpx.Response(400, request=request)
    return httpx.HTTPStatusError(
        "Client error '400 Bad Request' for url '.../v1/embeddings'", request=request, response=response
    )


class TestActionItemEmbeddingGateway400:
    """GH #13505: the embeddings gateway answers 400 on empty/oversized/invalid
    input, and that 400 propagates out of ``embed_query`` as
    ``httpx.HTTPStatusError``. ``search_action_items_by_vector`` (backing
    GET /v1/action-items/search and the MCP search path) had no guard at all —
    the 400 surfaced as a 500 on a real user request. Both similarity helpers
    must degrade to "no candidates": validate and clip the query before the
    call, and swallow the gateway failure when it still rejects it.
    """

    def test_search_returns_empty_on_gateway_400(self, monkeypatch, vector_db):
        _setup_mocks(monkeypatch, vector_db, embed_raises=_gateway_400())

        assert vector_db.search_action_items_by_vector('uid-abc', 'buy milk') == []

    def test_search_returns_empty_on_pinecone_failure(self, monkeypatch, vector_db):
        _setup_mocks(monkeypatch, vector_db, query_raises=RuntimeError('pinecone is down'))

        assert vector_db.search_action_items_by_vector('uid-abc', 'buy milk') == []

    def test_search_empty_query_skips_the_embedding_call(self, monkeypatch, vector_db):
        _, fake_embeddings = _setup_mocks(monkeypatch, vector_db, query_response={'matches': []})

        assert vector_db.search_action_items_by_vector('uid-abc', '') == []
        fake_embeddings.embed_query.assert_not_called()

    def test_search_clips_oversized_query_before_embedding(self, monkeypatch, vector_db):
        """A scraped/oversized action-item string must not reach the gateway raw."""
        _, fake_embeddings = _setup_mocks(monkeypatch, vector_db, query_response={'matches': []})
        oversized = 'x' * (vector_db._ACTION_ITEM_QUERY_MAX_CHARS * 3)

        vector_db.search_action_items_by_vector('uid-abc', oversized)

        sent = fake_embeddings.embed_query.call_args.args[0]
        assert len(sent) == vector_db._ACTION_ITEM_QUERY_MAX_CHARS

    def test_search_returns_kept_match_ids(self, monkeypatch, vector_db):
        response = {
            'matches': [
                {'metadata': {'action_item_id': 'a1'}, 'score': 0.9},
                {'metadata': {'action_item_id': 'a2'}, 'score': 0.1},  # below default 0.3
            ]
        }
        _setup_mocks(monkeypatch, vector_db, query_response=response)

        assert vector_db.search_action_items_by_vector('uid-abc', 'buy milk') == ['a1']

    def test_find_similar_clips_oversized_query_before_embedding(self, monkeypatch, vector_db):
        _, fake_embeddings = _setup_mocks(monkeypatch, vector_db, query_response={'matches': []})
        oversized = 'y' * (vector_db._ACTION_ITEM_QUERY_MAX_CHARS * 3)

        vector_db.find_similar_action_items('uid-abc', oversized)

        sent = fake_embeddings.embed_query.call_args.args[0]
        assert len(sent) == vector_db._ACTION_ITEM_QUERY_MAX_CHARS


class TestQueryConversationVectors:
    def test_start_date_only_builds_one_sided_filter(self, monkeypatch, vector_db):
        fake_index, fake_embeddings = _setup_mocks(
            monkeypatch,
            vector_db,
            query_response={'matches': [{'id': 'uid-abc-conv-1'}]},
        )

        result = vector_db.query_vectors('coffee', 'uid-abc', starts_at=100, ends_at=None, k=3)

        assert result == ['conv-1']
        fake_embeddings.embed_query.assert_called_once_with('coffee')
        kwargs = fake_index.query.call_args.kwargs
        assert kwargs['filter'] == {'uid': 'uid-abc', 'created_at': {'$gte': 100}}
        assert kwargs['top_k'] == 3

    def test_end_date_only_builds_one_sided_filter(self, monkeypatch, vector_db):
        fake_index, _ = _setup_mocks(monkeypatch, vector_db, query_response={'matches': []})

        assert vector_db.query_vectors('coffee', 'uid-abc', starts_at=None, ends_at=200) == []

        kwargs = fake_index.query.call_args.kwargs
        assert kwargs['filter'] == {'uid': 'uid-abc', 'created_at': {'$lte': 200}}

    def test_invalid_date_filter_returns_empty_without_embedding(self, monkeypatch, vector_db):
        fake_index, fake_embeddings = _setup_mocks(monkeypatch, vector_db, query_response={'matches': []})

        assert vector_db.query_vectors('coffee', 'uid-abc', starts_at=300, ends_at=200) == []

        fake_embeddings.embed_query.assert_not_called()
        fake_index.query.assert_not_called()

    def test_shared_query_vector_skips_reembed(self, monkeypatch, vector_db):
        fake_index, fake_embeddings = _setup_mocks(
            monkeypatch,
            vector_db,
            query_response={'matches': []},
        )
        shared = [0.1, 0.2, 0.3]

        vector_db.query_vectors('coffee', 'uid-abc', query_vector=shared)

        fake_embeddings.embed_query.assert_not_called()
        assert fake_index.query.call_args.kwargs['vector'] is shared


class TestSearchTranscriptChunksDateFilter:
    """MCP date-scoped search must apply one-sided created_at filters on chunk search too."""

    def test_start_date_only_builds_one_sided_filter(self, monkeypatch, vector_db):
        fake_index, fake_embeddings = _setup_mocks(
            monkeypatch,
            vector_db,
            query_response={'matches': []},
        )

        vector_db.search_transcript_chunks('uid-abc', 'coffee', starts_at=100, ends_at=None)

        fake_embeddings.embed_query.assert_called_once_with('coffee')
        kwargs = fake_index.query.call_args.kwargs
        assert kwargs['filter'] == {'uid': 'uid-abc', 'created_at': {'$gte': 100}}
        assert kwargs['namespace'] == vector_db.TRANSCRIPT_CHUNKS_NAMESPACE

    def test_end_date_only_builds_one_sided_filter(self, monkeypatch, vector_db):
        fake_index, _ = _setup_mocks(monkeypatch, vector_db, query_response={'matches': []})

        vector_db.search_transcript_chunks('uid-abc', 'coffee', starts_at=None, ends_at=200)

        kwargs = fake_index.query.call_args.kwargs
        assert kwargs['filter'] == {'uid': 'uid-abc', 'created_at': {'$lte': 200}}

    def test_both_bounds_and_shared_query_vector(self, monkeypatch, vector_db):
        fake_index, fake_embeddings = _setup_mocks(
            monkeypatch,
            vector_db,
            query_response={'matches': []},
        )
        shared = [0.5, 0.6]

        vector_db.search_transcript_chunks('uid-abc', 'coffee', starts_at=100, ends_at=200, query_vector=shared)

        fake_embeddings.embed_query.assert_not_called()
        kwargs = fake_index.query.call_args.kwargs
        assert kwargs['vector'] is shared
        assert kwargs['filter'] == {'uid': 'uid-abc', 'created_at': {'$gte': 100, '$lte': 200}}

    def test_invalid_date_filter_returns_empty_without_embedding(self, monkeypatch, vector_db):
        fake_index, fake_embeddings = _setup_mocks(monkeypatch, vector_db, query_response={'matches': []})

        assert vector_db.search_transcript_chunks('uid-abc', 'coffee', starts_at=300, ends_at=200) == []

        fake_embeddings.embed_query.assert_not_called()
        fake_index.query.assert_not_called()
