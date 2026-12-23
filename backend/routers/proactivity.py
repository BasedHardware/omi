"""Compatibility stubs for the retired v2 proactivity producers.

# LIFECYCLE: one-time
# DELETE-AFTER: the proactivity ledger/budget retirement follow-up (one release
# after this PR): the real-time mentor and commitment follow-up producers were
# deleted, and these routes stay only so already-shipped app/desktop clients
# keep decoding responses instead of erroring during the compat window. Remove
# the routes, then the ledger, budget authority, redis and flags.

The feed always reports `enabled=false` with no items, and outcomes are a
recorded no-op, matching the wire contract the released clients were built
against.
"""

import logging
from typing import Annotated

from fastapi import APIRouter, Depends

from models.proactivity import ProactivityOutcomeRequest, ProactivityOutcomeResponse
from utils.other import endpoints as auth

router = APIRouter()
logger = logging.getLogger(__name__)
Owner = Annotated[str, Depends(auth.with_rate_limit(auth.get_current_user_uid, 'proactivity:api'))]


@router.post(
    '/v1/proactivity/items/{item_id}/outcomes',
    response_model=ProactivityOutcomeResponse,
    operation_id='record_proactivity_outcome',
    deprecated=True,
)
def record_proactivity_outcome(item_id: str, data: ProactivityOutcomeRequest, uid: Owner):
    del data, uid  # Accepted and acknowledged; no producer items remain to record against.
    return ProactivityOutcomeResponse(item_id=item_id, recorded=False, acted_24h=False, negative=False)
