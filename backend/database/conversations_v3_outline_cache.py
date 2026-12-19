"""Fit the optional, encrypted builder outline cache beside the authoritative fields on its lease."""

import json

from google.cloud import firestore

from database.conversations_v3_row_codec import HARD_DOCUMENT_LIMIT, HARD_FIELD_LIMIT
from utils.encryption import encrypt
from utils.firestore_document_size import estimate_firestore_document_bytes


def fit(uid, entries, encrypted, lease, path):
    # Leave room for ordinary lease updates between passes (timestamps, tokens and backoff fields).
    available = min(
        HARD_FIELD_LIMIT - 1,
        HARD_DOCUMENT_LIMIT - 16 * 1024 - estimate_firestore_document_bytes({**lease, 'outline_cache': ''}, path),
    )
    if len(encrypted) <= available:
        return encrypted

    # encrypt() stores base64(nonce[12] + plaintext + GCM tag[16]). JSON is ASCII with ensure_ascii=True.
    # Keep the newest entries that fit. A single oversized outline still feeds the current pass, and does
    # not evict older reusable outlines merely because it could never fit in the cache.
    remaining = (available // 4) * 3 - 28 - len('[]')
    kept = []
    for entry in reversed(entries):
        encoded = json.dumps(entry, separators=(',', ':'), default=str)
        needed = len(encoded) + bool(kept)
        if needed <= remaining:
            kept.append(encoded)
            remaining -= needed
    if not kept:
        return firestore.DELETE_FIELD
    return encrypt('[' + ','.join(reversed(kept)) + ']', uid)
