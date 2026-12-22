#!/usr/bin/env python3
"""Count prod batch owners by engine pin (aggregate only, read-only). Run before opening Go intake.

`to_python` is a handback an operator or an old revision started and nobody finished. Opening
requires it to be zero, or each owner explained. Prints counts only, never an owner id.
"""

import json
from pathlib import Path
import sys

from google.cloud import firestore
from google.cloud.firestore_v1.base_query import FieldFilter

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from database.firestore_target import resolve_database_id

PROJECT = 'based-hardware'
COLLECTION = 'batch_pipeline_prod_owners'
PINS = ('python', 'to_go', 'go', 'to_python')


def counts(client) -> dict:
    owners = client.collection(COLLECTION)
    result = {}
    for pin in PINS:
        rows = owners.where(filter=FieldFilter('batch_engine', '==', pin)).count(alias='n').get()
        result[pin] = int(rows[0][0].value)
    external = owners.where(filter=FieldFilter('batch_engine', '==', 'to_python')).where(
        filter=FieldFilter('go_batch_external', '==', True)
    )
    result['to_python_external'] = int(external.count(alias='n').get()[0][0].value)
    return result


def main(client=None) -> int:
    database = resolve_database_id(PROJECT)
    print('target:', PROJECT, database, COLLECTION)
    client = client or firestore.Client(project=PROJECT, database=database)
    result = counts(client)
    print(json.dumps(result, sort_keys=True))
    print('OPEN_BLOCKED: to_python is not zero' if result['to_python'] else 'to_python: 0')
    return 1 if result['to_python'] else 0


if __name__ == '__main__':
    raise SystemExit(main())
