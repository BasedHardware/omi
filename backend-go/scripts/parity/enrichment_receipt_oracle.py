"""Measure ordinary Python record_summary + ack on an isolated emulator project."""

import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

host = os.environ.get('FIRESTORE_EMULATOR_HOST', '')
if not host.startswith('127.0.0.1:') or not host.split(':')[-1].isdigit():
    raise SystemExit('Run with scripts/with-firestore.sh on loopback')
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT.parent / 'backend'))
os.environ.update(
    ENCRYPTION_SECRET='synthetic-only-enrichment-fixture-key', OPENAI_API_KEY='fake-key-for-hermetic-tests'
)

from google.auth.credentials import AnonymousCredentials  # noqa: E402
from google.cloud import firestore  # noqa: E402
from database.enrichment_outbox_schema import key  # noqa: E402
from database.outbox import Claim, OutboxKind  # noqa: E402
from database.outbox_firestore import FirestoreEnrichmentOutbox  # noqa: E402
from utils.enrichment import outbox  # noqa: E402


def measure(db):
    uid, cid, now = 'fixture-owner', 'fixture-sync', 1800000000
    row_id = key(uid, cid)
    before = dict(
        uid=uid,
        conversation_id=cid,
        document_id=row_id,
        owner='lease',
        version=7,
        dormant=False,
        task_token='b' * 32,
        go_session_summary='fixture-session',
        language='en',
        lease_until=now + 30,
        due_at=now - 1,
        task_due_at=now - 1,
        wake_check_after=now + 45,
        summary_lane='batch',
        dispatch={'queue': 'fixture'},
        summary_repair=False,
        effects_only=False,
    )
    assert outbox.summary_policy_for(before)
    claim = Claim(OutboxKind.ENRICHMENT, row_id, 'lease', 'a' * 32, 1, now + 30, uid, {'version': 7}, None)
    ref = db.collection(outbox.COLLECTION).document(row_id)
    ref.set(before)
    store = FirestoreEnrichmentOutbox(client=db)
    api = db._firestore_api
    with patch.object(api, 'batch_get_documents', wraps=api.batch_get_documents) as reads, patch.object(
        api, 'commit', wraps=api.commit
    ) as writes:
        assert store.record_summary(claim)
        assert store.ack(claim, 'processed', now=now)
    counts = dict(
        reads=sum(len(c.kwargs['request']['documents']) for c in reads.call_args_list),
        writes=sum(len(c.kwargs['request']['writes']) for c in writes.call_args_list),
    )
    assert counts == dict(reads=2, writes=2), counts
    after = ref.get().to_dict()
    assert after['dormant'] and after['summary_seen'] and not after['uid'] and 'wake_check_after' not in after
    return dict(before=before, now=now, after=after, **counts)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--write', action='store_true')
    args = parser.parse_args()
    db = firestore.Client(project='demo-' + uuid4().hex[:12], credentials=AnonymousCredentials())
    try:
        result = measure(db)
    finally:
        db.close()
    dest = ROOT / 'internal/adapters/finalizationdocs/testdata/enrichment_receipt.json'
    text = json.dumps(result, default=lambda dt: datetime.isoformat(dt), sort_keys=True, indent=2) + '\n'
    if args.write:
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(text)
    elif dest.read_text() != text:
        raise SystemExit('Python custody or Firestore budget drift')
    print('Python record_summary + ack, 2 document reads and 2 committed writes')


if __name__ == '__main__':
    main()
