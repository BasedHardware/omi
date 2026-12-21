"""Bound paid provider attempts across gateway replicas, retries and fallbacks."""

import hashlib
import os
import re

from prometheus_client import Counter
from redis.exceptions import RedisError

from database.redis_connection import create_bounded_redis_client
from llm_gateway.gateway.errors import GatewayInvalidRequestError
from utils.executors import db_executor, run_blocking
from utils.llm import margin_attribution

DECISIONS = Counter('llm_gateway_conversation_cap_total', 'Paid attempt admission decisions', ['outcome'])
# A fixed expiry from the first call permits later legitimate regeneration.
# Never extend it on a denial. No prompt, account or conversation text in Redis.
RESERVE = """
local n = redis.call('INCR', KEYS[1])
if n == 1 then redis.call('EXPIRE', KEYS[1], 21600) end
return n
"""


def budget_for(uid: str | None, lane: str, conversation: str | None, messages: list) -> tuple[str, int] | None:
    if not uid or lane not in margin_attribution.LANES:
        return None
    if os.getenv('LLM_CONVERSATION_CAP_ENABLED', 'true').strip().lower() == 'false':
        return None
    if lane == 'omi:auto:conversation-v3-outline':
        # Both outline formats include this same first recording-clock anchor.
        # Revisions change the tail, background context, speakers and cache prefix.
        text = next((m.get('content') for m in messages if m.get('role') == 'user'), None)
        match = (
            re.search(r'(?:^|\n)Transcript:\n\[L1 (\d\d:\d\d)\] [^\n]*?: ([^\n]+)', text)
            if isinstance(text, str)
            else None
        )
        if not match:
            return None
        # A backfill can cover multiple days with the same local clock.
        scope, limit = f'stretch:{match[1]}:{match[2].strip()}', 6
    elif conversation and re.fullmatch('[0-9a-f]{64}', conversation):
        scope, limit = 'notes:' + conversation, 24
    else:
        return None  # Old summary callers lack an identity. Never pool an entire account.
    digest = hashlib.sha256(f'{uid}\0{scope}'.encode()).hexdigest()
    return 'gateway:conversation-cap:' + digest, limit


def _reserve(key: str) -> int:
    return create_bounded_redis_client(0.2).eval(RESERVE, 1, key)


async def admit(budget: tuple[str, int] | None) -> None:
    if budget is None:
        return
    key, limit = budget
    try:
        used = await run_blocking(db_executor, _reserve, key)
    except (RedisError, OSError, ValueError, TypeError):
        # The cost guard must not turn a Redis outage into a notes outage.
        DECISIONS.labels('unavailable').inc()
        return
    if used > limit:
        DECISIONS.labels('denied').inc()
        raise GatewayInvalidRequestError(
            'conversation provider attempt limit reached', param='conversation_cap', rejection_reason='conversation_cap'
        )
    DECISIONS.labels('allowed').inc()
