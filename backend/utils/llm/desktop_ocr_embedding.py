"""Company-paid desktop screen-OCR embeddings, off unless ``OMI_DESKTOP_OCR_EMBED_ENABLED``.

macOS and Windows Rewind index each OCR'd frame with a Gemini
``RETRIEVAL_DOCUMENT`` embedding through the desktop proxy. With the switch off
the proxy refuses those requests from both platforms before any provider work and
Rewind keeps its local keyword search. Queries (``RETRIEVAL_QUERY``) pass.

Windows also sends task-title embeddings as ``RETRIEVAL_DOCUMENT``; those are
refused too (David, 2026-12-17: Windows desktop embedding spend is cut with OCR).
Released clients that name no platform (Windows through 1.0.35, macOS through
0.12.438) are recognized by their User-Agent. Other platforms are unchanged.
"""

import json
from collections.abc import Mapping

from fastapi import HTTPException

from config.on_demand_gates import desktop_ocr_embed_enabled
from utils.byok import get_byok_key, get_byok_uid, has_validated_byok_keys
from utils.journey_metrics_contract import resolve_client_kind_from_headers
from utils.subscription import RELEASE_PROBE_UID

EMBED_ACTIONS = frozenset({'embedContent', 'batchEmbedContents'})
DOCUMENT_TASK_TYPE = 'RETRIEVAL_DOCUMENT'
QUERY_TASK_TYPE = 'RETRIEVAL_QUERY'
OCR_EMBEDDING_DISABLED = 'cloud_ocr_embedding_disabled'
GATED_PLATFORMS = frozenset({'macos', 'windows'})
GATED_CLIENT_KINDS = frozenset({'desktop_macos', 'desktop_windows'})


def _embedding_items(action: str, body: bytes) -> list[dict[str, object]]:
    """The embedding requests in the body, or none when it is not a well-formed embedding request."""
    if action not in EMBED_ACTIONS:
        return []
    try:
        payload = json.loads(body)
    except (TypeError, ValueError):
        return []
    if not isinstance(payload, dict):
        return []
    items = payload.get('requests') if action == 'batchEmbedContents' else [payload]
    if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
        return []
    return items


def _task_types(item: dict[str, object]) -> list[object]:
    """What the item says it is, in both spellings the gateway takes, trimmed and in one case."""
    types = [item[key] for key in ('taskType', 'task_type') if item.get(key) is not None]
    return [value.strip().upper() if isinstance(value, str) else value for value in types]


def contains_document_embedding(action: str, body: bytes) -> bool:
    """Whether any embedding in the request may index a document, in every spelling the proxy forwards.

    The gateway splits a mixed batch by type, so one document is enough. A type that is not text (the
    provider also takes enum numbers) counts as a document.
    """
    return any(
        value == DOCUMENT_TASK_TYPE or not isinstance(value, str)
        for item in _embedding_items(action, body)
        for value in _task_types(item)
    )


def only_search_queries(action: str, body: bytes) -> bool:
    """Whether every embedding in the request says it is a search query. One without a type does not."""
    return all(set(_task_types(item)) == {QUERY_TASK_TYPE} for item in _embedding_items(action, body))


def _from_gated_desktop(headers: Mapping[str, str]) -> bool:
    platform = headers.get('X-Omi-Client-Platform', '').strip().lower()
    if platform:
        return platform in GATED_PLATFORMS
    return resolve_client_kind_from_headers(headers) in GATED_CLIENT_KINDS


def refuse_company_paid_ocr_embedding(uid: str, action: str, body: bytes, headers: Mapping[str, str]) -> None:
    """Raise the typed 402 for a company-paid OCR document embedding while the switch is off.

    A 402 is a settled no-retry answer: macOS defers the batch as an expected
    product state and Windows' embedding client throws it without retrying. The proxy adds ``X-Omi-Retryable: false``. A validated Gemini BYOK key pays its own way
    and the release probe proves the provider path.
    """
    if desktop_ocr_embed_enabled() or uid == RELEASE_PROBE_UID or not _from_gated_desktop(headers):
        return
    if not contains_document_embedding(action, body):
        return
    if get_byok_key('gemini') and has_validated_byok_keys() and get_byok_uid() == uid:
        return
    raise HTTPException(status_code=402, detail={'error': 'plan_gated', 'reason': OCR_EMBEDDING_DISABLED})
