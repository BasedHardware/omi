"""Time-addressable provider-STT attempt records with purge-safe hashed linkage."""

from datetime import datetime, timedelta, timezone
import hashlib
import math
from collections.abc import Mapping

RETENTION_DAYS = 30
TABLE = 'provider_attempt_evidence'
COLLECTION_SUFFIX = 'provider_attempt_evidence'


def document_key(job_id: object, attempt_token: object) -> str:
    """Stable private key for one job/attempt pair; raw identifiers stay out of the evidence row."""
    if not isinstance(job_id, str) or not job_id or not isinstance(attempt_token, str) or not attempt_token:
        raise ValueError('job and attempt identities are required')
    return hashlib.sha256(f'{job_id}\0{attempt_token}'.encode('utf-8')).hexdigest()


def conversation_key(owner_key: str, conversation_id: str) -> str:
    """Return a purge lookup key without retaining a raw conversation identifier."""
    return hashlib.sha256(f'{owner_key}\0{conversation_id}'.encode('utf-8')).hexdigest()


def linked_conversation_ids(job: Mapping[str, object]) -> set[str]:
    """Conversation identities used by the batch purge's job matcher."""
    item = job.get('item') or {}
    binding = job.get('projection_binding') or {}
    fallback = job.get('source_alias_fallback') or {}
    projection = job.get('projection') or {}
    if not isinstance(item, Mapping):
        item = {}
    if not isinstance(binding, Mapping):
        binding = {}
    if not isinstance(fallback, Mapping):
        fallback = {}
    if not isinstance(projection, Mapping):
        projection = {}

    candidates = [
        job.get('conversation_id'),
        item.get('conversation_id'),
        job.get('source_conversation_id'),
        binding.get('target_conversation_id'),
        projection.get('conversation_id'),
    ]
    for source in (job.get('conversation_ids'), job.get('source_conversation_ids'), fallback.get('prior_dependencies')):
        if isinstance(source, (list, tuple, set)):
            candidates.extend(source)
    capture_at = job.get('capture_at')
    if (
        binding
        and isinstance(capture_at, (int, float))
        and not isinstance(capture_at, bool)
        and math.isfinite(capture_at)
    ):
        from utils.sync.capture import chunk_identity

        owner_id = binding.get('owner_id')
        if isinstance(owner_id, str) and owner_id:
            try:
                candidates.append(
                    chunk_identity(
                        owner_id,
                        binding.get('source', 'omi'),
                        binding.get('client_device_id'),
                        binding.get('is_locked', False),
                        float(capture_at),
                    )
                )
            except (KeyError, TypeError, ValueError):
                pass
    return {value for value in candidates if isinstance(value, str) and value}


def document(
    stage: str,
    *,
    owner_key: str,
    conversation_keys: list[str],
    started_at: float,
    eligible_at: object | None,
    eligibility_source: object,
) -> dict[str, object]:
    """Build an immutable attempt-start record, retaining missing or untrusted eligibility as missing."""
    started = float(started_at)
    if not math.isfinite(started):
        raise ValueError('finite attempt start required')
    record: dict[str, object] = {
        'stage': stage,
        'owner_key': owner_key,
        'conversation_keys': sorted(set(conversation_keys)),
        'started_at': started,
        'expires_at': datetime.fromtimestamp(started, timezone.utc) + timedelta(days=RETENTION_DAYS),
    }
    if (
        eligible_at is not None
        and not isinstance(eligible_at, bool)
        and isinstance(eligible_at, (int, float))
        and math.isfinite(eligible_at)
        and eligible_at <= started
        and eligibility_source != 'eligibility_observed'
    ):
        record['eligible_at'] = float(eligible_at)
        record['eligibility_source'] = eligibility_source if isinstance(eligibility_source, str) else 'unknown'
    return record
