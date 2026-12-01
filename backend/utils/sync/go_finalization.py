"""Pin fresh ordinary sync and deliver its durable pending admission to workerd."""

import os
from urllib.parse import urlsplit

from google.auth.exceptions import GoogleAuthError
from google.cloud import firestore
import httpx

from database import users as users_db
from database._client import get_data_plane_firestore_client
from database.conversation_effect_fence import require_active_account
from models.finalization_owner import CUSTODY_FIELD, ENGINE_FIELD, EPOCH_FIELD
from utils.byok import has_byok_keys
from utils.rollout.go_finalization_admission import go_finalization_decision
from utils.sync.worker_client import identity_token


def _control_endpoint() -> tuple[str, str] | None:
    origin = os.getenv('WORKER_SYNC_FINALIZATION_CONTROL_ORIGIN', '').strip().rstrip('/')
    audience = os.getenv('WORKER_SYNC_FINALIZATION_CONTROL_AUDIENCE', '').strip()
    try:
        url = urlsplit(origin)
        if (
            url.scheme == 'https'
            and url.hostname
            and not (url.username or url.password or url.path or url.query or url.fragment)
            and audience
        ):
            return origin, audience
    except ValueError:
        pass
    return None


def allow_new_source(uid: str) -> bool:
    if _control_endpoint() is None or has_byok_keys() or go_finalization_decision(uid)[0] != 'go':
        return False
    # No extra user read on the incumbent path or for users outside the cohort.
    return not users_db.is_byok_active(uid)


def eligible_new_source(row: dict) -> bool:
    return (
        row.get('source') in ('omi', 'phone')
        and row.get('data_protection_level') in ('standard', 'enhanced')
        and row.get('status') == 'completed'
        and not any(
            row.get(field)
            for field in (
                'recording',
                'v3_derived',
                'sync_live_target',
                'sync_bridge_pending',
                'sync_merged_into',
                'capture_group',
                'deleted',
                'discarded',
                'deferred',
                'is_locked',
                'is_call',
                'calendar_event',
                'calendar_event_id',
                'photos',
            )
        )
        and 'sync_processing_hold' not in row
        and row.get('record_lane_owner') not in ('batch_live_v1', 'batch_sync_v1')
    )


def _post(origin: str, audience: str, body: dict) -> int:
    return httpx.post(
        origin + '/internal/finalization/sync-admission',
        headers={'Authorization': f'Bearer {identity_token(audience)}'},
        json=body,
        timeout=5,
        follow_redirects=False,
    ).status_code


def completed_revision(row: dict) -> bool:
    custody = row.get(CUSTODY_FIELD)
    return (
        row.get(ENGINE_FIELD) == 'go'
        and not row.get('deleted')
        and isinstance(custody, dict)
        and custody.get('status') == 'completed'
        and custody.get('fanout_status') == 'completed'
        and custody.get('go_fanout_sync_revision') == row.get('sync_content_revision')
    )


def admit_pending(uid: str, conversation_id: str, row: dict) -> bool:
    """Return true only if the same pending pin was released back to Python."""
    endpoint = _control_endpoint()
    epoch, revision = row.get(EPOCH_FIELD), row.get('sync_content_revision')
    if endpoint is None or type(epoch) is not int or epoch <= 0 or type(revision) is not int or revision <= 0:
        return False
    try:
        status = _post(
            *endpoint, dict(owner=uid, conversation=conversation_id, pending_epoch=epoch, source_revision=revision)
        )
    except (httpx.HTTPError, GoogleAuthError, RuntimeError):
        return False  # An ambiguous response never transfers custody.
    if status not in (204, 422):
        return False

    client = get_data_plane_firestore_client()
    user = client.collection('users').document(uid)
    ref = user.collection('conversations').document(conversation_id)

    @firestore.transactional
    def release(tx: firestore.Transaction) -> bool:
        require_active_account(tx, client, uid)
        if user.collection('deleted_conversations').document(conversation_id).get(transaction=tx).exists:
            return False
        current = ref.get(transaction=tx).to_dict() or {}
        if (current.get(ENGINE_FIELD), current.get(EPOCH_FIELD), current.get('sync_content_revision')) != (
            'pending',
            epoch,
            revision,
        ) or current.get(CUSTODY_FIELD) is not None:
            return False
        tx.update(ref, {ENGINE_FIELD: 'python', EPOCH_FIELD: epoch + 1})
        return True

    return release(client.transaction())
