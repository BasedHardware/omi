# LIFECYCLE: one-time (SCA-12270). Remove after the closed cohort is archived.
"""Archive the closed January 2 cohort, one bounded metadata pass at a time.

Run from backend with python -m scripts.archive_legacy_batch_jobs --state STATE.
The default is read-only. Applying only changes the queue disposition. A concurrent
edit invalidates the snapshot, including a transition to committed or a new lease.
"""

import argparse
from collections import Counter
from datetime import datetime, timezone
import json
import math
import os
import time

from google.api_core.exceptions import FailedPrecondition, NotFound
from google.cloud import firestore
from google.cloud.firestore_v1 import FieldFilter

from database.operator_firestore import operator_firestore_database

STATES = ('result_ready', 'record_pending')
AGE = 14 * 86400
# Freeze the cohort at retirement. Repeating the command cannot age new work into it.
RETIRED_AT = datetime(2027, 1, 2, 18, 20, 27, tzinfo=timezone.utc).timestamp()


def archive(snapshot, state, cutoff, *, apply):
    job = snapshot.to_dict()
    if state not in STATES or job.get('state') != state:
        return 'changed'
    accepted = job.get('enqueued_at')
    if type(accepted) not in (int, float) or not 0 < accepted <= cutoff:
        return 'unknown_or_recent'
    # An old upload can have a recent result or a record worker still owning it.
    for clock in (job.get('ready_at'), (job.get('provider_intent') or {}).get('settled_at'), job.get('lease_until')):
        if clock is not None and (type(clock) not in (int, float) or not math.isfinite(clock) or clock > cutoff):
            return 'unknown_or_recent'
    if not apply:
        return 'eligible'
    try:
        snapshot.reference.update(
            {
                'state': 'dead',
                'merge_pending': False,
                'dead_letter_reason': 'legacy_batch_archived',
                'archived_from': state,
                'archived_at': firestore.SERVER_TIMESTAMP,
            },
            option=firestore.LastUpdateOption(snapshot.update_time),
            retry=None,
            timeout=10,
        )
    except (FailedPrecondition, NotFound):
        return 'changed'
    return 'archived'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--state', choices=STATES, required=True)
    parser.add_argument('--limit', type=int, default=100)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    if not 1 <= args.limit <= 10000:
        parser.error('limit must be between 1 and 10000')
    tiers = ('human', 'prod-operator') if args.apply else ('human', 'prod-operator', 'ro-prod')
    if (
        os.getenv('GCP_AGENT_TIER') not in tiers
        or os.getenv('OMI_ENV_STAGE') != 'prod'
        or os.getenv('FIRESTORE_EMULATOR_HOST')
    ):
        parser.error('requires a production operator environment')
    cutoff = min(time.time(), RETIRED_AT) - AGE
    client = firestore.Client(project='based-hardware', database=operator_firestore_database('based-hardware'))
    query = (
        client.collection('batch_pipeline_prod_jobs')
        .where(filter=FieldFilter('state', '==', args.state))
        .where(filter=FieldFilter('enqueued_at', '<=', cutoff))
        .order_by('enqueued_at')
        .select(['state', 'enqueued_at', 'ready_at', 'provider_intent.settled_at', 'lease_until'])
    )
    counts = Counter()
    remaining = args.limit
    while remaining:
        page = list(query.limit(min(remaining, 100)).stream(timeout=20))
        if not page:
            break
        for snapshot in page:
            counts[archive(snapshot, args.state, cutoff, apply=args.apply)] += 1
        remaining -= len(page)
        query = query.start_after(page[-1])
    print(json.dumps(dict(state=args.state, cutoff=cutoff, counts=counts)))


if __name__ == '__main__':
    main()
