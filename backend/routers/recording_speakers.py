"""Recording-wide speaker naming."""

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException

from config.recording_speakers import enabled, RecordingLimitExceeded
from database.conversation_markers import ConversationMarkersUnavailable
from models.recording_speakers import (
    RecordingSpeakerRequest,
    RecordingSpeakerResponse,
    RecordingSpeakerConflict,
    RecordingSpeakerLimit,
)
from utils import recording_speakers
from utils.observability.speaker_edits import observe_edit
from utils.other import endpoints as auth

router = APIRouter(tags=['conversations'])


def edit(uid, conversation_id, body, background_tasks):
    if not enabled():
        raise HTTPException(409, detail='recording_speaker_rename_disabled')
    try:
        return recording_speakers.assign(uid, conversation_id, body, background_tasks)
    except RecordingLimitExceeded as error:
        raise HTTPException(413, detail='recording_speaker_limit_exceeded') from error
    except ConversationMarkersUnavailable as error:
        raise HTTPException(503, detail='Conversation temporarily unavailable') from error
    except LookupError as error:
        raise HTTPException(404, detail=str(error)) from error
    except PermissionError as error:
        raise HTTPException(402, detail='A paid plan is required to access this conversation.') from error
    except ValueError as error:
        raise HTTPException(
            409, detail={'code': 'stale_speaker', 'message': 'Speaker changed. Select the lines again.'}
        ) from error


@router.patch(
    '/v1/conversations/{conversation_id}/recording-speakers',
    response_model=RecordingSpeakerResponse,
    responses={
        409: {'model': RecordingSpeakerConflict, 'description': 'Recording rename disabled or speaker selection stale'},
        413: {'model': RecordingSpeakerLimit, 'description': 'Recording exceeds the member or segment limit'},
    },
    dependencies=[Depends(observe_edit)],
)
def assign_recording_speakers(
    conversation_id: str,
    body: RecordingSpeakerRequest,
    background_tasks: BackgroundTasks,
    uid: str = Depends(auth.get_current_user_uid),
):
    return edit(uid, conversation_id, body, background_tasks)
