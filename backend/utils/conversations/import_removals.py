"""Finish import removals whose request died after it hid the conversation."""

import logging
from typing import Any

from database import import_removal_jobs
from database._client import get_firestore_client
from database.legal_holds import LegalHoldActive, destructive_operation_gate

logger = logging.getLogger(__name__)

# One pass runs every minute, and only an import with hundreds of entries can owe anything.
PER_PASS = 3


def _finish(job: Any, client: Any) -> str:
    owed = job.to_dict() or {}
    uid, conversation_id = str(owed['uid']), str(owed['conversation_id'])
    if not import_removal_jobs.still_hidden(uid, conversation_id, client=client):
        return 'not_ours'
    # The gate of the request that this finishes.
    with destructive_operation_gate(
        uid,
        kind='audio_conversation_deletion',
        firestore_client=client,
        peer_kinds=frozenset({'explicit_memory_deletion'}),
    ):
        return import_removal_jobs.finish(uid, conversation_id, client=client)


def finish_owed(*, client: Any = None) -> dict[str, int]:
    """One job that fails or has to wait never keeps the others back. It is looked at again in an hour."""
    client = client if client is not None else get_firestore_client()
    counts: dict[str, int] = {}
    for job in import_removal_jobs.due(client=client, limit=PER_PASS):
        try:
            outcome = _finish(job, client)
        except LegalHoldActive:
            outcome = 'stopped'
        except Exception as error:  # noqa: BLE001 - the job stays stored
            logger.warning('event=import_removal outcome=failed exc=%s', type(error).__name__)
            outcome = 'failed'
        if outcome in ('failed', 'stopped'):
            import_removal_jobs.look_later(job)
        counts[outcome] = counts.get(outcome, 0) + 1
    if counts:
        logger.info('event=import_removal counts=%s', counts)
    return counts
