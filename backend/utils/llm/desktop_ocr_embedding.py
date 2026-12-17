"""Company-paid desktop screen-OCR embeddings, off unless ``OMI_DESKTOP_OCR_EMBED_ENABLED``.

macOS Rewind indexes each OCR'd frame with a Gemini ``RETRIEVAL_DOCUMENT``
embedding through the desktop proxy; on macOS nothing else sends that task type
(queries use ``RETRIEVAL_QUERY``, task-dedup embeddings are untyped). With the
switch off the proxy refuses those requests before any provider work and Rewind
keeps its local keyword search.

Windows and Linux also send task-title embeddings as ``RETRIEVAL_DOCUMENT``, so
their requests are never refused here until the client marks OCR traffic itself.
"""

import json
from collections.abc import Mapping

from fastapi import HTTPException

from config.on_demand_gates import desktop_ocr_embed_enabled
from utils.byok import get_byok_key, get_byok_uid, has_validated_byok_keys
from utils.subscription import RELEASE_PROBE_UID

EMBED_ACTIONS = frozenset({'embedContent', 'batchEmbedContents'})
DOCUMENT_TASK_TYPE = 'RETRIEVAL_DOCUMENT'
OCR_EMBEDDING_DISABLED = 'cloud_ocr_embedding_disabled'


def ocr_document_embedding(action: str, body: bytes) -> bool:
    """Whether every embedding in the request indexes a document."""
    if action not in EMBED_ACTIONS:
        return False
    try:
        payload = json.loads(body)
    except (TypeError, ValueError):
        return False
    if not isinstance(payload, dict):
        return False
    items = payload.get('requests') if action == 'batchEmbedContents' else [payload]
    if not isinstance(items, list) or not items:
        return False
    return all(isinstance(item, dict) and item.get('taskType') == DOCUMENT_TASK_TYPE for item in items)


def refuse_company_paid_ocr_embedding(uid: str, action: str, body: bytes, headers: Mapping[str, str]) -> None:
    """Raise the typed 402 for a company-paid OCR document embedding while the switch is off.

    A 402 is macOS's settled no-retry answer: it defers the batch as an expected
    product state. The proxy adds ``X-Omi-Retryable: false``. A validated Gemini BYOK key pays its own way
    and the release probe proves the provider path.
    """
    if desktop_ocr_embed_enabled() or uid == RELEASE_PROBE_UID or headers.get('X-Omi-Client-Platform') != 'macos':
        return
    if not ocr_document_embedding(action, body):
        return
    if get_byok_key('gemini') and has_validated_byok_keys() and get_byok_uid() == uid:
        return
    raise HTTPException(status_code=402, detail={'error': 'plan_gated', 'reason': OCR_EMBEDDING_DISABLED})
