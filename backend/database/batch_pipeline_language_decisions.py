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
from typing import Any, Callable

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


def row(uid: str, conversation_id: str, decision: StoredDecision, now: datetime) -> dict:
    """The stored document: the decision, its TTL and the erasure keys the other batch rows carry."""
    return {
        # Erasure keys, the same fields the other batch rows carry for the owner and conversation scans.
        'owner_key': privacy_owner_key(uid),
        'conversation_id': conversation_id,
        'language': decision.language,
        'confidence': decision.confidence,
        'evidence': decision.evidence,
        'probe_seconds': decision.probe_seconds,
        'recorded_at': now,
        'expires_at': now + TTL,
    }


def record(
    view: Any,
    uid: str,
    conversation_id: str,
    decision: StoredDecision,
    *,
    conversation_ids: tuple[str, ...],
    expected_generation: int,
    reusable: Callable[[StoredDecision], bool] = lambda _: True,
    now: datetime | None = None,
) -> tuple[bool, StoredDecision]:
    """Record one decision inside a batch store transaction ``view`` (``Store.run``).

    The write is fenced like every other batch intake write: ``view.check_privacy`` re-proves, in this
    transaction, the owner's live privacy generation (an account purge advances it) and every source
    conversation's tombstone and redirect chain (a conversation purge writes the tombstone first). It
    raises ``BatchPrivacyBlocked`` and nothing is written. The document is then re-read in the same
    transaction: a live decision written meanwhile (one the caller would still ``reusable``) is kept and
    returned, never overwritten; only an absent, expired, malformed or no-longer-reusable one is replaced.
    Returns (written, the live decision).
    """
    stamp = now or datetime.now(timezone.utc)
    view.check_privacy(uid, conversation_ids=conversation_ids, expected_generation=expected_generation)
    key = document_id(uid, conversation_id)
    live = _stored(view.get_existing(TABLE, key), stamp)
    if live is not None and reusable(live):
        return False, live
    view.put(TABLE, key, row(uid, conversation_id, decision, stamp))
    return True, decision
