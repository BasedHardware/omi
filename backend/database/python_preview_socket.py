"""Owner-scoped opt-out from local preview for a fresh server-batch recording."""

import logging

from config.rollout_cohorts import COLLECTION, cohort_admits, rollout_environment
from database._client import get_data_plane_firestore_client
from database.batch_engine_pin import EXTERNAL_PIN, read_pin
from database.batch_pipeline_privacy import privacy_owner_key

logger = logging.getLogger(__name__)


def use_socket(uid: str, *, firestore_client=None) -> bool:
    """Read only on the persistence executor. Missing or uncertain ownership preserves admission."""
    try:
        stage = rollout_environment()
        if stage not in ('prod', 'dev'):
            return False
        client = firestore_client if firestore_client is not None else get_data_plane_firestore_client()
        # Independent of the shared ramp schema. No cached grants survive a rollback.
        control = client.collection(COLLECTION).document('python-preview-socket-' + stage)
        policy = control.get(timeout=0.3, retry=None).to_dict() or {}
        if set(policy) != {'environment', 'cohort'} or policy['environment'] != stage:
            return False
        if not isinstance(policy['cohort'], str) or not cohort_admits(uid, policy['cohort']):
            return False
        ref = client.collection('batch_pipeline_' + stage + '_owners').document(privacy_owner_key(uid))
        owner = (
            ref.get(
                field_paths=['batch_engine', 'batch_engine_epoch', EXTERNAL_PIN, 'go_batch_handback_cursor'],
                timeout=0.3,
                retry=None,
            ).to_dict()
            or {}
        )
        return (
            owner.get('batch_engine') == 'python'
            and read_pin(owner).engine == 'python'
            and owner.get(EXTERNAL_PIN, False) is False
            and 'go_batch_handback_cursor' not in owner
        )
    except Exception as exc:
        logger.warning('event=python_preview_socket outcome=lookup_failed type=%s', type(exc).__name__)
        return False
