"""Aggregate-only Firestore readback for native Finish transcript receipts."""

import argparse
from datetime import datetime, timezone
import json

from google.cloud import firestore
from google.cloud.firestore_v1.base_query import FieldFilter

from database.operator_firestore import operator_firestore_database
from database.conversation_finalization_schema import FINALIZATION_JOBS_COLLECTION

PENDING = ('pending', 'pending_missing_intent_stamp')
SETTLED = ('transcript', 'empty', 'terminal_failure', 'missing_intent_stamp', 'unsupported_lane', 'missing_priority')
STATE = 'native_finish_transcript.state'
UPDATED = 'native_finish_transcript.updated_at'


def readback(client, start, end):
    jobs = client.collection(FINALIZATION_JOBS_COLLECTION)

    def count(state, filters=()):
        query = jobs.where(filter=FieldFilter(STATE, '==', state))
        for op, at in filters:
            query = query.where(filter=FieldFilter(UPDATED, op, at))
        return query.count().get()[0][0].value

    return {
        'pending': {state: count(state) for state in PENDING},
        'pending_before_window': {state: count(state, (('<', start),)) for state in PENDING},
        'settled_in_window': {state: count(state, (('>=', start), ('<', end))) for state in SETTLED},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project', required=True)
    parser.add_argument('--start', type=datetime.fromisoformat, required=True)
    parser.add_argument('--end', type=datetime.fromisoformat, required=True)
    args = parser.parse_args()
    if args.start.utcoffset() is None or args.end.utcoffset() is None:
        parser.error('both timestamps must include a timezone')
    if not args.start < args.end <= datetime.now(timezone.utc):
        parser.error('use an increasing, closed historical window')
    client = firestore.Client(project=args.project, database=operator_firestore_database(args.project))
    print(json.dumps(readback(client, args.start, args.end), sort_keys=True))


if __name__ == '__main__':
    main()
