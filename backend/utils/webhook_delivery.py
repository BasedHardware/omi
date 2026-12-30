"""Account checks before sending to external apps, webhooks and user-selected URLs."""

import asyncio

from prometheus_client import Counter

from database.account_deletion_marker import account_deletion_blocks_user_work
from utils.executors import db_executor, run_blocking
from utils.metric_collectors import reuse_or_create

DELIVERY_CHECKS = reuse_or_create(
    Counter,
    'omi_webhook_delivery_checks_total',
    'Delivery checks by event type and result, including retries.',
    ['event_type', 'result'],
)
CHECK_AGAIN_SECONDS = 0.2
# Bind only known events. Never use a supplied webhook name directly as a label.
_CHECKS = {
    event: {result: DELIVERY_CHECKS.labels(event, result) for result in ('allowed', 'blocked', 'unavailable')}
    for event in (
        'dev_conversation',
        'dev_day_summary',
        'dev_button',
        'dev_transcript',
        'dev_audio',
        'voice_prompt',
        'conversation_ready',
        'app_conversation',
        'app_transcript',
        'app_audio',
        'app_tool',
        'app_setup',
        'mcp_oauth',
        'mcp_rpc',
        'mcp_verification',
        'page_read',
    )
}


class DeliveryBlocked(RuntimeError):
    """Stop this delivery without attributing a failure to the endpoint."""


class DeliveryCheckUnavailable(RuntimeError):
    """Retry on the delivery schedule without changing endpoint health."""


def delivery_check_for_attempt(uid: str, event_type: str):
    """Check after address resolution, including every connection fallback."""

    async def before_attempt(_last_error: Exception | None) -> None:
        await check_delivery(uid, event_type=event_type)

    return before_attempt


async def _blocked(uid: str, fresh: bool) -> bool:
    # Waiting for an outbound slot can outlast a check. Bound the read inside the slot, just before sending.
    async with asyncio.timeout(1):
        return await run_blocking(db_executor, account_deletion_blocks_user_work, uid, fresh=fresh)


async def check_delivery(uid: str, *, event_type: str, fresh: bool = True, again: bool = False) -> None:
    """``again`` reads once more after a failed read, for a sender without a quick retry of its own."""
    checks = _CHECKS.get(event_type)
    try:
        try:
            blocked = await _blocked(uid, fresh)
        except Exception:
            if not again:
                raise
            await asyncio.sleep(CHECK_AGAIN_SECONDS)
            blocked = await _blocked(uid, fresh)
    except Exception as exc:
        if checks:
            checks['unavailable'].inc()
        raise DeliveryCheckUnavailable() from exc
    if checks:
        checks['blocked' if blocked else 'allowed'].inc()
    if blocked:
        raise DeliveryBlocked()
