"""One sticky multilingual audio-LID decision per (owner, conversation), for seven days.

Sync intake reads it once per upload before probing and reuses it instead of paying the vendor
again. Only a decision that routes multilingual is ever stored; a Parakeet-safe answer is never
reused (every such unit keeps its own probe). The document id is derived from the owner and
conversation. The body holds the language code, confidence, evidence, probe length and two
timestamps, plus the same erasure keys the other batch rows carry: ``owner_key`` (the hashed
privacy owner key that account erasure scans) and ``conversation_id`` (what conversation erasure
matches). ``expires_at`` is the TTL field ``deploy/batch-pipeline/language-decision-retention.json``
declares.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import math
from typing import Any

from google.api_core.exceptions import AlreadyExists

from database.batch_pipeline_privacy import privacy_owner_key
from database.document_ids import document_id_from_seed

TABLE = 'language_decisions'
TTL = timedelta(days=7)
TIMEOUT_SECONDS = 5.0
EVIDENCE = frozenset({'audio_lid'})  # only a confident vendor answer is ever recorded


@dataclass(frozen=True)
class StoredDecision:
    language: str
    confidence: float
    evidence: str
    probe_seconds: float | None


@dataclass(frozen=True)
class ReadResult:
    live: StoredDecision | None
    exists: bool  # a document is present, live or not (an expired one is replaced, never created)


def document_id(uid: str, conversation_id: str) -> str:
    return document_id_from_seed(f'user:{uid}:batch_language_decision:{conversation_id}')


def _reference(client: Any, namespace: str, uid: str, conversation_id: str):
    return client.collection(f'{namespace}_{TABLE}').document(document_id(uid, conversation_id))


def _finite(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def storable(language, confidence, evidence, probe_seconds) -> StoredDecision | None:
    """A probe-answered decision in the stored shape, or None (unavailable, 'und' or malformed answers never stick)."""
    if (
        not isinstance(language, str)
        or not 2 <= len(language) <= 3
        or not language.isascii()
        or not language.isalpha()
        or language == 'und'
        or not _finite(confidence)
        or not 0 <= confidence <= 1
        or evidence not in EVIDENCE
        or not (probe_seconds is None or _finite(probe_seconds) and probe_seconds >= 0)
    ):
        return None
    return StoredDecision(
        language, float(confidence), evidence, None if probe_seconds is None else float(probe_seconds)
    )


def _stored(row: Any, now: datetime) -> StoredDecision | None:
    """The row's decision while it is unexpired and well formed; anything else is a miss."""
    if not isinstance(row, dict):
        return None
    expires_at = row.get('expires_at')
    if not isinstance(expires_at, datetime) or expires_at.tzinfo is None or expires_at <= now:
        return None
    return storable(row.get('language'), row.get('confidence'), row.get('evidence'), row.get('probe_seconds'))


def read(client: Any, namespace: str, uid: str, conversation_id: str, *, now: datetime | None = None) -> ReadResult:
    """One point read; no query, no retry."""
    snapshot = _reference(client, namespace, uid, conversation_id).get(timeout=TIMEOUT_SECONDS, retry=None)
    if not snapshot.exists:
        return ReadResult(None, False)
    return ReadResult(_stored(snapshot.to_dict(), now or datetime.now(timezone.utc)), True)


def record(
    client: Any,
    namespace: str,
    uid: str,
    conversation_id: str,
    decision: StoredDecision,
    *,
    replace: bool,
    now: datetime | None = None,
) -> bool:
    """Write one decision; False when a concurrent upload created it first (nothing is overwritten).

    ``replace`` is the caller's read: an absent document is created (create-only), an expired or
    malformed one is replaced.
    """
    stamp = now or datetime.now(timezone.utc)
    body = {
        # Erasure keys, the same fields the other batch rows carry for the owner and conversation scans.
        'owner_key': privacy_owner_key(uid),
        'conversation_id': conversation_id,
        'language': decision.language,
        'confidence': decision.confidence,
        'evidence': decision.evidence,
        'probe_seconds': decision.probe_seconds,
        'recorded_at': stamp,
        'expires_at': stamp + TTL,
    }
    reference = _reference(client, namespace, uid, conversation_id)
    if replace:
        reference.set(body, timeout=TIMEOUT_SECONDS, retry=None)
        return True
    try:
        reference.create(body, timeout=TIMEOUT_SECONDS, retry=None)
    except AlreadyExists:
        return False
    return True
