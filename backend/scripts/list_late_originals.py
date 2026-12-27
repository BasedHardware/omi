#!/usr/bin/env python3
"""List the upload originals that an owner's delete still waits for after the limit. Read-only.

Such an original is kept because nobody can say yet that its words are not needed. The delete stays owed and asks
again every day. This is for a person who looks for the reason. It prints no account, conversation, file or words:
a record is named by its hash. ``links`` are the open links of the same account by state and reason. Without any,
the look itself fails each time, or ``answer`` says why.

    OMI_ENV_STAGE=prod python scripts/list_late_originals.py --project based-hardware
"""

import argparse
import json
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from google.cloud import firestore
from google.cloud.firestore_v1.base_query import FieldFilter

from database import archive_links
from database.conversation_batch_purge_jobs import SESSION_AUDIO_COLLECTION
from database.operator_firestore import operator_firestore_database, resolve_operator_project
from database.privacy_check_metrics import ORIGINAL_OPEN_LIMIT

MOST = 100  # Records in one list, the oldest first.
LINKS = 50  # Open links read for one record.
_LIMITS = {'timeout': 10, 'retry': None}


def _links(links, uid):
    query = (
        links.where(filter=FieldFilter('owner', '==', uid))
        .where(filter=FieldFilter('state', 'in', archive_links.OPEN_STATES))
        .select(['state', 'wait_reason'])
        .limit(LINKS)
    )
    found = Counter()
    for link in query.stream(**_LIMITS):
        row = link.to_dict()
        reason = row.get('wait_reason')
        waits = row['state'] == 'waiting'
        found[f'waiting:{reason if reason in archive_links.WAIT_REASONS else "other"}' if waits else row['state']] += 1
    return dict(sorted(found.items()))


def late(client, now, most=MOST):
    """How many there are, and the oldest of them."""
    links = archive_links.collection(client)  # Its name needs the stage. Fails here, and not only with a record.
    before = now - timedelta(seconds=ORIGINAL_OPEN_LIMIT)
    query = (
        client.collection(SESSION_AUDIO_COLLECTION)
        .where(filter=FieldFilter('original_open', '<=', before))
        .order_by('original_open')
    )
    total = int(query.count().get(**_LIMITS)[0][0].value)
    listed = []
    for record in query.limit(min(most, MOST)).stream(**_LIMITS):
        row = record.to_dict()
        listed.append(
            {
                'record': record.id,
                'days': (now - row['original_open']).days,
                'asked': row.get('round', 0),
                'answer': row.get('last_outcome'),
                'links': _links(links, row['original_owner']),
            }
        )
    return total, listed


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--project', help='Firestore project')
    parser.add_argument('--most', type=int, default=MOST, help=f'records to list, at most {MOST}')
    args = parser.parse_args(argv)
    project = resolve_operator_project(args.project)
    client = firestore.Client(project=project, database=operator_firestore_database(project))
    total, listed = late(client, datetime.now(timezone.utc), args.most)
    print(json.dumps({'late': total, 'listed': len(listed), 'limit_days': ORIGINAL_OPEN_LIMIT // 86400}))
    for record in listed:
        print(json.dumps(record))


if __name__ == '__main__':
    main()
