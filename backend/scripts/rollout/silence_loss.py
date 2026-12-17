# LIFECYCLE: permanent
"""Read-only Firestore reconciliation for the mobile silence trial. Emit aggregates only."""

import argparse
import json
import os
import time

from google.cloud import firestore
from google.cloud.firestore_v1.base_query import FieldFilter

from database.batch_pipeline_store import is_terminal_empty
from database.firestore_target import PROD_PROJECT, resolve_database_id
from utils.batch_pipeline.held_terminal import assignment_held_without_recovery, held_without_recovery

PAGE_SIZE = 250
MAX_PAGES = 8000
ARMS = ('control', 'treatment', 'unknown')
JOB_FIELDS = (
    'silence_arm',
    'silence_admitted_at',
    'state',
    'recovery_state',
    'recovery',
    'dead_letter_reason',
    'measured_held_vad_speech_seconds',
    'result',
    'policy_parts.recovery',
    'speech_redrive',
    'terminal_disposition',
    'silence_disposition',
)


def outcome(job, result):
    if is_terminal_empty(job):
        return 'delivered'
    if held_without_recovery(job) or assignment_held_without_recovery(job, result):
        return 'lost'
    if job.get('state') == 'committed' and result.get('projection_state') == 'completed':
        return 'delivered'
    return 'pending'


def summarize(rows):
    # Document ID is the segment ID. A retry updates that same document.
    units = {}
    for segment, job, result in rows:
        arm = job.get('silence_arm')
        units[segment] = (arm if arm in ARMS else 'unknown', outcome(job, result))
    report = {}
    for arm in ARMS:
        states = [status for label, status in units.values() if label == arm]
        admitted, lost, pending = len(states), states.count('lost'), states.count('pending')
        report[arm] = dict(
            admitted=admitted,
            terminal_unrecovered=lost,
            pending=pending,
            fraction=lost / admitted if admitted and not pending else None,
        )
    trip = any(row['terminal_unrecovered'] * 500 > row['admitted'] for row in report.values())
    incomplete = report['unknown']['admitted'] or any(report[a]['fraction'] is None for a in ARMS[:2])
    return {'arms': report, 'decision': 'TRIP' if trip else 'HOLD' if incomplete else 'CLEAN'}


def cohort(client, namespace, start, end):
    # Page by immutable admission time and document ID. Read the current result
    # by the same ID, with no time filter on recovery or projection.
    query = (
        client.collection(f'{namespace}_jobs')
        .where(filter=FieldFilter('silence_admitted_at', '>=', start))
        .where(filter=FieldFilter('silence_admitted_at', '<', end))
        .order_by('silence_admitted_at')
        .order_by('__name__')
        .select(JOB_FIELDS)
        .limit(PAGE_SIZE)
    )
    results = client.collection(f'{namespace}_results')

    @firestore.transactional
    def page(transaction, cursor):
        window = query.start_after(cursor) if cursor else query
        jobs = list(window.stream(transaction=transaction))
        refs = [results.document(doc.id) for doc in jobs if doc.get('state') == 'committed']
        receipts = {}
        if refs:
            receipts = {
                doc.id: doc.to_dict()
                for doc in client.get_all(
                    refs, field_paths=['projection.state', 'projection_state'], transaction=transaction
                )
                if doc.exists
            }
        return jobs, receipts

    cursor = None
    for _ in range(MAX_PAGES):
        jobs, receipts = page(client.transaction(read_only=True), cursor)
        for doc in jobs:
            yield doc.id, doc.to_dict(), receipts.get(doc.id, {})
        if len(jobs) < PAGE_SIZE:
            return
        cursor = jobs[-1]
    raise RuntimeError('HOLD: read budget reached before the end of the cohort')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project', required=True)
    parser.add_argument('--namespace', required=True)
    parser.add_argument('--database')
    parser.add_argument('--start', required=True, type=int, help='inclusive Unix seconds')
    parser.add_argument('--end', required=True, type=int, help='exclusive Unix seconds')
    args = parser.parse_args()
    if not 0 < args.start < args.end <= time.time():
        parser.error('expected a closed admission window in the past')
    if args.project == PROD_PROJECT and os.environ.get('GCP_AGENT_TIER') != 'ro-prod':
        parser.error('ro-prod required')
    database = resolve_database_id(args.project, args.database)
    client = firestore.Client(project=args.project, database=database)
    report = summarize(cohort(client, args.namespace, args.start, args.end))
    print(json.dumps(dict(start=args.start, end=args.end, **report), sort_keys=True))
    return 0 if report['decision'] == 'CLEAN' else 1


if __name__ == '__main__':
    raise SystemExit(main())
