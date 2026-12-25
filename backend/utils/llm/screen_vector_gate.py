"""Plan barrier for company-paid screen embeddings on the desktop Gemini proxy.

An embedding of screen text may be sent to the provider only for a plan with the catalog
capability ``cloud_screen_vectors``. The answer here never depends on a header the client sent.
"""

import os

from fastapi import HTTPException

from utils.byok import get_byok_key, get_byok_uid, has_validated_byok_keys
from utils.llm.desktop_ocr_embedding import contains_document_embedding
from utils.screen_vector_entitlements import resolve_for_uid
from utils.subscription import RELEASE_PROBE_UID


class PlanUnavailable(HTTPException):
    """The account's plan could not be read, so nothing was sent."""

    def __init__(self) -> None:
        super().__init__(status_code=503, detail='plan authorization is temporarily unavailable')


def refusal_enabled() -> bool:
    return os.getenv('CLOUD_SCREEN_VECTORS_EMBED_REFUSAL_ENABLED', 'true') != 'false'


async def require_cloud_screen_vectors(uid: str) -> None:
    """Raise the typed 402 for a plan without the capability, 503 when the plan cannot be read."""
    try:
        entitlement = await resolve_for_uid(uid)
    except Exception as error:
        raise PlanUnavailable() from error
    if entitlement['capabilities']['cloud_screen_vectors']:
        return
    raise HTTPException(
        status_code=402,
        detail={
            'error': 'plan_gated',
            'plan_type': entitlement['plan_id'],
            'reason': 'ladder_pro_required',
            'trigger': 'screen_context',
            'upgrade_plan': 'operator',
        },
    )


async def refuse_unentitled_document_embedding(uid: str, action: str, body: bytes) -> None:
    """Keep document embeddings from plans without the capability, whatever headers the client sent.

    Nothing says what an embedding without a type is for, so it needs the capability too.
    """
    if not refusal_enabled() or uid == RELEASE_PROBE_UID:
        return
    if not contains_document_embedding(action, body, untyped=True):
        return
    if get_byok_key('gemini') and has_validated_byok_keys() and get_byok_uid() == uid:
        return
    await require_cloud_screen_vectors(uid)
