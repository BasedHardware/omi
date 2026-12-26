"""Read-only companion to the GMP privacy stock page. Emit aggregate counts only.

Run from backend with python -m scripts.batch_privacy_stock_review using read-only
application default credentials. At most 1001 intents and 1000 ledger reads.
A verified transfer establishes custody only. Pending reviews remain open.
"""

from collections import Counter
from datetime import datetime, timezone
import json

from google.cloud import firestore

from scripts.batch_privacy_custody_manifest import (
    CUSTODY_COLLECTION,
    EPOCH,
    MAX_ROWS,
    PROJECT,
    TARGET,
    custody_disposition_id,
    verify_ledger_record,
)


def classify(intent_id, intent, ledger):
    error = intent.get('dead_letter_error')
    if error not in ('custody_transferred', 'terminal_closed'):
        return 'unresolved'
    ok, _ = verify_ledger_record(
        ledger,
        intent_id=intent_id,
        epoch=EPOCH,
        expected_error=error,
        expected_disposition_id=intent.get('custody_disposition_id'),
        expected_approval_digest=intent.get('custody_approval_digest'),
    )
    if not ok:
        return 'unverified_hold'
    if error == 'terminal_closed':
        return 'verified_terminal' if not ledger['obligations'] else 'unverified_hold'
    return 'verified_transfer_pending_review'


def review(client):
    query = client.collection('batch_privacy_late_sweeps').where(
        filter=firestore.FieldFilter('dead_lettered_at', '>=', datetime.min.replace(tzinfo=timezone.utc))
    )
    fields = ['dead_letter_error', 'custody_disposition_id', 'custody_approval_digest']
    rows = list(query.select(fields).limit(MAX_ROWS + 1).stream(timeout=30, retry=None))
    if len(rows) > MAX_ROWS:
        raise ValueError('stock exceeds review budget')
    counts = Counter()
    for offset in range(0, len(rows), 50):
        page = rows[offset : offset + 50]
        refs = [client.collection(CUSTODY_COLLECTION).document(custody_disposition_id(EPOCH, row.id)) for row in page]
        ledger = {doc.id: doc.to_dict() for doc in client.get_all(refs, timeout=15, retry=None) if doc.exists}
        for row, ref in zip(page, refs, strict=True):
            counts[classify(row.id, row.to_dict(), ledger.get(ref.id))] += 1
    return dict(counts, stock=len(rows), open_review=len(rows) - counts['verified_terminal'])


if __name__ == '__main__':
    try:
        print(json.dumps(review(firestore.Client(project=PROJECT, database=TARGET)), sort_keys=True))
    except Exception:
        raise SystemExit('Privacy review incomplete. Keep the stock page open.') from None
