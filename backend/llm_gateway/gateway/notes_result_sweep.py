"""One bounded run of the dormant sealed notes payload cleanup."""

from datetime import datetime, timezone
import os
from typing import Any

from google.api_core.exceptions import FailedPrecondition, NotFound
from google.cloud import firestore

from database.llm_gateway_accounting import ATTEMPTS_COLLECTION
from database.firestore_retry import within
from llm_gateway.gateway.idempotency_store import idempotency_firestore_client
from llm_gateway.gateway.notes_operation_store import CLEANUP_AT_FIELD, SEALED_RESULT_FIELD

ACTIVATION_ENV = 'LLM_GATEWAY_NOTES_RESULT_SWEEP_ENABLED'
PAGE_SIZE = 500
MAX_PAGES = 4


def sweep_expired_notes_results(*, client: Any = None, now: datetime | None = None) -> int:
    """Remove due ciphertext while retaining the create-first attempt fence."""
    if os.getenv(ACTIVATION_ENV, '').strip().lower() != 'on':
        return 0
    client = client if client is not None else idempotency_firestore_client()
    cutoff = now if now is not None else datetime.now(timezone.utc)
    due = (
        client.collection(ATTEMPTS_COLLECTION)
        .where(filter=firestore.FieldFilter(CLEANUP_AT_FIELD, '<=', cutoff))
        .order_by(CLEANUP_AT_FIELD)
        .select([CLEANUP_AT_FIELD])
        .limit(PAGE_SIZE)
    )
    removed = 0
    for _ in range(MAX_PAGES):
        page = due.get(**within(10))
        for row in page:
            try:
                row.reference.update(
                    {SEALED_RESULT_FIELD: firestore.DELETE_FIELD, CLEANUP_AT_FIELD: firestore.DELETE_FIELD},
                    option=client.write_option(last_update_time=row.update_time),
                    **within(5, write=True),
                )
            except (NotFound, FailedPrecondition):
                # An erasure or concurrent writer won. A stale sweep cannot recreate the claim.
                continue
            removed += 1
        if len(page) < PAGE_SIZE:
            break
    return removed


if __name__ == '__main__':
    print(sweep_expired_notes_results())
