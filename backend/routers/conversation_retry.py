"""Transcript retry and pending responses for conversation reprocessing."""

from fastapi import HTTPException

from config.refactor_modes import default_on
from utils.conversations import transcribing_hold
from utils.conversations.v3 import policy as v3_policy


def retry_recording(uid, conversation_id, conversation, release_slot):
    """Handle Go audio before applying summary-only ownership and transcript gates."""
    if conversation.get('go_recording_state') not in ('failed', 'transcribing'):
        return None
    if not conversation.get('go_recording_session') or not default_on('GO_OWNER_RETRY'):
        return None
    from utils.batch_pipeline import go_session

    if conversation.get('legal_hold') or 'retained_without_transcription_at' in conversation:
        raise HTTPException(status_code=409, detail='Recording unavailable')
    try:
        status = go_session.owner_retry(uid, conversation_id)
    except go_session.GoAdmissionUnavailable as error:
        release_slot()
        raise HTTPException(status_code=503, detail='Recording retry unavailable') from error
    if status != 200:
        raise HTTPException(status_code=status, detail='Recording unavailable or retry limit reached')
    release_slot()
    return {
        **conversation,
        'status': 'processing',
        'home_step': 'transcribing',
        'tile_state': 'live',
        'go_recording_state': 'transcribing',
        'summary_retryable': False,
        'structured': {
            **(conversation.get('structured') or {}),
            'title': conversation.get('user_title') or 'Transcribing…',
        },
    }


def pending_transcript(conversation):
    awaiting_end_transcript = v3_policy.awaiting_end_transcript(conversation)
    if awaiting_end_transcript or transcribing_hold.retry_pending(conversation):
        pending = None if awaiting_end_transcript else transcribing_hold.retry_wire(conversation)
        if pending is None:
            raise HTTPException(
                status_code=409,
                detail={
                    'code': 'transcription_pending',
                    'message': 'Audio is awaiting transcription; summary retry cannot transcribe it',
                },
            )
        return pending
    return None
