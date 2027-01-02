"""Read-only companion to the GMP privacy stock page. Emit aggregate counts only.

Run from backend with python -m scripts.batch_privacy_stock_review using read-only
application default credentials. At most 1001 intents and 1000 ledger reads.
A verified transfer establishes custody only. Pending reviews remain open.
open_review counts unresolved erasure work. Archive-only follow-up for a
verified terminal decision is counted separately in residual_audit_rows.
"""

from collections import Counter
from datetime import datetime, timezone
import json

from google.api_core.datetime_helpers import DatetimeWithNanoseconds
from google.cloud import firestore

from scripts.batch_privacy_custody_manifest import (
    CUSTODY_COLLECTION,
    EPOCH,
    MAX_ROWS,
    PROJECT,
    TARGET,
    compute_evidence_digest,
    custody_disposition_id,
    parse_utc_time,
    verify_ledger_record,
)


def evidence_matches(ledger):
    try:
        refs = ledger['source_proof_refs']
        spec = dict(ledger, expected_update_time=ledger['row_version'])
        if compute_evidence_digest(spec, refs) != ledger['evidence_digest']:
            return False
        if refs['proof_basis'] != ledger['proof_basis']:
            return False
        # Transfer may document unavailable history. Only terminal dispositions
        # must positively establish scope at commit or the original receipt.
        if ledger['dead_letter_error'] != 'terminal_closed':
            return True
        versions = refs['proof_versions']
        if not isinstance(versions, list) or not versions:
            return False
        for version in versions:
            parse_utc_time(version)
        if ledger['proof_basis'] == 'commit_scope_allows':
            return (
                refs['source_intent_exists'] is True
                and parse_utc_time(refs['source_commit_time']) < EPOCH
                and versions == [refs['source_commit_time']]
            )
        if ledger['proof_basis'] not in {
            'receipt_deleted_after_cleanup',
            'receipt_cleanup_proven',
            'source_receipt_lane',
            'source_job_lane',
        }:
            return False
        expected = [refs['source_receipt_create_time'], refs['source_receipt_update_time']]
        basis = ledger['proof_basis']
        if refs['source_receipt_exists'] is not True:
            return False
        if basis == 'receipt_deleted_after_cleanup':
            if refs['target_receipt_exists'] is not False:
                return False
        else:
            if refs['target_receipt_exists'] is not True:
                return False
            expected.insert(0, refs['target_receipt_update_time'])
        if versions[: len(expected)] != expected:
            return False
        # Only the target is live. Keep nanosecond precision at the whole-second
        # snapshot boundary for both receipt timestamps and any appended job.
        source_start = 0 if basis == 'receipt_deleted_after_cleanup' else 1
        for version in versions[source_start:]:
            source_time = DatetimeWithNanoseconds.from_rfc3339(version.replace('+00:00', 'Z'))
            if source_time > EPOCH or (source_time == EPOCH and source_time.nanosecond):
                return False
        # The writer appends the frozen job version when the receipt alone
        # cannot establish the lane. Cleanup may follow either proof path.
        extra = len(versions) - len(expected)
        if basis == 'source_job_lane':
            return extra == 1
        if basis == 'source_receipt_lane':
            return extra == 0
        return extra in (0, 1)
    except (AttributeError, KeyError, TypeError, ValueError):
        return False


def classify(intent_id, intent, ledger):
    error = intent.get('dead_letter_error')
    if error not in ('custody_transferred', 'terminal_closed'):
        return 'unresolved'
    disposition_at = intent.get('custody_disposition_at')
    if 'due_at' in intent or 'execute_at' in intent:
        return 'unverified_hold'
    if not isinstance(disposition_at, datetime) or disposition_at.utcoffset() is None:
        return 'unverified_hold'
    ok, _ = verify_ledger_record(
        ledger,
        intent_id=intent_id,
        epoch=EPOCH,
        expected_error=error,
        expected_disposition_id=intent.get('custody_disposition_id'),
        expected_approval_digest=intent.get('custody_approval_digest'),
    )
    if not ok or not evidence_matches(ledger):
        return 'unverified_hold'
    if error == 'terminal_closed':
        if not ledger['obligations']:
            return 'verified_terminal'
        if set(ledger['obligations']) <= {'archive_decision', 'retain_audit_record'}:
            return 'verified_terminal_with_obligations'
        return 'terminal_pending_action'
    return 'verified_transfer_pending_review'


def summarize(counts):
    stock = sum(counts.values())
    audit = counts['verified_terminal_with_obligations']
    return dict(counts, stock=stock, residual_audit_rows=audit, open_review=stock - counts['verified_terminal'] - audit)


def review(client):
    query = client.collection('batch_privacy_late_sweeps').where(
        filter=firestore.FieldFilter('dead_lettered_at', '>=', datetime.min.replace(tzinfo=timezone.utc))
    )
    fields = ['dead_letter_error', 'custody_disposition_id', 'custody_approval_digest']
    fields.extend(['due_at', 'execute_at', 'custody_disposition_at'])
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
    return summarize(counts)


if __name__ == '__main__':
    try:
        print(json.dumps(review(firestore.Client(project=PROJECT, database=TARGET)), sort_keys=True))
    except Exception:
        raise SystemExit('Privacy review incomplete. Keep the stock page open.') from None
