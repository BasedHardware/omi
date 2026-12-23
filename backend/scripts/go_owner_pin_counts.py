#!/usr/bin/env python3
"""Count prod batch owners by engine pin (aggregate only, read-only). Run before opening Go intake.

`to_python` is a handback an operator or an old revision started and nobody finished. An idle one
is harmless: it finishes on the owner's next retry. This script only reports; whether any owner
retries and cannot finish is read from the failure counters in the runbook. Counts only, no owner id.
"""

from datetime import datetime, timezone
import json
from pathlib import Path
import sys
from types import SimpleNamespace

from google.cloud import firestore
from google.cloud.firestore_v1.base_query import FieldFilter

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from database.batch_engine_pin import owner_reference
from database.firestore_target import resolve_database_id

PROJECT = 'based-hardware'
NAMESPACE = 'batch_pipeline_prod'
PINS = ('python', 'to_go', 'go', 'to_python')


def owners_collection(client):
    # The owner-pin collection as the pin module names it, so this script adds no collection name of its own.
    return owner_reference(SimpleNamespace(client=client, namespace=NAMESPACE), 'count').parent


def counts(client) -> dict:
    owners = owners_collection(client)
    result = {}
    for pin in PINS:
        rows = owners.where(filter=FieldFilter('batch_engine', '==', pin)).count(alias='n').get()
        result[pin] = int(rows[0][0].value)
    external = owners.where(filter=FieldFilter('batch_engine', '==', 'to_python')).where(
        filter=FieldFilter('go_batch_external', '==', True)
    )
    result['to_python_external'] = int(external.count(alias='n').get()[0][0].value)
    return result


AGE_BUCKETS = (('<1h', 3600), ('1-6h', 6 * 3600), ('6-24h', 24 * 3600), ('1-3d', 3 * 86400))


def parked_ages(client, now=None) -> dict:
    """Age of each to_python owner's last write (a park or a receipt-page advance), in buckets. No ids."""
    now = now or datetime.now(timezone.utc)
    buckets = {name: 0 for name, _ in AGE_BUCKETS} | {'>3d': 0, 'with_cursor': 0}
    query = (
        owners_collection(client)
        .where(filter=FieldFilter('batch_engine', '==', 'to_python'))
        .select(['go_batch_handback_cursor'])
    )
    for doc in query.stream():
        age = (now - doc.update_time).total_seconds()
        buckets[next((name for name, limit in AGE_BUCKETS if age < limit), '>3d')] += 1
        buckets['with_cursor'] += int((doc.to_dict() or {}).get('go_batch_handback_cursor') is not None)
    return buckets


def main(client=None) -> int:
    database = resolve_database_id(PROJECT)
    print('target:', PROJECT, database, NAMESPACE)
    client = client or firestore.Client(project=PROJECT, database=database)
    result = counts(client)
    print(json.dumps(result, sort_keys=True))
    if result['to_python']:
        print('to_python age since last write:', json.dumps(parked_ages(client)))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
