"""Hermetic unit tests for defensive Pinecone vector search parsing and tombstone filtering.

Verifies real Pinecone response edge cases in `database.vector_db` and
`database.memory_vector_metadata`:
1. Null/missing metadata, empty/whitespace `memory_id`, and `None`/`bool`/`NaN`/`Inf` scores
   fail closed without crashing `find_similar_memories` or vector hit parsers.
2. Tombstoned/deleted/purged vector metadata (including `source_tombstone_state` written by
   `projection_metadata_for_fact`) is filtered out before downstream hydration.
3. One match with broken `metadata.to_dict()` logs a warning and is skipped without aborting
   remaining results, while top-level `response.to_dict()` failures still propagate.
"""

# pyright: reportUnusedFunction=false, reportPrivateUsage=false
import types
from unittest.mock import MagicMock

import pytest

from database.memory_vector_metadata import (
    ParsedMemoryVectorHit,
    ParsedVectorHit,
    is_tombstoned_or_deleted_metadata,
    parse_memory_search_vector_hit,
    parse_search_vector_hit,
)
from database.projection_repair import projection_metadata_for_fact
import database.vector_db as vector_db
from models.memory_search_gateway import SearchDecision


class TestVectorDbFindSimilarMemoriesDefensive:
    @pytest.fixture(autouse=True)
    def _setup_pinecone(self, monkeypatch):
        self.mock_index = MagicMock()
        self.mock_embeddings = MagicMock()
        self.mock_embeddings.embed_query.return_value = [0.1, 0.2, 0.3]
        monkeypatch.setenv("PINECONE_INDEX_NAME", "test-index")
        monkeypatch.setattr(vector_db, "_pinecone_index_name", "test-index", raising=False)
        monkeypatch.setattr(vector_db, "owner_index", lambda raw, uid, **kwargs: raw, raising=False)
        monkeypatch.setattr(vector_db, "index", self.mock_index)
        monkeypatch.setattr(vector_db, "embeddings", self.mock_embeddings)

    def test_find_similar_memories_null_metadata_fails_closed(self):
        """When Pinecone returns a match with metadata=None, it fails closed without AttributeError."""
        self.mock_index.query.return_value = {
            "matches": [
                {"id": "vec-1", "score": 0.95, "metadata": None},
                {"id": "vec-2", "score": 0.90, "metadata": {"memory_id": "valid-1", "category": "facts"}},
            ]
        }

        results = vector_db.find_similar_memories("uid-1", "query", threshold=0.8)
        assert results == [{"memory_id": "valid-1", "category": "facts", "score": 0.90}]

    def test_find_similar_memories_missing_metadata_key(self):
        """When a match omits 'metadata', it is skipped without raising KeyError."""
        self.mock_index.query.return_value = {
            "matches": [
                {"id": "vec-1", "score": 0.95},
                {"id": "vec-2", "score": 0.85, "metadata": {"memory_id": "valid-2"}},
            ]
        }

        results = vector_db.find_similar_memories("uid-1", "query", threshold=0.8)
        assert [r["memory_id"] for r in results] == ["valid-2"]

    def test_find_similar_memories_invalid_scores_skipped(self):
        """None, bool, NaN, and Inf scores are skipped even at threshold=0.0."""
        self.mock_index.query.return_value = {
            "matches": [
                {"id": "vec-1", "score": None, "metadata": {"memory_id": "mem-null-score"}},
                {"id": "vec-bool", "score": True, "metadata": {"memory_id": "mem-bool-score"}},
                {"id": "vec-nan", "score": float("nan"), "metadata": {"memory_id": "mem-nan-score"}},
                {"id": "vec-inf", "score": float("inf"), "metadata": {"memory_id": "mem-inf-score"}},
                {"id": "vec-2", "score": 0.92, "metadata": {"memory_id": "mem-valid"}},
            ]
        }

        assert [r["memory_id"] for r in vector_db.find_similar_memories("uid-1", "query", threshold=0.8)] == [
            "mem-valid"
        ]
        assert [r["memory_id"] for r in vector_db.find_similar_memories("uid-1", "query", threshold=0.0)] == [
            "mem-valid"
        ]

    def test_find_similar_memories_sdk_and_malformed_match_shapes(self):
        """Handles Pinecone SDK QueryResponse/ScoredVector objects alongside None/primitive entries."""

        class MockScoredVector:
            def __init__(self, id, score, metadata):
                self.id = id
                self.score = score
                self.metadata = metadata

        class MockPineconeResponse:
            def __init__(self, matches):
                self.matches = matches

        self.mock_index.query.return_value = MockPineconeResponse(
            [
                None,
                "not-a-dict",
                {"id": "vec-ok", "score": 0.95, "metadata": {"memory_id": "mem-ok"}},
                MockScoredVector("vec-obj", 0.91, {"memory_id": "mem-obj"}),
                MockScoredVector("vec-ns", 0.89, types.SimpleNamespace(memory_id="mem-ns")),
            ]
        )

        results = vector_db.find_similar_memories("uid-1", "query", threshold=0.8)
        assert {r["memory_id"] for r in results} == {"mem-ok", "mem-obj"}

    def test_find_similar_memories_skips_tombstoned_and_deleted_vectors(self):
        """Matches carrying tombstoned, deleted, purged, or Enum status markers are skipped; redacted/hidden/superseded stay for hydration."""
        from models.memory_domain import MemoryRecordStatus

        self.mock_index.query.return_value = {
            "matches": [
                {"id": "vec-tomb-1", "score": 0.99, "metadata": {"memory_id": "m-tomb-1", "status": "tombstoned"}},
                {"id": "vec-tomb-2", "score": 0.98, "metadata": {"memory_id": "m-tomb-2", "status": "deleted"}},
                {"id": "vec-tomb-3", "score": 0.97, "metadata": {"memory_id": "m-tomb-3", "tombstoned": True}},
                {"id": "vec-tomb-4", "score": 0.96, "metadata": {"memory_id": "m-tomb-4", "deleted": True}},
                {
                    "id": "vec-tomb-5",
                    "score": 0.96,
                    "metadata": {"memory_id": "m-tomb-5", "redaction_status": "tombstoned"},
                },
                {
                    "id": "vec-tomb-enum",
                    "score": 0.96,
                    "metadata": {"memory_id": "m-tomb-enum", "status": MemoryRecordStatus.TOMBSTONED},
                },
                {"id": "vec-tomb-upper", "score": 0.96, "metadata": {"memory_id": "m-tomb-upper", "deleted": "TRUE"}},
                {"id": "vec-tomb-num", "score": 0.96, "metadata": {"memory_id": "m-tomb-num", "tombstoned": "1"}},
                {
                    "id": "vec-redact",
                    "score": 0.96,
                    "metadata": {"memory_id": "m-redact", "redaction_status": "redacted"},
                },
                {
                    "id": "vec-tomb-source",
                    "score": 0.96,
                    "metadata": {"memory_id": "m-tomb-source", "source_state": "tombstoned"},
                },
                {"id": "vec-tomb-purged", "score": 0.96, "metadata": {"memory_id": "m-tomb-purged", "purged": True}},
                {"id": "vec-hidden", "score": 0.95, "metadata": {"memory_id": "m-hidden", "status": "hidden"}},
                {
                    "id": "vec-superseded",
                    "score": 0.95,
                    "metadata": {"memory_id": "m-superseded", "status": "superseded"},
                },
                {"id": "vec-active", "score": 0.95, "metadata": {"memory_id": "m-active", "status": "active"}},
            ]
        }

        results = vector_db.find_similar_memories("uid-1", "query", threshold=0.8)
        assert [r["memory_id"] for r in results] == ["m-redact", "m-hidden", "m-superseded", "m-active"]

    def test_find_similar_memories_skips_projection_repair_tombstones(self):
        """Legacy memory vectors built via projection_metadata_for_fact carry source_tombstone_state and are skipped."""
        tombstoned_meta = projection_metadata_for_fact(
            {
                "id": "m-proj-tomb",
                "status": "accepted",
                "redaction_status": "payload_tombstoned",
            }
        )
        pending_meta = projection_metadata_for_fact(
            {
                "id": "m-proj-pending-tomb",
                "status": "accepted",
                "redaction_status": "pending_tombstone",
            }
        )
        active_meta = projection_metadata_for_fact({"id": "m-proj-active", "status": "accepted"})

        self.mock_index.query.return_value = {
            "matches": [
                {"id": "v-tomb", "score": 0.99, "metadata": tombstoned_meta},
                {"id": "v-pend", "score": 0.98, "metadata": pending_meta},
                {"id": "v-act", "score": 0.95, "metadata": active_meta},
            ]
        }

        results = vector_db.find_similar_memories("uid-1", "query", threshold=0.8)
        assert [r["memory_id"] for r in results] == ["m-proj-active"]

    def test_find_similar_memories_empty_or_whitespace_memory_id(self):
        """Matches with empty, whitespace, or missing memory_id fail closed."""
        self.mock_index.query.return_value = {
            "matches": [
                {"id": "vec-1", "score": 0.95, "metadata": {"memory_id": ""}},
                {"id": "vec-2", "score": 0.95, "metadata": {"memory_id": "   "}},
                {"id": "vec-3", "score": 0.95, "metadata": {}},
            ]
        }

        assert vector_db.find_similar_memories("uid-1", "query", threshold=0.8) == []

    def test_find_similar_memories_failing_metadata_to_dict_skips_bad_match(self, caplog):
        """A single match whose metadata.to_dict() raises logs and is skipped; valid matches convert once."""

        class BrokenMetadata:
            def to_dict(self):
                raise RuntimeError("failing metadata to_dict")

        class TrackingMetadata:
            def __init__(self, data):
                self._data = data
                self.calls = 0

            def to_dict(self):
                self.calls += 1
                return self._data

        tracked = TrackingMetadata({"memory_id": "m-good", "category": "facts"})

        self.mock_index.query.return_value = {
            "matches": [
                {"id": "vec-broken", "score": 0.95, "metadata": BrokenMetadata()},
                {"id": "vec-good", "score": 0.91, "metadata": tracked},
            ]
        }

        with caplog.at_level("WARNING"):
            results = vector_db.find_similar_memories("uid-1", "query", threshold=0.8)

        assert [r["memory_id"] for r in results] == ["m-good"]
        assert tracked.calls == 1
        assert "find_similar_memories skipping malformed match metadata" in caplog.text

    def test_extract_query_matches_failing_to_dict_raises(self):
        """When response.to_dict() raises or returns a non-mapping, _extract_query_matches propagates the error."""

        class BrokenResponse:
            def to_dict(self):
                raise RuntimeError("failing response to_dict")

        class NonMappingResponse:
            def to_dict(self):
                return "not-a-mapping"

        with pytest.raises(RuntimeError, match="failing response to_dict"):
            vector_db._extract_query_matches(BrokenResponse())

        with pytest.raises(TypeError, match="Expected mapping from to_dict"):
            vector_db._extract_query_matches(NonMappingResponse())


class TestMemoryVectorMetadataDefensive:
    def test_parse_vector_hits_none_or_non_mapping(self):
        """None or non-mapping match fails closed to stale_vector in both parsers."""
        for parser, cls in (
            (parse_search_vector_hit, ParsedVectorHit),
            (parse_memory_search_vector_hit, ParsedMemoryVectorHit),
        ):
            for bad_input in (None, "invalid", 123):
                res = parser(bad_input)
                assert isinstance(res, cls)
                assert res.decision == SearchDecision.stale_vector
                assert res.hit is None

    def test_parse_vector_hits_tombstone_and_score_validation(self):
        """Tombstoned metadata and None/bool/NaN/Inf scores fail closed; omitted score defaults to 0.0."""
        from models.memory_domain import MemoryRecordStatus

        base = {
            "memory_schema_version": 1,
            "memory_id": "m1",
            "projection_commit_id": "p1",
            "vector_updated_at": "2026-06-19T12:05:00+00:00",
            "status": "active",
        }
        tombstone_variants = [
            dict(base, status="TOMBSTONED"),
            dict(base, status="deleted"),
            dict(base, status=MemoryRecordStatus.TOMBSTONED),
            dict(base, tombstoned="true"),
            dict(base, redaction_status="soft_deleted"),
            dict(base, source_state="tombstoned"),
            dict(base, source_tombstone_state="payload_tombstoned"),
            dict(base, source_tombstone_state="pending_tombstone"),
            dict(base, purged=True),
        ]

        for parser, cls in (
            (parse_search_vector_hit, ParsedVectorHit),
            (parse_memory_search_vector_hit, ParsedMemoryVectorHit),
        ):
            for meta in tombstone_variants:
                res = parser({"score": 0.9, "metadata": meta})
                assert isinstance(res, cls)
                assert res.decision == SearchDecision.stale_vector
                assert res.hit is None

            for bad_score in (float("nan"), float("inf"), None, True):
                res_bad = parser({"score": bad_score, "metadata": base})
                assert isinstance(res_bad, cls)
                assert res_bad.decision == SearchDecision.stale_vector
                assert res_bad.hit is None

            res_omitted = parser({"metadata": base})
            assert res_omitted.decision == SearchDecision.allowed
            assert res_omitted.hit is not None
            assert res_omitted.hit.score == 0.0

            for non_tombstone in (
                dict(base, status="hidden"),
                dict(base, status="superseded"),
                dict(base, redaction_status="redacted"),
                dict(base, source_state="missing"),
            ):
                res_allowed = parser({"score": 0.9, "metadata": non_tombstone})
                assert res_allowed.decision == SearchDecision.allowed
                assert res_allowed.hit is not None

    def test_is_tombstoned_or_deleted_metadata_mappings_and_non_mappings(self):
        """Non-mappings return False; mappings detect tombstone states and ignore falsy strings."""
        assert is_tombstoned_or_deleted_metadata(None) is False
        assert is_tombstoned_or_deleted_metadata(123) is False
        assert is_tombstoned_or_deleted_metadata("active") is False
        assert is_tombstoned_or_deleted_metadata([]) is False
        assert is_tombstoned_or_deleted_metadata({"status": "active", "deleted": "false", "is_deleted": "0"}) is False
        assert is_tombstoned_or_deleted_metadata({"source_tombstone_state": "payload_tombstoned"}) is True
        assert is_tombstoned_or_deleted_metadata({"deleted": True}) is True

    def test_parse_and_query_candidates_accept_non_mapping_scored_vectors(self, monkeypatch):
        """Real Pinecone ScoredVector and non-Mapping SDK objects parse cleanly via query_memory_vector_candidates."""
        from collections.abc import Mapping
        import pinecone

        base_meta = {
            "memory_schema_version": 1,
            "memory_id": "m-sdk",
            "projection_commit_id": "p-sdk",
            "vector_updated_at": "2026-06-19T12:05:00+00:00",
            "status": "active",
            "uid": "uid-1",
        }

        real_sv = pinecone.ScoredVector(id="v-real", score=0.93, metadata=dict(base_meta, memory_id="m-real"))
        assert not isinstance(real_sv, Mapping)

        class GetOnlyScoredVector:
            def __init__(self, data):
                self._data = data

            def get(self, key, default=None):
                return self._data.get(key, default)

        class AttrOnlyScoredVector:
            def __init__(self, vid, score, metadata):
                self.id = vid
                self.score = score
                self.metadata = metadata

        class BrokenToDictScoredVector:
            def to_dict(self):
                raise RuntimeError("boom")

        get_only = GetOnlyScoredVector(
            {"id": "v-get", "score": 0.88, "metadata": types.MappingProxyType(dict(base_meta, memory_id="m-get"))}
        )
        attr_only = AttrOnlyScoredVector("v-attr", 0.84, dict(base_meta, memory_id="m-attr"))
        broken = BrokenToDictScoredVector()

        for obj, expected_id in ((real_sv, "m-real"), (get_only, "m-get"), (attr_only, "m-attr")):
            for parser in (parse_memory_search_vector_hit, parse_search_vector_hit):
                parsed = parser(obj)
                assert parsed.decision == SearchDecision.allowed
                assert parsed.hit is not None
                assert parsed.hit.memory_id == expected_id

        assert parse_memory_search_vector_hit(broken).decision == SearchDecision.stale_vector
        assert parse_search_vector_hit(broken).decision == SearchDecision.stale_vector

        mock_index = MagicMock()
        mixed_response = types.SimpleNamespace(matches=[real_sv, get_only, attr_only, broken, None])
        mock_index.query.side_effect = [
            pinecone.QueryResponse(matches=[real_sv], namespace="ns_memories"),
            mixed_response,
        ]
        mock_embeddings = MagicMock()
        mock_embeddings.embed_query.return_value = [0.1, 0.2]
        monkeypatch.setenv("PINECONE_INDEX_NAME", "test-index")
        monkeypatch.setattr(vector_db, "_pinecone_index_name", "test-index", raising=False)
        monkeypatch.setattr(vector_db, "owner_index", lambda raw, uid, **kwargs: raw, raising=False)
        monkeypatch.setattr(vector_db, "index", mock_index)
        monkeypatch.setattr(vector_db, "embeddings", mock_embeddings)

        real_result = vector_db.query_memory_vector_candidates("uid-1", "query", limit=5)
        assert [h.memory_id for h in real_result.hits] == ["m-real"]
        assert real_result.rejected_count == 0

        mixed_result = vector_db.query_memory_vector_candidates("uid-1", "query", limit=5)
        assert [h.memory_id for h in mixed_result.hits] == ["m-real", "m-get", "m-attr"]
        assert mixed_result.rejected_count == 2

    def test_query_memory_vector_candidates_owner_summary_source_missing_and_hidden(self, monkeypatch):
        """owner_summary=True keeps source_state='missing' and status='hidden' for hydration, dropping only tombstones."""
        base = {
            "memory_schema_version": 1,
            "projection_commit_id": "p-owner",
            "vector_updated_at": "2026-06-19T12:05:00+00:00",
            "uid": "uid-1",
        }
        mock_index = MagicMock()
        mock_index.query.return_value = {
            "matches": [
                {
                    "id": "v-missing",
                    "score": 0.94,
                    "metadata": dict(base, memory_id="m-source-missing", status="active", source_state="missing"),
                },
                {
                    "id": "v-hidden",
                    "score": 0.93,
                    "metadata": dict(base, memory_id="m-status-hidden", status="hidden", source_state="active"),
                },
                {
                    "id": "v-tomb",
                    "score": 0.92,
                    "metadata": dict(base, memory_id="m-source-tombstoned", status="active", source_state="tombstoned"),
                },
            ]
        }
        monkeypatch.setenv("PINECONE_INDEX_NAME", "test-index")
        monkeypatch.setattr(vector_db, "_pinecone_index_name", "test-index", raising=False)
        monkeypatch.setattr(vector_db, "owner_index", lambda raw, uid, **kwargs: raw, raising=False)
        monkeypatch.setattr(vector_db, "SummaryVectorIndex", lambda raw: raw)
        monkeypatch.setattr(vector_db, "embed_query_once", lambda query, deadline_monotonic=None: [0.1, 0.2])
        monkeypatch.setattr(vector_db, "index", mock_index)

        result = vector_db.query_memory_vector_candidates(
            "uid-1", "query", limit=5, timeout_seconds=5.0, owner_summary=True
        )

        assert mock_index.query.call_args.kwargs["filter"] == {
            "$and": [{"uid": {"$eq": "uid-1"}}, {"memory_schema_version": {"$exists": True}}]
        }
        assert [h.memory_id for h in result.hits] == ["m-source-missing", "m-status-hidden"]
        assert result.rejected_count == 1
