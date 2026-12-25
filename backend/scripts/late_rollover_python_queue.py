"""Whether anything of the late-rollover repair is still on its way through Python batch processing.

Python batch processing may be turned off (BATCH_PIPELINE_SERVING_ENABLED=false) only after ``late_rollover_python``
is off and this prints ``waiting=0``: what is left behind then never gets words. Read only, counts only. It exits with
1 while something waits::

    python -m scripts.late_rollover_python_queue --project based-hardware
"""

from __future__ import annotations

import argparse
import sys

from google.cloud import firestore

from database.batch_pipeline_store import FirestoreStore
from database.operator_firestore import operator_firestore_database
from utils.batch_pipeline.late_rollover_python import waiting


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project', required=True)
    parser.add_argument('--stage', choices=('prod', 'dev'), default='prod')
    args = parser.parse_args(argv)
    client = firestore.Client(project=args.project, database=operator_firestore_database(args.project))
    left, taken = waiting(FirestoreStore(f'batch_pipeline_{args.stage}', firestore_client=client))
    print(f'late_rollover_python waiting={left} taken={taken}')
    return 1 if left else 0


if __name__ == '__main__':
    sys.exit(main())
