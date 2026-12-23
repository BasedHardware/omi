"""Recheck a parked file's policy without receiving audio or issuing a receipt."""

from typing import TYPE_CHECKING, TypeGuard

from prometheus_client import Counter
from pydantic import BaseModel, ConfigDict, field_validator

from config.capture_retention import RETAINED_AT
from config.record_wal_duplicate import MERGE_PLAN_FIELD, has_duplicate_custody
from database.batch_engine_pin import requires_python_byok
from database.batch_pipeline_privacy import BatchPrivacyBlocked, read_batch_owner_snapshot

if TYPE_CHECKING:
    from database.batch_pipeline_store import FirestoreTransaction


resume_checks = Counter(
    'omi_record_wal_handoff_resume_check_total',
    'Permission checks for a parked phone file: allowed, refused, or unset (cloud sync was never chosen, so refused)',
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
    conversation_id: str
    recording_session_id: str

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


def may_resume(view: 'FirestoreTransaction', uid: str, body: ResumeCheck) -> dict[str, bool]:
    """Advisory permission to retry. The upload still runs all normal checks."""
    try:
        result = _decide(view, uid, body)
    except BatchPrivacyBlocked:
        resume_checks.labels('refused').inc()
        raise
    resume_checks.labels(result).inc()
    # The app must not record this as the recording's own final answer.
    return {'allowed': False, 'unset': True} if result == 'unset' else {'allowed': result == 'allowed'}


def _decide(view: 'FirestoreTransaction', uid: str, body: ResumeCheck) -> str:
    sid, cid = body.recording_session_id, body.conversation_id
    first = _binding(view, uid, sid)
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
    if 'private_cloud_sync_enabled' not in user:
        return 'unset'
    # Require a deliberate re-enable, even on accounts that default to on.
    if (
        user.get('private_cloud_sync_enabled') is not True
        or user.get('uses_custom_stt')
        or user.get('stt_byok_enabled')
        or requires_python_byok(user)
    ):
        return 'refused'
    rows = authority['conversations']
    if not all(_eligible(rows[key], uid, key) for key in {first, cid}):
        return 'refused'
    origin, target = rows[first], rows[cid]
    initial = origin.get('external_data') or {}
    current = target.get('external_data') or {}
    if not isinstance(initial, dict) or not isinstance(current, dict) or initial.get('recording_session_id') != sid:
        return 'refused'
    if first == cid:
        return 'allowed'
    same_recording = (
        initial.get('recording_origin_id') == current.get('recording_origin_id') == sid
        and origin.get('source')
        and origin.get('source') == target.get('source')
        and origin.get('client_device_id')
        and origin.get('client_device_id') == target.get('client_device_id')
        and _binding(view, uid, current.get('recording_session_id')) == cid
    )
    return 'allowed' if same_recording else 'refused'
