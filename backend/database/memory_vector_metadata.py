"""Canonical provider identity, vector metadata builders, and parsers (WS-G7)."""

from __future__ import annotations

import hashlib
import logging
import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Collection, Dict, Optional, cast

from models.memory_search_gateway import SearchDecision, SearchVectorHit
from models.knowledge_ledger_search import (
    LEDGER_INDEX_VERSION,
    LEDGER_SEARCH_KINDS,
    build_ledger_index_metadata,
    validate_ledger_kinds,
)
from models.product_memory import RESTRICTED_SENSITIVITY_LABELS, MemoryTier, MemoryItem

logger = logging.getLogger(__name__)

MEMORY_VECTOR_SCHEMA_VERSION = 1
CANONICAL_MEMORY_PROVIDER_ID_PREFIX = "memproj"


@dataclass(frozen=True)
class ParsedVectorHit:
    hit: Optional[SearchVectorHit]
    decision: SearchDecision
    reason: str


@dataclass(frozen=True)
class ParsedMemoryVectorHit:
    hit: Optional[SearchVectorHit]
    decision: SearchDecision
    reason: str


def canonical_memory_provider_id(uid: str, memory_id: str) -> str:
    """Return the sole external-provider identity for one user's canonical memory."""
    if not uid.strip():
        raise ValueError("uid is required")
    if not memory_id.strip():
        raise ValueError("memory_id is required")
    payload = f"{uid}\0{memory_id}".encode("utf-8")
    return f"{CANONICAL_MEMORY_PROVIDER_ID_PREFIX}:{hashlib.sha256(payload).hexdigest()}"


def build_canonical_memory_vector_delete_filter(
    uid: str,
    memory_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Fence vector cleanup to one user and optional canonical memory.

    The filter intentionally does not require the current schema marker:
    account/privacy cleanup must also remove legacy and partially migrated rows.
    """
    if not uid.strip():
        raise ValueError("uid is required")
    clauses: list[Dict[str, Any]] = [{"uid": {"$eq": uid}}]
    if memory_id is not None:
        if not memory_id.strip():
            raise ValueError("memory_id is required")
        clauses.append({"memory_id": {"$eq": memory_id}})
    return {"$and": clauses}


def _shared_memory_vector_metadata_fields(
    item: MemoryItem,
    *,
    projection_commit_id: str,
    vector_updated_at: datetime,
) -> Dict[str, Any]:
    if not projection_commit_id or not projection_commit_id.strip():
        raise ValueError("projection_commit_id is required")
    if vector_updated_at.tzinfo is None or vector_updated_at.utcoffset() is None:
        raise ValueError("vector_updated_at must be timezone-aware")
    labels = sorted({label.strip().lower() for label in item.sensitivity_labels if label and label.strip()})
    shared = {
        "uid": item.uid,
        "memory_id": item.memory_id,
        "status": item.status.value,
        "processing_state": item.processing_state.value,
        "source_state": item.source_state.value,
        "visibility": item.visibility,
        "sensitivity_labels": labels,
        "restricted_sensitivity": bool(set(labels).intersection(RESTRICTED_SENSITIVITY_LABELS)),
        "account_generation": item.account_generation,
        "item_revision": item.item_revision,
        "source_commit_id": item.source_commit_id,
        "content_hash": item.content_hash,
        "projection_commit_id": projection_commit_id,
        "vector_updated_at": vector_updated_at.isoformat(),
    }
    device_ids = sorted({d for d in (item.capture_device_ids or []) if d})
    if not device_ids and item.primary_capture_device:
        device_ids = [item.primary_capture_device]
    if device_ids:
        shared["capture_device_ids"] = device_ids
    return strip_null_metadata_values(shared)


def build_memory_vector_metadata(
    item: MemoryItem,
    *,
    projection_commit_id: str,
    vector_updated_at: datetime,
) -> Dict[str, Any]:
    """Neutral metadata for universal canonical vectors (``memory_layer``, ``memory_schema_version``)."""
    shared = _shared_memory_vector_metadata_fields(
        item, projection_commit_id=projection_commit_id, vector_updated_at=vector_updated_at
    )
    metadata = {
        "memory_schema_version": MEMORY_VECTOR_SCHEMA_VERSION,
        "memory_layer": item.tier.value,
        **shared,
    }
    metadata.update(build_ledger_index_metadata(item))
    return metadata


def strip_null_metadata_values(metadata: Dict[str, Any]) -> Dict[str, Any]:
    """Return Pinecone-safe metadata without null values."""
    return {key: value for key, value in metadata.items() if value is not None}


def build_default_memory_vector_filter(uid: str) -> Dict[str, Any]:
    return _base_memory_vector_filter(
        uid, {"memory_layer": {"$in": [MemoryTier.short_term.value, MemoryTier.long_term.value]}}
    )


def build_ledger_memory_vector_filter(uid: str, kinds: Collection[str] = LEDGER_SEARCH_KINDS) -> Dict[str, Any]:
    """Build a provider filter for open, versioned ledger rows only."""

    parsed_kinds = validate_ledger_kinds(kinds)
    result = build_default_memory_vector_filter(uid)
    result["$and"].extend(
        [
            {"ledger_index_version": {"$eq": LEDGER_INDEX_VERSION}},
            {"ledger_schema_version": {"$eq": "knowledge_ledger.v1"}},
            {"ledger_row_state": {"$eq": "open"}},
            {"ledger_kind": {"$in": sorted(parsed_kinds)}},
        ]
    )
    return result


def build_archive_memory_vector_filter(uid: str) -> Dict[str, Any]:
    return _base_memory_vector_filter(uid, {"memory_layer": {"$eq": MemoryTier.archive.value}})


def _is_truthy_flag(val: Any) -> bool:
    if val is True:
        return True
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        return val == 1
    if isinstance(val, bytes):
        try:
            val = val.decode("utf-8", errors="ignore")
        except Exception as exc:
            logger.error("Failed to decode bytes flag in _is_truthy_flag: %s", exc, exc_info=True)
            raise
    if isinstance(val, str):
        return val.lower().strip() in {"true", "1", "yes"}
    return False


def _normalize_state_value(raw: Any) -> str:
    raw = getattr(raw, "value", raw)
    if isinstance(raw, bytes):
        try:
            raw = raw.decode("utf-8", errors="ignore")
        except Exception as exc:
            logger.error("Failed to decode bytes state in is_tombstoned_or_deleted_metadata: %s", exc, exc_info=True)
            raise
    if raw is None or isinstance(raw, bool):
        return ""
    return str(raw).lower().strip()


def _parse_vector_score(match: Dict[str, Any]) -> float:
    raw_score = match.get("score", 0.0)
    if raw_score is None or isinstance(raw_score, bool):
        raise ValueError("invalid_score")
    score = float(raw_score)
    if math.isnan(score) or math.isinf(score):
        raise ValueError("invalid_score")
    return score


def is_tombstoned_or_deleted_metadata(metadata: Any) -> bool:
    """Return True if metadata indicates a deleted, tombstoned, or purged entity."""
    if metadata is None:
        return False

    if not isinstance(metadata, Mapping):
        to_dict_meta = getattr(metadata, "to_dict", None)
        if callable(to_dict_meta):
            try:
                md = to_dict_meta()
            except Exception as exc:
                logger.error(
                    "Failed to extract metadata via to_dict() in is_tombstoned_or_deleted_metadata: %s",
                    exc,
                    exc_info=True,
                )
                raise
            if isinstance(md, Mapping):
                metadata = md
            else:
                logger.error(
                    "to_dict() returned non-mapping type %s in is_tombstoned_or_deleted_metadata",
                    type(md).__name__,
                )
                raise TypeError(f"Expected mapping from to_dict(), got {type(md).__name__}")
        elif hasattr(metadata, "__dict__"):
            try:
                metadata = vars(metadata)
            except Exception as exc:
                logger.error(
                    "Failed to extract vars(metadata) in is_tombstoned_or_deleted_metadata: %s",
                    exc,
                    exc_info=True,
                )
                raise
        elif hasattr(metadata, "get") and callable(metadata.get):
            pass
        else:
            return False

    status = _normalize_state_value(metadata.get("status"))
    redaction_status = _normalize_state_value(metadata.get("redaction_status"))
    source_state = _normalize_state_value(metadata.get("source_state"))
    source_tombstone_state = _normalize_state_value(metadata.get("source_tombstone_state"))

    return bool(
        status in {"deleted", "tombstoned", "purged", "soft_deleted", "soft-deleted", "hidden", "superseded"}
        or redaction_status
        in {"deleted", "tombstoned", "purged", "soft_deleted", "soft-deleted", "payload_tombstoned", "redacted"}
        or source_state in {"deleted", "tombstoned", "purged", "soft_deleted", "soft-deleted", "missing"}
        or source_tombstone_state
        in {
            "deleted",
            "tombstoned",
            "purged",
            "soft_deleted",
            "soft-deleted",
            "payload_tombstoned",
            "pending_tombstone",
            "redacted",
        }
        or _is_truthy_flag(metadata.get("deleted"))
        or _is_truthy_flag(metadata.get("is_deleted"))
        or _is_truthy_flag(metadata.get("tombstoned"))
        or _is_truthy_flag(metadata.get("is_tombstoned"))
        or _is_truthy_flag(metadata.get("soft_deleted"))
        or _is_truthy_flag(metadata.get("is_soft_deleted"))
        or _is_truthy_flag(metadata.get("purged"))
        or _is_truthy_flag(metadata.get("is_purged"))
    )


def parse_memory_search_vector_hit(match: Any) -> ParsedMemoryVectorHit:
    if not isinstance(match, dict):
        return ParsedMemoryVectorHit(
            hit=None, decision=SearchDecision.stale_vector, reason="invalid_or_missing_vector_metadata"
        )
    raw_metadata = match.get("metadata")
    metadata: Dict[str, Any] = cast(Dict[str, Any], raw_metadata) if isinstance(raw_metadata, dict) else {}
    try:
        if metadata.get("memory_schema_version") != MEMORY_VECTOR_SCHEMA_VERSION:
            raise ValueError("wrong_schema")
        if is_tombstoned_or_deleted_metadata(metadata):
            return ParsedMemoryVectorHit(
                hit=None, decision=SearchDecision.stale_vector, reason="tombstoned_or_deleted_vector"
            )
        memory_id = _required_str(metadata, "memory_id")
        projection_commit_id = _required_str(metadata, "projection_commit_id")
        vector_updated_at = _parse_timestamp(_required_str(metadata, "vector_updated_at"))
        score = _parse_vector_score(match)
        hit = SearchVectorHit(
            vector_id=_optional_match_id(match),
            memory_id=memory_id,
            score=score,
            projection_commit_id=projection_commit_id,
            vector_updated_at=vector_updated_at,
            uid=_optional_str(metadata, "uid"),
            account_generation=_optional_int(metadata, "account_generation"),
            item_revision=_optional_int(metadata, "item_revision"),
            source_commit_id=_optional_str(metadata, "source_commit_id"),
            content_hash=_optional_str(metadata, "content_hash"),
        )
    except (TypeError, ValueError, AttributeError, KeyError):
        return ParsedMemoryVectorHit(
            hit=None, decision=SearchDecision.stale_vector, reason="invalid_or_missing_vector_metadata"
        )
    return ParsedMemoryVectorHit(hit=hit, decision=SearchDecision.allowed, reason="parsed")


def parse_search_vector_hit(match: Any) -> ParsedVectorHit:
    if not isinstance(match, dict):
        return ParsedVectorHit(
            hit=None, decision=SearchDecision.stale_vector, reason="invalid_or_missing_vector_metadata"
        )
    raw_metadata = match.get("metadata")
    metadata: Dict[str, Any] = cast(Dict[str, Any], raw_metadata) if isinstance(raw_metadata, dict) else {}
    try:
        if metadata.get("memory_schema_version") != MEMORY_VECTOR_SCHEMA_VERSION:
            raise ValueError("wrong_schema")
        if is_tombstoned_or_deleted_metadata(metadata):
            return ParsedVectorHit(
                hit=None, decision=SearchDecision.stale_vector, reason="tombstoned_or_deleted_vector"
            )
        memory_id = _required_str(metadata, "memory_id")
        projection_commit_id = _required_str(metadata, "projection_commit_id")
        vector_updated_at = _parse_timestamp(_required_str(metadata, "vector_updated_at"))
        score = _parse_vector_score(match)
        hit = SearchVectorHit(
            vector_id=_optional_match_id(match),
            memory_id=memory_id,
            score=score,
            projection_commit_id=projection_commit_id,
            vector_updated_at=vector_updated_at,
            uid=_optional_str(metadata, "uid"),
            account_generation=_optional_int(metadata, "account_generation"),
            item_revision=_optional_int(metadata, "item_revision"),
            source_commit_id=_optional_str(metadata, "source_commit_id"),
            content_hash=_optional_str(metadata, "content_hash"),
        )
    except (TypeError, ValueError, AttributeError, KeyError):
        return ParsedVectorHit(
            hit=None, decision=SearchDecision.stale_vector, reason="invalid_or_missing_vector_metadata"
        )
    return ParsedVectorHit(hit=hit, decision=SearchDecision.allowed, reason="parsed")


def _active_memory_vector_filter_clauses() -> list[Dict[str, Any]]:
    return [
        {"status": {"$eq": "active"}},
        {"source_state": {"$eq": "active"}},
        {"visibility": {"$in": ["private", "public", "shared"]}},
        {"restricted_sensitivity": {"$eq": False}},
    ]


def _base_memory_vector_filter(uid: str, layer_filter: Dict[str, Any]) -> Dict[str, Any]:
    if not uid or not uid.strip():
        raise ValueError("uid is required")
    return {
        "$and": [
            {"uid": {"$eq": uid}},
            {"memory_schema_version": {"$eq": MEMORY_VECTOR_SCHEMA_VERSION}},
            layer_filter,
            *_active_memory_vector_filter_clauses(),
        ]
    }


def _optional_match_id(match: Dict[str, Any]) -> Optional[str]:
    value = match.get("id")
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ValueError("id")
    return value


def _required_str(metadata: Dict[str, Any], key: str) -> str:
    value = metadata.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(key)
    return value


def _optional_str(metadata: Dict[str, Any], key: str) -> Optional[str]:
    value = metadata.get(key)
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ValueError(key)
    return value


def _optional_int(metadata: Dict[str, Any], key: str) -> Optional[int]:
    value = metadata.get(key)
    if value is None:
        return None
    return int(value)


def _parse_timestamp(value: str) -> datetime:
    timestamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if timestamp.tzinfo is None or timestamp.utcoffset() is None:
        raise ValueError("naive_timestamp")
    return timestamp


__all__ = [
    "CANONICAL_MEMORY_PROVIDER_ID_PREFIX",
    "MEMORY_VECTOR_SCHEMA_VERSION",
    "RESTRICTED_SENSITIVITY_LABELS",
    "ParsedMemoryVectorHit",
    "ParsedVectorHit",
    "build_archive_memory_vector_filter",
    "build_canonical_memory_vector_delete_filter",
    "build_default_memory_vector_filter",
    "build_ledger_memory_vector_filter",
    "build_memory_vector_metadata",
    "canonical_memory_provider_id",
    "is_tombstoned_or_deleted_metadata",
    "parse_memory_search_vector_hit",
    "parse_search_vector_hit",
    "strip_null_metadata_values",
]
