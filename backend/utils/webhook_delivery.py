"""Account checks for webhook and voice prompt delivery."""

import asyncio

from database.account_deletion_marker import account_deletion_blocks_user_work
from utils.executors import db_executor, run_blocking


class DeliveryBlocked(RuntimeError):
    """Stop this delivery without attributing a failure to the endpoint."""


class DeliveryCheckUnavailable(RuntimeError):
    """Retry on the delivery schedule without changing endpoint health."""


async def check_delivery(uid: str, *, fresh: bool = True) -> None:
    try:
        # Waiting for a webhook slot can outlast a check. Bound the read inside the slot, just before POST.
        async with asyncio.timeout(1):
            blocked = await run_blocking(db_executor, account_deletion_blocks_user_work, uid, fresh=fresh)
    except Exception as exc:
        raise DeliveryCheckUnavailable() from exc
    if blocked:
        raise DeliveryBlocked()
