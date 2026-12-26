"""The owner of a from-segments upload, for one of the hour's uploads."""

from collections.abc import AsyncIterator
import logging

from fastapi import Depends
from redis.exceptions import RedisError

from database.redis_db import check_rate_limit, release_rate_limit
from utils.conversations.deleted_upload import RecordingTextNotStored
from utils.executors import critical_executor, run_blocking
from utils.other.endpoints import get_current_user_uid, with_rate_limit
from utils.rate_limit_config import get_effective_limit

logger = logging.getLogger(__name__)

UPLOADS = 'conversations:from-segments'
REFUSED = 'conversations:from-segments-refused'


def _give_back(uid: str) -> None:
    try:
        allowed, _, _ = check_rate_limit(uid, REFUSED, *get_effective_limit(REFUSED))
        if allowed:
            release_rate_limit(uid, UPLOADS)
    except RedisError:
        logger.warning('Rate limit release failed policy=%s', UPLOADS)


async def get_uploader_uid(uid: str = Depends(with_rate_limit(get_current_user_uid, UPLOADS))) -> AsyncIterator[str]:
    """A text refused before it was stored doesn't use up an upload.

    Apps ask again for each one every hour. Thirty of them would keep every new recording waiting.
    """
    try:
        yield uid
    except RecordingTextNotStored as refusal:
        if not refusal.was_stored:
            await run_blocking(critical_executor, _give_back, uid)
        raise
