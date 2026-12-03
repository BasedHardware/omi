"""Small, time-addressable records for bounded provider-STT wait samples."""

from datetime import datetime, timedelta, timezone
import hashlib
import math

RETENTION_DAYS = 30
TABLE = 'provider_attempt_evidence'
COLLECTION_SUFFIX = 'provider_attempt_evidence'


def document_key(job_id: object, attempt_token: object) -> str:
    """Stable private key for one job/attempt pair; raw identifiers stay out of the evidence row."""
    if not isinstance(job_id, str) or not job_id or not isinstance(attempt_token, str) or not attempt_token:
        raise ValueError('job and attempt identities are required')
    return hashlib.sha256(f'{job_id}\0{attempt_token}'.encode('utf-8')).hexdigest()


def document(
    stage: str,
    *,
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
