"""Release-only SCA-6847 scan. Dry run by default. See docs/llm-gateway-attempts-ttl.md."""

import argparse
import json
from datetime import datetime, timedelta, timezone

from google.cloud import firestore

MAX_ROWS = 9_000_000
MAX_WRITES = 86_350_000
FIELD = 'ledger_expires_at'


def eligible(doc):
    row = doc.to_dict()
    return (
        not doc.id.startswith('notes_v2_')
        and row.get('attempt_id') == doc.id
        and not row.keys() & {FIELD, 'claim_token', 'expires_at', 'result_expires_at'}
    )


def run(client, *, limit, after='', apply=False, prior_writes=0):
    if not 1 <= limit <= MAX_ROWS or not 0 <= prior_writes < MAX_WRITES or '/' in after:
        raise ValueError('Invalid scan budget or cursor')
    started = datetime.now(timezone.utc).isoformat()
    collection = client.collection('llm_gateway_attempts')
    query = collection.select(['attempt_id', FIELD, 'claim_token', 'expires_at', 'result_expires_at']).order_by(
        '__name__'
    )
    scanned = candidates = written = 0
    eof = False
    try:
        while scanned < limit and prior_writes + written < MAX_WRITES:
            size = min(400, limit - scanned, MAX_WRITES - prior_writes - written)
            page = query.start_after({'__name__': collection.document(after)}) if after else query
            docs = list(page.limit(size).stream(retry=None, timeout=60))
            scanned += len(docs)
            targets = [doc for doc in docs if eligible(doc)]
            candidates += len(targets)
            if apply and targets:
                batch = client.batch()
                for doc in targets:
                    batch.update(
                        doc.reference,
                        {FIELD: doc.create_time + timedelta(days=30)},
                        option=client.write_option(last_update_time=doc.update_time),
                    )
                batch.commit(retry=None, timeout=60)
                written += len(targets)
            if docs:
                after = docs[-1].id
            eof = len(docs) < size
            if eof:
                break
            if scanned % 100_000 == 0:
                print(
                    json.dumps(dict(scanned=scanned, after=after, cumulative_writes=prior_writes + written)), flush=True
                )
    finally:
        print(
            json.dumps(
                dict(
                    started=started,
                    finished=datetime.now(timezone.utc).isoformat(),
                    dry_run=not apply,
                    skipped=scanned - candidates,
                    scanned=scanned,
                    eligible=candidates,
                    written=written,
                    cumulative_writes=prior_writes + written,
                    after=after,
                    eof=eof,
                )
            ),
            flush=True,
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--limit', type=int, default=1000)
    parser.add_argument('--after', default='')
    parser.add_argument('--prior-writes', type=int)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    if args.apply and args.prior_writes is None:
        parser.error('--apply requires --prior-writes (0 for the first segment)')
    run(
        firestore.Client(project='based-hardware', database='omi-uc1'),
        limit=args.limit,
        after=args.after,
        apply=args.apply,
        prior_writes=args.prior_writes or 0,
    )


if __name__ == '__main__':
    main()
