"""The owner of a from-segments upload, for one of the hour's uploads."""

from collections.abc import AsyncIterator
import logging

from fastapi import Depends, Request
from redis.exceptions import RedisError

from database.redis_db import check_rate_limit, release_rate_limit
from utils.conversations.deleted_upload import RecordingTextNotStored
from utils.executors import critical_executor, run_blocking
from utils.other import endpoints
from utils.rate_limit_config import get_effective_limit

logger = logging.getLogger(__name__)

UPLOADS = 'conversations:from-segments'
REFUSED = 'conversations:from-segments-refused'


def _give_back(uid: str, expires_at_ms: int) -> None:
    try:
        allowed, _, _ = check_rate_limit(uid, REFUSED, *get_effective_limit(REFUSED))
        if allowed:
            release_rate_limit(uid, UPLOADS, expires_at_ms=expires_at_ms)
    except RedisError:
        logger.warning('Rate limit release failed policy=%s', UPLOADS)


def use_up_upload(http_request: Request) -> None:
    """From here on the request stores a text or waits for its notes, whatever it answers."""
    http_request.state.upload_used = True


async def get_uploader_uid(
    http_request: Request, uid: str = Depends(endpoints.get_current_user_uid)
) -> AsyncIterator[str]:
    """A request that only hears once more that some words are not stored doesn't use up an upload.

    Apps ask again for each such recording every hour. Thirty of them would keep every new one waiting.
    """
    expires_at_ms = await endpoints.reserve_rate_limit(uid, UPLOADS)
    try:
        yield uid
    except RecordingTextNotStored:
        if expires_at_ms is not None and not getattr(http_request.state, 'upload_used', False):
            await run_blocking(critical_executor, _give_back, uid, expires_at_ms)
        raise
