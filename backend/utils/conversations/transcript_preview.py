"""The answer a detail request gets when the stored transcript cannot be read but the summary can.

It stays a 503, so a client that doesn't ask for the preview keeps its error handling, and it names the
few fields it shows: nothing that quotes or enriches the missing transcript may be added here.
"""

import logging

from fastapi.responses import JSONResponse

from models.conversation import Conversation
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)
FIELDS = {
    'id',
    'created_at',
    'started_at',
    'finished_at',
    'source',
    'status',
    'discarded',
    'structured',
    'apps_results',
}


def summary_only(conversation: Conversation) -> JSONResponse:
    preview = conversation.model_dump(mode='json', include=FIELDS)
    preview['transcript_unavailable'] = True
    record_fallback(
        component='conversations_v3',
        from_mode='detail_transcript',
        to_mode='detail_summary_only',
        reason='transcript_unreadable',
        outcome='degraded',
        log=logger,
    )
    return JSONResponse(
        status_code=503,
        headers={'Cache-Control': 'no-store'},
        content={'detail': 'transcript_unavailable', 'conversation': preview},
    )
