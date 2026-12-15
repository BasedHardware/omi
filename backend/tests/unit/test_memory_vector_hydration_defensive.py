"""Hermetic unit tests for defensive memory vector hydration and null-metadata handling.

Verifies:
1. When vector search or metadata parser receives unexpected null, missing, or malformed metadata,
   it fails closed gracefully without unhandled NoneType / KeyError / TypeError crashes.
2. Stale, deleted, and tombstoned memory vectors in vector stores fail closed and are not hydrated.
3. Memory search formatting handles string/None categories and None scores gracefully.
4. FastAPI endpoints (/v1/tools/memories/search, /v1/dev/user/memories/vector/search) do not crash
   with unhandled exceptions when encountering null metadata or stale hydrated records.
5. All external database calls (Pinecone, Firestore, Auth) are strictly mocked.
"""

# pyright: reportUnusedFunction=false, reportPrivateUsage=false
from datetime import datetime, timezone
import sys
import types
from unittest.mock import MagicMock

import pytest

from database.memory_vector_metadata import (
    ParsedMemoryVectorHit,
    ParsedVectorHit,
    _is_truthy_flag,
    is_tombstoned_or_deleted_metadata,
    parse_memory_search_vector_hit,
    parse_search_vector_hit,
)
from database.projection_repair import projection_metadata_for_fact
import database.vector_db as vector_db
from models.memory_search_gateway import SearchDecision


@pytest.fixture(autouse=True)
def _isolate_test_environment():
    from tests.unit.memory_import_isolation import snapshot_sys_modules, restore_sys_modules

    saved = snapshot_sys_modules(
        [
            "utils.retrieval.tool_services.memories",
            "utils.retrieval.tool_services.conversations",
            "routers.tools",
            "routers.developer",
        ]
    )
    rr_before = sys.modules.get("utils.memory.read_resilience")
    if rr_before is not None and hasattr(rr_before, "_retry_allowance") and hasattr(rr_before, "RetryAllowance"):
        setattr(rr_before, "_retry_allowance", rr_before.RetryAllowance())
    yield
    restore_sys_modules(saved)
    rr_after = sys.modules.get("utils.memory.read_resilience")
    if rr_after is not None and hasattr(rr_after, "_retry_allowance") and hasattr(rr_after, "RetryAllowance"):
        setattr(rr_after, "_retry_allowance", rr_after.RetryAllowance())


# ===========================================================================
# 1. vector_db.find_similar_memories defensive checks
# ===========================================================================
class TestVectorDbFindSimilarMemoriesDefensive:
    @pytest.fixture(autouse=True)
    def _setup_pinecone(self, monkeypatch):
        self.mock_index = MagicMock()
        self.mock_embeddings = MagicMock()
        self.mock_embeddings.embed_query.return_value = [0.1, 0.2, 0.3]
        monkeypatch.setenv("PINECONE_INDEX_NAME", "test-index")
        monkeypatch.setattr(vector_db, "_pinecone_index_name", "test-index", raising=False)
        monkeypatch.setattr(vector_db, "owner_index", lambda raw, uid, **kwargs: raw, raising=False)

    def test_find_similar_memories_null_metadata_fails_closed(self, monkeypatch):
        """When Pinecone returns a match with metadata=None, it fails closed without AttributeError."""
        monkeypatch.setattr(vector_db, "index", self.mock_index)
        monkeypatch.setattr(vector_db, "embeddings", self.mock_embeddings)

        self.mock_index.query.return_value = {
            "matches": [
                {"id": "vec-1", "score": 0.95, "metadata": None},
                {"id": "vec-2", "score": 0.90, "metadata": {"memory_id": "valid-1", "category": "facts"}},
            ]
        }

        results = vector_db.find_similar_memories("uid-1", "query", threshold=0.8)
        assert len(results) == 1
        assert results[0]["memory_id"] == "valid-1"
        assert results[0]["score"] == 0.90

    def test_find_similar_memories_missing_metadata_key(self, monkeypatch):
        """When match is missing 'metadata' key entirely, it does not raise KeyError."""
        monkeypatch.setattr(vector_db, "index", self.mock_index)
        monkeypatch.setattr(vector_db, "embeddings", self.mock_embeddings)

        self.mock_index.query.return_value = {
            "matches": [
                {"id": "vec-1", "score": 0.95},
                {"id": "vec-2", "score": 0.85, "metadata": {"memory_id": "valid-2"}},
            ]
        }

        results = vector_db.find_similar_memories("uid-1", "query", threshold=0.8)
        assert len(results) == 1
        assert results[0]["memory_id"] == "valid-2"

    def test_find_similar_memories_null_score(self, monkeypatch):
        """When match has score=None, NaN, or Inf, it does not crash on >= threshold comparison and is skipped even at threshold=0.0."""
        monkeypatch.setattr(vector_db, "index", self.mock_index)
        monkeypatch.setattr(vector_db, "embeddings", self.mock_embeddings)

        self.mock_index.query.return_value = {
            "matches": [
                {"id": "vec-1", "score": None, "metadata": {"memory_id": "mem-null-score"}},
                {"id": "vec-bool", "score": True, "metadata": {"memory_id": "mem-bool-score"}},
                {"id": "vec-nan", "score": float("nan"), "metadata": {"memory_id": "mem-nan-score"}},
                {"id": "vec-inf", "score": float("inf"), "metadata": {"memory_id": "mem-inf-score"}},
                {"id": "vec-2", "score": 0.92, "metadata": {"memory_id": "mem-valid"}},
            ]
        }

        results = vector_db.find_similar_memories("uid-1", "query", threshold=0.8)
        assert len(results) == 1
        assert results[0]["memory_id"] == "mem-valid"

        results_zero = vector_db.find_similar_memories("uid-1", "query", threshold=0.0)
        assert len(results_zero) == 1
        assert results_zero[0]["memory_id"] == "mem-valid"

    def test_find_similar_memories_non_dict_match(self, monkeypatch):
        """When matches contains None, non-dict, failing to_dict, or ScoredVector objects, it handles them gracefully."""
        monkeypatch.setattr(vector_db, "index", self.mock_index)
        monkeypatch.setattr(vector_db, "embeddings", self.mock_embeddings)

        class MockScoredVector:
            def __init__(self, id, score, metadata):
                self.id = id
                self.score = score
                self.metadata = metadata

        class MockBrokenToDict:
            def to_dict(self):
                raise RuntimeError("failing to_dict")

        class MockPineconeResponse:
            def __init__(self, matches):
                self.matches = matches

        self.mock_index.query.return_value = MockPineconeResponse(
            [
                None,
                "not-a-dict",
                MockBrokenToDict(),
                {"id": "vec-ok", "score": 0.95, "metadata": {"memory_id": "mem-ok"}},
                MockScoredVector("vec-obj", 0.91, {"memory_id": "mem-obj"}),
                MockScoredVector("vec-ns", 0.89, types.SimpleNamespace(memory_id="mem-ns")),
            ]
        )

        results = vector_db.find_similar_memories("uid-1", "query", threshold=0.8)
        assert len(results) == 3
        assert {r["memory_id"] for r in results} == {"mem-ok", "mem-obj", "mem-ns"}

    def test_find_similar_memories_skips_tombstoned_and_deleted_vectors(self, monkeypatch):
        """Matches marked as tombstoned, deleted, redacted, or Enum status in vector metadata are skipped."""
        from models.memory_domain import MemoryRecordStatus

        monkeypatch.setattr(vector_db, "index", self.mock_index)
        monkeypatch.setattr(vector_db, "embeddings", self.mock_embeddings)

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
                    "id": "vec-tomb-redact",
                    "score": 0.96,
                    "metadata": {"memory_id": "m-tomb-redact", "redaction_status": "redacted"},
                },
                {"id": "vec-tomb-bytes", "score": 0.96, "metadata": {"memory_id": "m-tomb-bytes", "deleted": b"true"}},
                {
                    "id": "vec-tomb-source",
                    "score": 0.96,
                    "metadata": {"memory_id": "m-tomb-source", "source_state": "tombstoned"},
                },
                {"id": "vec-tomb-purged", "score": 0.96, "metadata": {"memory_id": "m-tomb-purged", "purged": True}},
                {"id": "vec-active", "score": 0.95, "metadata": {"memory_id": "m-active", "status": "active"}},
            ]
        }

        results = vector_db.find_similar_memories("uid-1", "query", threshold=0.8)
        assert len(results) == 1
        assert results[0]["memory_id"] == "m-active"

    def test_find_similar_memories_skips_projection_repair_tombstones(self, monkeypatch):
        """Legacy memory vectors built via projection_metadata_for_fact carry source_tombstone_state and must be skipped."""
        monkeypatch.setattr(vector_db, "index", self.mock_index)
        monkeypatch.setattr(vector_db, "embeddings", self.mock_embeddings)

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
        bytes_tomb_meta = dict(tombstoned_meta, memory_id="m-proj-bytes", source_tombstone_state=b"payload_tombstoned")
        active_meta = projection_metadata_for_fact({"id": "m-proj-active", "status": "accepted"})

        self.mock_index.query.return_value = {
            "matches": [
                {"id": "v-tomb", "score": 0.99, "metadata": tombstoned_meta},
                {"id": "v-pend", "score": 0.98, "metadata": pending_meta},
                {"id": "v-bytes", "score": 0.97, "metadata": bytes_tomb_meta},
                {"id": "v-act", "score": 0.95, "metadata": active_meta},
            ]
        }

        results = vector_db.find_similar_memories("uid-1", "query", threshold=0.8)
        assert [r["memory_id"] for r in results] == ["m-proj-active"]

    def test_find_similar_memories_empty_or_whitespace_memory_id(self, monkeypatch):
        """Matches with empty or missing memory_id fail closed."""
        monkeypatch.setattr(vector_db, "index", self.mock_index)
        monkeypatch.setattr(vector_db, "embeddings", self.mock_embeddings)

        self.mock_index.query.return_value = {
            "matches": [
                {"id": "vec-1", "score": 0.95, "metadata": {"memory_id": ""}},
                {"id": "vec-2", "score": 0.95, "metadata": {"memory_id": "   "}},
                {"id": "vec-3", "score": 0.95, "metadata": {}},
            ]
        }

        results = vector_db.find_similar_memories("uid-1", "query", threshold=0.8)
        assert results == []

    def test_find_similar_memories_failing_metadata_to_dict_skips_bad_match(self, monkeypatch, caplog):
        """A single match whose metadata.to_dict() raises logs and is skipped without aborting valid matches; to_dict() runs once per match."""
        monkeypatch.setattr(vector_db, "index", self.mock_index)
        monkeypatch.setattr(vector_db, "embeddings", self.mock_embeddings)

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

        assert len(results) == 1
        assert results[0]["memory_id"] == "m-good"
        assert tracked.calls == 1
        assert "find_similar_memories skipping malformed match metadata" in caplog.text

    def test_extract_query_matches_failing_to_dict_raises(self):
        """When response.to_dict() raises, _extract_query_matches does not drop the failure into []."""

        class BrokenResponse:
            def to_dict(self):
                raise RuntimeError("failing response to_dict")

        with pytest.raises(RuntimeError, match="failing response to_dict"):
            vector_db._extract_query_matches(BrokenResponse())


# ===========================================================================
# 2. memory_vector_metadata defensive parsing
# ===========================================================================
class TestMemoryVectorMetadataDefensive:
    def test_parse_search_vector_hit_none_or_non_dict(self):
        """None or non-dict match fails closed to stale_vector returning ParsedVectorHit without AttributeError."""
        res_none = parse_search_vector_hit(None)  # type: ignore[arg-type]
        assert isinstance(res_none, ParsedVectorHit)
        assert res_none.decision == SearchDecision.stale_vector
        assert res_none.hit is None

        res_str = parse_search_vector_hit("invalid")  # type: ignore[arg-type]
        assert isinstance(res_str, ParsedVectorHit)
        assert res_str.decision == SearchDecision.stale_vector
        assert res_str.hit is None

    def test_parse_memory_search_vector_hit_none_or_non_dict(self):
        """None or non-dict match fails closed to stale_vector returning ParsedMemoryVectorHit without AttributeError."""
        res_none = parse_memory_search_vector_hit(None)  # type: ignore[arg-type]
        assert isinstance(res_none, ParsedMemoryVectorHit)
        assert res_none.decision == SearchDecision.stale_vector
        assert res_none.hit is None

        metadata_tomb = {
            "memory_schema_version": 1,
            "memory_id": "m1",
            "projection_commit_id": "p1",
            "vector_updated_at": "2026-06-19T12:05:00+00:00",
            "redaction_status": "tombstoned",
        }
        res_tomb = parse_memory_search_vector_hit({"score": 0.9, "metadata": metadata_tomb})
        assert isinstance(res_tomb, ParsedMemoryVectorHit)
        assert res_tomb.decision == SearchDecision.stale_vector
        assert res_tomb.hit is None

    def test_parse_search_vector_hit_tombstone_metadata_fails_closed(self):
        """Vectors carrying tombstone, deletion, redacted markers, or NaN scores fail closed."""
        from models.memory_domain import MemoryRecordStatus

        metadata = {
            "memory_schema_version": 1,
            "memory_id": "m1",
            "projection_commit_id": "p1",
            "vector_updated_at": "2026-06-19T12:05:00+00:00",
            "status": "TOMBSTONED",
        }
        res = parse_search_vector_hit({"score": 0.9, "metadata": metadata})
        assert isinstance(res, ParsedVectorHit)
        assert res.decision == SearchDecision.stale_vector
        assert res.hit is None

        metadata_del = dict(metadata, status="deleted")
        res_del = parse_search_vector_hit({"score": 0.9, "metadata": metadata_del})
        assert isinstance(res_del, ParsedVectorHit)
        assert res_del.decision == SearchDecision.stale_vector
        assert res_del.hit is None

        metadata_flag = dict(metadata, status="active", tombstoned="true")
        res_flag = parse_search_vector_hit({"score": 0.9, "metadata": metadata_flag})
        assert isinstance(res_flag, ParsedVectorHit)
        assert res_flag.decision == SearchDecision.stale_vector
        assert res_flag.hit is None

        metadata_redact = dict(metadata, status="active", redaction_status="soft_deleted")
        res_redact = parse_search_vector_hit({"score": 0.9, "metadata": metadata_redact})
        assert isinstance(res_redact, ParsedVectorHit)
        assert res_redact.decision == SearchDecision.stale_vector
        assert res_redact.hit is None

        metadata_enum = dict(metadata, status=MemoryRecordStatus.TOMBSTONED)
        res_enum = parse_search_vector_hit({"score": 0.9, "metadata": metadata_enum})
        assert isinstance(res_enum, ParsedVectorHit)
        assert res_enum.decision == SearchDecision.stale_vector
        assert res_enum.hit is None

        metadata_redacted_val = dict(metadata, status="active", redaction_status="redacted")
        res_redacted = parse_search_vector_hit({"score": 0.9, "metadata": metadata_redacted_val})
        assert isinstance(res_redacted, ParsedVectorHit)
        assert res_redacted.decision == SearchDecision.stale_vector
        assert res_redacted.hit is None

        # Verify bytes flag and source_state in parse_search_vector_hit
        metadata_bytes = dict(metadata, status="active", deleted=b"true")
        res_bytes = parse_search_vector_hit({"score": 0.9, "metadata": metadata_bytes})
        assert isinstance(res_bytes, ParsedVectorHit)
        assert res_bytes.decision == SearchDecision.stale_vector
        assert res_bytes.hit is None

        metadata_source = dict(metadata, status="active", source_state="tombstoned")
        res_source = parse_search_vector_hit({"score": 0.9, "metadata": metadata_source})
        assert isinstance(res_source, ParsedVectorHit)
        assert res_source.decision == SearchDecision.stale_vector
        assert res_source.hit is None

        metadata_purged = dict(metadata, status="active", purged=True)
        res_purged = parse_search_vector_hit({"score": 0.9, "metadata": metadata_purged})
        assert isinstance(res_purged, ParsedVectorHit)
        assert res_purged.decision == SearchDecision.stale_vector
        assert res_purged.hit is None

        # Verify NaN, None, and bool scores fail closed to stale_vector in both hit parsers
        metadata_active = dict(metadata, status="active")
        for parser, cls in (
            (parse_search_vector_hit, ParsedVectorHit),
            (parse_memory_search_vector_hit, ParsedMemoryVectorHit),
        ):
            for bad_score in (float("nan"), float("inf"), None, True):
                res_bad = parser({"score": bad_score, "metadata": metadata_active})
                assert isinstance(res_bad, cls)
                assert res_bad.decision == SearchDecision.stale_vector
                assert res_bad.hit is None

            # Omitted score still defaults to 0.0 per match.get("score", 0.0)
            res_omitted = parser({"metadata": metadata_active})
            assert res_omitted.decision == SearchDecision.allowed
            assert res_omitted.hit is not None
            assert res_omitted.hit.score == 0.0

    def test_is_tombstoned_or_deleted_metadata_broken_to_dict_raises_and_logs(self, caplog):
        """When an object has a failing to_dict(), failures are not swallowed into False; error is logged and raised."""

        class FailingToDict:
            def to_dict(self):
                raise RuntimeError("failing to_dict call")

        with caplog.at_level("ERROR"):
            with pytest.raises(RuntimeError, match="failing to_dict call"):
                is_tombstoned_or_deleted_metadata(FailingToDict())

        assert "Failed to extract metadata via to_dict()" in caplog.text

    def test_is_tombstoned_or_deleted_metadata_invalid_to_dict_return_type_raises_type_error(self, caplog):
        """When to_dict() returns a non-mapping, a TypeError is logged and raised."""

        class NonMappingToDict:
            def to_dict(self):
                return "not a mapping"

        with caplog.at_level("ERROR"):
            with pytest.raises(TypeError, match=r"Expected mapping from to_dict\(\), got str"):
                is_tombstoned_or_deleted_metadata(NonMappingToDict())

        assert "to_dict() returned non-mapping type str" in caplog.text

    def test_is_tombstoned_or_deleted_metadata_failing_vars_raises_and_logs(self, monkeypatch, caplog):
        """When extracting vars(metadata) raises an exception, it is not swallowed; error is logged and raised."""
        obj = types.SimpleNamespace(status="active")

        def mock_vars(_):
            raise TypeError("failing vars extraction")

        import database.memory_vector_metadata as mvm

        monkeypatch.setattr(mvm, "vars", mock_vars, raising=False)

        with caplog.at_level("ERROR"):
            with pytest.raises(TypeError, match="failing vars extraction"):
                is_tombstoned_or_deleted_metadata(obj)

        assert "Failed to extract vars(metadata)" in caplog.text

    def test_is_tombstoned_or_deleted_metadata_handles_none_primitives_mappings(self):
        """None and primitives return False; mappings and SimpleNamespaces detect tombstone status."""
        assert is_tombstoned_or_deleted_metadata(None) is False
        assert is_tombstoned_or_deleted_metadata(123) is False
        assert is_tombstoned_or_deleted_metadata("active") is False
        assert is_tombstoned_or_deleted_metadata([]) is False

        # SimpleNamespace with status
        ns_active = types.SimpleNamespace(status="active")
        assert is_tombstoned_or_deleted_metadata(ns_active) is False
        ns_tomb = types.SimpleNamespace(status="tombstoned")
        assert is_tombstoned_or_deleted_metadata(ns_tomb) is True

        # Custom mapping
        class CustomMapping(dict):
            pass

        cm_active = CustomMapping(status="active")
        assert is_tombstoned_or_deleted_metadata(cm_active) is False
        cm_del = CustomMapping(deleted=True)
        assert is_tombstoned_or_deleted_metadata(cm_del) is True

    def test_is_truthy_flag_failing_decode_raises_and_logs(self, caplog):
        """When a bytes flag raises an exception during decode, failure is not swallowed into False; it is logged and raised."""

        class BrokenBytes(bytes):
            def decode(self, *args, **kwargs):
                raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "custom decode failure")

        with caplog.at_level("ERROR"):
            with pytest.raises(UnicodeDecodeError):
                _is_truthy_flag(BrokenBytes(b"test"))

        assert "Failed to decode bytes flag in _is_truthy_flag" in caplog.text


# ===========================================================================
# 3. _legacy_search_memories defensive hydration
# ===========================================================================
class TestLegacySearchMemoriesDefensive:
    def test_legacy_search_filters_none_and_tombstoned_firestore_docs(self, monkeypatch, caplog):
        """Firestore docs that are None, have inactive MemoryDB lifecycle fields (ledger_status/invalid_at/superseded_by), or fail metadata checks are skipped without dropping valid docs."""
        from models.product_memory import MemoryItemStatus
        from utils.memory.memory_service import _has_non_empty_field, _memory_ids_and_scores

        assert _has_non_empty_field(None) is False
        assert _has_non_empty_field("") is False
        assert _has_non_empty_field("   ") is False
        assert _has_non_empty_field("valid-id") is True

        class BrokenBytes(bytes):
            def decode(self, *args, **kwargs):
                raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "bad doc bytes")

        # Verify _memory_ids_and_scores handles None, non-iterable, and bool score gracefully
        assert _memory_ids_and_scores(None) == ([], {})  # type: ignore[arg-type]
        assert _memory_ids_and_scores("invalid") == ([], {})  # type: ignore[arg-type]
        assert _memory_ids_and_scores([{"memory_id": "m-bool", "score": True}]) == (["m-bool"], {"m-bool": 0.0})

        mock_vdb = MagicMock()
        mock_vdb.find_similar_memories.return_value = [
            {"memory_id": "mem-stale", "score": 0.95},
            {"memory_id": "mem-ledger-tomb", "score": 0.90},
            {"memory_id": "mem-ledger-hidden", "score": 0.89},
            {"memory_id": "mem-ledger-super", "score": 0.88},
            {"memory_id": "mem-ledger-enum", "score": 0.87},
            {"memory_id": "mem-invalid-at", "score": 0.86},
            {"memory_id": "mem-superseded-by", "score": 0.86},
            {"memory_id": "mem-deleted-at", "score": 0.86},
            {"memory_id": "mem-upper-del", "score": 0.86},
            {"memory_id": "mem-bad-bytes", "score": 0.86},
            {"memory_id": "mem-active-strings", "score": 0.85},
            {"memory_id": "mem-active", "score": 0.84},
        ]
        monkeypatch.setattr("utils.memory.memory_service.vector_db", mock_vdb)

        now = datetime.now(timezone.utc)

        def fake_get_memories_by_ids(uid, ids, **kwargs):
            return [
                None,  # stale ID read miss
                {"id": "mem-ledger-tomb", "ledger_status": "tombstoned", "content": "dead", "is_locked": False},
                {"id": "mem-ledger-hidden", "ledger_status": "hidden", "content": "dead", "is_locked": False},
                {"id": "mem-ledger-super", "ledger_status": "superseded", "content": "dead", "is_locked": False},
                {
                    "id": "mem-ledger-enum",
                    "ledger_status": MemoryItemStatus.tombstoned,
                    "content": "dead",
                    "is_locked": False,
                },
                {"id": "mem-invalid-at", "invalid_at": now, "content": "dead", "is_locked": False},
                {"id": "mem-superseded-by", "superseded_by": "mem-newer", "content": "dead", "is_locked": False},
                {"id": "mem-deleted-at", "deleted_at": now, "content": "dead", "is_locked": False},
                {"id": "mem-upper-del", "deleted": "TRUE", "content": "dead", "is_locked": False},
                {
                    "id": "mem-bad-bytes",
                    "deleted": BrokenBytes(b"x"),
                    "content": "broken",
                    "is_locked": False,
                },
                {
                    "id": "mem-active-strings",
                    "uid": "uid-1",
                    "deleted": "false",
                    "is_deleted": "0",
                    "invalid_at": None,
                    "superseded_by": "   ",
                    "ledger_status": "active",
                    "content": "alive falsy strings",
                    "is_locked": False,
                    "created_at": now,
                    "updated_at": now,
                    "category": "interesting",
                },
                {
                    "id": "mem-active",
                    "uid": "uid-1",
                    "ledger_status": "active",
                    "content": "alive",
                    "is_locked": False,
                    "created_at": now,
                    "updated_at": now,
                    "category": "interesting",
                },
            ]

        monkeypatch.setattr("utils.memory.memory_service.memories_db.get_memories_by_ids", fake_get_memories_by_ids)

        from utils.memory.memory_service import _legacy_search_memories

        with caplog.at_level("WARNING"):
            results = _legacy_search_memories("uid-1", "query", limit=5)

        assert [r.memory.id for r in results] == ["mem-active-strings", "mem-active"]
        assert [r.score for r in results] == [0.85, 0.84]
        assert "_legacy_search_memories skipping malformed memory doc metadata" in caplog.text


# ===========================================================================
# 4. tool_services.memories search_memories_text defensive formatting
# ===========================================================================
class TestSearchMemoriesTextDefensive:
    def test_search_memories_text_handles_string_category(self, monkeypatch):
        """String category does not crash with AttributeError: 'str' object has no attribute 'value'."""
        import utils.retrieval.tool_services.memories as tool_memories_svc

        mock_service_cls = MagicMock()
        mock_service = MagicMock()
        mock_service_cls.return_value = mock_service

        from models.memories import MemoryCategory

        match = types.SimpleNamespace(
            memory=types.SimpleNamespace(
                id=None,
                memory_id="m1",
                is_locked=False,
                content="favorite coffee is espresso",
                category="beverages",  # raw string, NOT Enum
                created_at=datetime.now(timezone.utc),
                user_review=True,
                invalid_at=None,
            ),
            score=0.92,
        )
        match_enum = types.SimpleNamespace(
            memory=types.SimpleNamespace(
                id="m1-enum",
                memory_id="m1-enum",
                is_locked=False,
                content="prefers dark chocolate",
                category=MemoryCategory.interesting,  # Enum category
                created_at=datetime.now(timezone.utc),
                user_review=True,
                invalid_at=None,
            ),
            score=0.85,
        )
        mock_service.search.return_value = [match, match_enum]
        monkeypatch.setattr(tool_memories_svc, "MemoryService", mock_service_cls)

        sink: list = []
        output = tool_memories_svc.search_memories_text("uid-1", "coffee", source_sink=sink)
        assert "favorite coffee is espresso" in output
        assert "category: beverages" in output
        assert "relevance: 0.92" in output
        assert "prefers dark chocolate" in output
        assert "category: interesting" in output
        assert len(sink) == 2
        assert sink[0]["source_id"] == "m1"
        assert sink[1]["source_id"] == "m1-enum"

    def test_search_memories_text_handles_none_category_and_none_score(self, monkeypatch):
        """None category, whitespace category, and None or NaN score do not crash formatting."""
        import utils.retrieval.tool_services.memories as tool_memories_svc

        mock_service_cls = MagicMock()
        mock_service = MagicMock()
        mock_service_cls.return_value = mock_service

        match1 = types.SimpleNamespace(
            memory=types.SimpleNamespace(
                id="m2",
                memory_id="m2",
                is_locked=False,
                content="prefers morning workouts",
                category=None,
                created_at=datetime.now(timezone.utc),
                user_review=True,
                invalid_at=None,
            ),
            score=None,
        )
        match2 = types.SimpleNamespace(
            memory=types.SimpleNamespace(
                id="m2-nan",
                memory_id="m2-nan",
                is_locked=False,
                content="enjoys hiking",
                category="   ",  # whitespace category
                created_at=datetime.now(timezone.utc),
                user_review=True,
                invalid_at=None,
            ),
            score=float("nan"),  # NaN score
        )
        match3 = types.SimpleNamespace(
            memory=types.SimpleNamespace(
                id="m2-bool",
                memory_id="m2-bool",
                is_locked=False,
                content="drinks green tea",
                category=None,
                created_at=datetime.now(timezone.utc),
                user_review=True,
                invalid_at=None,
            ),
            score=True,  # bool score must not become 1.00
        )
        mock_service.search.return_value = [match1, match2, match3]
        monkeypatch.setattr(tool_memories_svc, "MemoryService", mock_service_cls)

        output = tool_memories_svc.search_memories_text("uid-1", "workout")
        assert "prefers morning workouts" in output
        assert "enjoys hiking" in output
        assert "drinks green tea" in output
        assert "1.00" not in output
        assert "relevance: 0.00, category: other" in output

    def test_search_memories_text_handles_none_match_or_memory(self, monkeypatch):
        """Matches that are None or have None memory fail closed gracefully."""
        import utils.retrieval.tool_services.memories as tool_memories_svc

        mock_service_cls = MagicMock()
        mock_service = MagicMock()
        mock_service_cls.return_value = mock_service

        valid_match = types.SimpleNamespace(
            memory=types.SimpleNamespace(
                id="m3",
                memory_id="m3",
                is_locked=False,
                content="plays piano",
                category="music",
                created_at=datetime.now(timezone.utc),
                user_review=True,
                invalid_at=None,
            ),
            score=0.88,
        )
        mock_service.search.return_value = [
            None,
            types.SimpleNamespace(memory=None, score=0.9),
            valid_match,
        ]
        monkeypatch.setattr(tool_memories_svc, "MemoryService", mock_service_cls)

        output = tool_memories_svc.search_memories_text("uid-1", "piano")
        assert "plays piano" in output
