"""Redis claim of one batch-arrival realtime webhook dispatch (utils/batch_pipeline/realtime_webhooks.py).

  batch_rt_webhook:{segment_id}:{part_index}  the one dispatch a projected unit part may get; SET NX, TTL 1 day

A Redis error returns False: no confirmed claim means no dispatch, so an outage cannot replay
segments to partner endpoints. The client is read off ``redis_db`` at call time, so importing
this module opens no connection.
"""

import logging

import database.redis_db as redis_db

logger = logging.getLogger(__name__)

CLAIM_TTL_SECONDS = 24 * 60 * 60


def try_claim_batch_realtime_webhook_delivery(segment_id: str, part_index: int) -> bool:
    try:
        return bool(redis_db.r.set(f'batch_rt_webhook:{segment_id}:{part_index}', '1', nx=True, ex=CLAIM_TTL_SECONDS))
    except Exception as exc:  # noqa: BLE001 - a lost claim skips one best-effort dispatch
        logger.warning('batch realtime webhook claim failed error=%s', type(exc).__name__)
        return False
