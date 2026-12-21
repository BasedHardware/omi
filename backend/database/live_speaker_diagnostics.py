"""Bound optional live speaker metadata before it joins the conversation commit."""

import logging

from google.cloud import firestore

import config.owner_recognition_diagnostics as owner_diagnostics
import config.speaker_match_scores as match_scores
import utils.firestore_document_size as document_size
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)


def merge_owner_diagnostics(payload: dict, current: dict, path=None) -> None:
    """Optional plaintext metadata; existing content commits must win every size/fault race."""
    if owner_diagnostics.FIELD not in payload:
        return
    try:
        value = owner_diagnostics.merge(current.get(owner_diagnostics.FIELD), payload.pop(owner_diagnostics.FIELD))
        if value:
            for row in value.get('live', []):
                if row.get('scores_generated'):
                    scores = payload.get(match_scores.FIELD, current.get(match_scores.FIELD))
                    row['scores'] = 'present' if scores and scores is not firestore.DELETE_FIELD else 'absent'
            value = owner_diagnostics.normalize(value)
            candidate = {**current, **payload, owner_diagnostics.FIELD: value}
            if (
                document_size.estimate_firestore_document_bytes(candidate, path if isinstance(path, str) else None)
                <= 900 * 1024
            ):
                payload[owner_diagnostics.FIELD] = value
    except Exception:
        payload.pop(owner_diagnostics.FIELD, None)
        record_fallback(
            component='other', from_mode='none', to_mode='none', reason='other', outcome='degraded', log=logger
        )
