"""Recheck a parked file's policy without receiving audio or issuing a receipt."""

from datetime import datetime, timedelta, timezone
from math import isfinite
from typing import TYPE_CHECKING, TypeGuard

from prometheus_client import Counter
from pydantic import BaseModel, ConfigDict, StrictBool, StrictInt, field_validator, model_validator

from config.capture_retention import RETAINED_AT
from config.record_wal_duplicate import MERGE_PLAN_FIELD, has_duplicate_custody
from config.recorded_time_tolerances import CLOCK_SKEW_SECONDS
from database import late_rollover_reads, record_repair_hold, record_resume_reads
from database.batch_engine_pin import requires_python_byok
from database.batch_pipeline_privacy import BatchPrivacyBlocked, read_batch_owner_snapshot

if TYPE_CHECKING:
    from database.batch_pipeline_store import FirestoreTransaction


resume_checks = Counter(
    'omi_record_wal_handoff_resume_check_total',
    'Permission checks for a parked phone recording. allowed_unset: allowed though the account never chose a cloud '
    'sync setting, because the park had no stored reason. unset: refused for that missing choice',
    ['result'],
)


def _valid(key: object) -> TypeGuard[str]:
    return (
        isinstance(key, str)
        and key.strip() == key
        and key not in ('', '.', '..', '-')
        and '/' not in key
        and len(key.encode()) <= 256
    )


class ResumeCheck(BaseModel):
    model_config = ConfigDict(extra='forbid')
    # Only legacy waits with no stored reason may omit the card. Explicit invalid IDs still fail validation.
    conversation_id: str = ''
    recording_session_id: str
    # The app parked this file under a build that kept no reason. Never sent for a known privacy refusal.
    no_stored_reason: StrictBool = False
    audio_start_ms: StrictInt | None = None
    audio_end_ms: StrictInt | None = None

    @model_validator(mode='after')
    def require_target(self):
        if self.conversation_id:
            if self.audio_start_ms is not None or self.audio_end_ms is not None:
                raise ValueError('Unexpected interval')
        elif not (
            self.no_stored_reason
            and self.audio_start_ms is not None
            and self.audio_end_ms is not None
            and 0 < self.audio_start_ms < self.audio_end_ms < 253402300800000
        ):
            raise ValueError('Missing recording interval')
        return self

    @field_validator('conversation_id', 'recording_session_id')
    @classmethod
    def valid_id(cls, key: str) -> str:
        if not _valid(key):
            raise ValueError('Invalid recording key')
        return key


def _binding(view: 'FirestoreTransaction', uid: str, sid: object) -> str | None:
    if not _valid(sid) or view.read_budget is None:
        return None
    ref = view.client.collection('users').document(uid).collection('recording_sessions').document(sid)
    data = ref.get(transaction=view.transaction, timeout=view.read_budget.timeout(2), retry=None).to_dict() or {}
    cid = data.get('conversation_id')
    if (
        data.get('uid') == uid
        and data.get('recording_session_id') == sid
        and data.get('lifecycle_phase') == 'completed'
        and not data.get('mapping_conflict')
        and _valid(cid)
    ):
        return cid
    return None


def _eligible(row: dict, uid: str, cid: str) -> bool:
    return (
        row.get('id') == cid
        and row.get('owner_id', uid) == uid
        and row.get('uid', uid) == uid
        and row.get('record_lane_owner') == 'batch_live_v1'
        and row.get('private_cloud_sync_enabled') is True
        and row.get('record_audio_closed') is True
        and RETAINED_AT not in row
        # A separately saved original leaves the recording as it was, so its sibling files may still retry.
        and not has_duplicate_custody(row)
        and not any(
            row.get(key)
            for key in (
                'deleted',
                'discarded',
                'is_locked',
                'deferred',
                'uses_custom_stt',
                'sync_merged_into',
                'sync_merged_from',
                'record_audio_removal_pending',
                'merge_job_id',
                MERGE_PLAN_FIELD,
            )
        )
    )


def may_resume(view: 'FirestoreTransaction', uid: str, body: ResumeCheck) -> bool:
    """Advisory permission to retry. The upload still runs all normal checks."""
    try:
        result = _decide(view, uid, body)
    except BatchPrivacyBlocked:
        resume_checks.labels('refused').inc()
        raise
    resume_checks.labels(result).inc()
    return result.startswith('allowed')


def _sealed_end(uid: str, cid: str, card: dict) -> float | None:
    """A provisional end or an old seal while another upload is pending cannot establish separation."""
    if (
        card.get('status') != 'completed'
        or card.get('record_audio_closed') is not True
        or 'record_sealed_at' not in card
        or RETAINED_AT in card
        or record_repair_hold.suppress_transition(uid, cid)
        or any(card.get(key) for key in record_resume_reads.UNSETTLED_FIELDS)
    ):
        return None
    finish = card.get('finished_at')
    if not isinstance(finish, datetime) or not finish.tzinfo or finish.timestamp() <= 0:
        return None
    latest = finish.timestamp()
    for field in record_resume_reads.AUDIO_END_FIELDS:
        if field not in card:
            continue
        value = card[field]
        if isinstance(value, datetime) and value.tzinfo:
            value = value.timestamp()
        if (type(value) is not int and type(value) is not float) or not isfinite(value) or value <= 0:
            return None
        if field == 'record_sealed_at' and value < finish.timestamp():
            return None
        latest = max(latest, value)
    return latest


def _isolated_interval(view: 'FirestoreTransaction', uid: str, first: str, row: dict, body: ResumeCheck) -> bool:
    """A closed first card can have an overstated end. Rule out its neighbours in the same snapshot."""
    start, end = row.get('started_at'), row.get('finished_at')
    if not isinstance(start, datetime) or not isinstance(end, datetime) or not start.tzinfo or not end.tzinfo:
        return False
    if body.audio_start_ms is None or body.audio_end_ms is None or view.read_budget is None:
        return False
    epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
    left = epoch + timedelta(milliseconds=body.audio_start_ms)
    right = epoch + timedelta(milliseconds=body.audio_end_ms)
    if not start < left < right < end:
        return False
    margin = timedelta(seconds=CLOCK_SKEW_SECONDS)
    low, high = left - margin, right + margin
    args = view.client, view.transaction, uid
    timeout = view.read_budget.timeout
    if record_resume_reads.touching_cards(*args, low, high, timeout(2)) != [first]:
        return False
    # Include open cards back to the longest phone recording, as in late_rollover.compare.
    nearby = record_resume_reads.nearby_cards(*args, low - timedelta(hours=12), high, timeout(2))
    if len(nearby) >= record_resume_reads.NEARBY_LIMIT:
        return False
    for cid, card in nearby:
        if cid == first:
            continue
        latest = _sealed_end(uid, cid, card)
        if latest is None or latest >= low.timestamp():
            return False
    markers = late_rollover_reads.deletions_since(
        view.client, uid, low, transaction=view.transaction, timeout=timeout(2)
    )
    # A marker has no reliable end. Only a known later start can rule it out.
    return markers is not None and all(
        not marker.get('has_merged_sources')
        and isinstance(marker.get('started_at'), datetime)
        and marker['started_at'] > high
        for marker in markers
    )


def _decide(view: 'FirestoreTransaction', uid: str, body: ResumeCheck) -> str:
    sid, cid = body.recording_session_id, body.conversation_id
    first = _binding(view, uid, sid)
    if not cid:
        # Never guess a target from the time of the audio. A missing binding is inconclusive, not a denial.
        if not first:
            raise LookupError('Recording binding unavailable')
        cid = first
    if not first:
        return 'refused'
    authority = {}
    read_batch_owner_snapshot(
        view.client,
        view.transaction,
        uid,
        conversation_ids=(first, cid),
        expected_generation=None,
        snapshots=authority,
        read_budget=view.read_budget,
    )
    user = authority['user']
    # Require a deliberate re-enable, even on accounts that default to on. The exception is a park with no stored
    # reason: ordinary uploads treat a missing choice as on. Only a missing field qualifies. No writer removes the
    # field, so an account that turned sync off always holds an explicit false.
    # See docs/listen_pusher_pipeline/changes/2026-12-23-retry-check-saved-original.md.
    unset = 'private_cloud_sync_enabled' not in user
    if unset and not body.no_stored_reason:
        return 'unset'
    allowed = 'allowed_unset' if unset else 'allowed'
    if (
        not (unset or user['private_cloud_sync_enabled'] is True)
        or user.get('uses_custom_stt')
        or user.get('stt_byok_enabled')
        or requires_python_byok(user)
    ):
        return 'refused'
    rows = authority['conversations']
    if not body.conversation_id and _sealed_end(uid, first, rows[first]) is None:
        raise LookupError('Recording seal unavailable')
    if not all(_eligible(rows[key], uid, key) for key in {first, cid}):
        return 'refused'
    origin, target = rows[first], rows[cid]
    if not body.conversation_id and any(
        origin.get(key) for key in ('deleted_spans', 'send_blocked_spans', 'v3_audio_erased', 'v3_audio_purge_pending')
    ):
        return 'refused'
    if not body.conversation_id and not _isolated_interval(view, uid, first, origin, body):
        raise LookupError('Recording interval is ambiguous')
    initial = origin.get('external_data') or {}
    current = target.get('external_data') or {}
    if not isinstance(initial, dict) or not isinstance(current, dict) or initial.get('recording_session_id') != sid:
        return 'refused'
    if first == cid:
        return allowed
    same_recording = (
        initial.get('recording_origin_id') == current.get('recording_origin_id') == sid
        and origin.get('source')
        and origin.get('source') == target.get('source')
        and origin.get('client_device_id')
        and origin.get('client_device_id') == target.get('client_device_id')
        and _binding(view, uid, current.get('recording_session_id')) == cid
    )
    return allowed if same_recording else 'refused'
