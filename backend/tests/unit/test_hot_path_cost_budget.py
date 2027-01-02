"""Replay real handlers at the Firestore client boundary, without a database or clock."""

import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from database import chat_receipts, outbox_cas


class Replay:
    """Always return a full page. Fail on the first excess RPC, even inside a loop."""

    def __init__(self, reads, writes, size, row, page_limit=1):
        self.remaining = {'read': reads, 'write': writes}
        self.bytes_left = size
        self.row = row
        self.page = None
        self.page_limit = page_limit

    def charge(self, kind, row, count=1):
        self.remaining[kind] -= 1
        assert self.remaining[kind] >= 0, f'excess Firestore {kind} RPC'
        self.bytes_left -= len(json.dumps(row, separators=(',', ':')).encode()) * count
        assert self.bytes_left >= 0, 'excess serialized Firestore payload'

    def collection(self, name):
        return self

    def where(self, *args):
        return self

    def order_by(self, field):
        return self

    def limit(self, count):
        self.page = count
        return self

    def stream(self, **kwargs):
        assert self.page is not None and 0 < self.page <= self.page_limit, 'unbounded or oversized read'
        self.charge('read', self.row, self.page)
        return [SimpleNamespace(id=str(i), to_dict=self.row.copy) for i in range(self.page)]

    def get(self):
        self.charge('read', self.row)
        return SimpleNamespace(exists=True, to_dict=self.row.copy, update_time=1)

    def update(self, row, *, option):
        self.charge('write', row)
        raise Conflict()


class Conflict(Exception):
    pass


class HotPathBudget(unittest.TestCase):
    def test_chat_receipt_lookup(self):
        client = Replay(reads=1, writes=0, size=128, row={'id': 'm', 'text': 'x' * 100})
        self.assertEqual(chat_receipts.message_receipt_snapshot(client, 'm', object()).id, '0')
        self.assertEqual(client.remaining['read'], 0)

    def test_outbox_persistent_contention(self):
        # CAS uses single-document preconditions, not a transaction. Substitute
        # only SDK value types so the manifest runs with the standard library.
        errors = SimpleNamespace(AlreadyExists=Conflict, FailedPrecondition=Conflict, NotFound=Conflict)
        cloud = SimpleNamespace(firestore=SimpleNamespace(LastUpdateOption=int))
        client = Replay(reads=10, writes=10, size=240, row={'tries': 0})
        with patch.dict(sys.modules, {'google.api_core.exceptions': errors, 'google.cloud': cloud}), patch.object(
            outbox_cas, 'time'
        ) as clock:
            with self.assertRaises(Conflict):
                outbox_cas.mutate(client, lambda old: ({'tries': old['tries'] + 1}, None))
        self.assertEqual(client.remaining, {'read': 0, 'write': 0})
        self.assertEqual(clock.sleep.call_count, 9)


def test_input_expiring_full_pages():
    # Backend pytest supplies the real dependency graph for this #26512 path.
    from database.batch_pipeline_quarantine_recovery import input_expiring_candidates

    from utils.batch_pipeline.input_retention import STAGING_BUCKET

    row = {
        'state': 'allowance_held',
        'enqueued_at': 1,
        'audio_staged_at': 2,
        'audio_uri': f'gs://{STAGING_BUCKET}/synthetic',
        'body': 'x' * 180,
    }
    client = Replay(reads=6, writes=0, size=6 * 128 * 340, row=row, page_limit=128)
    candidates, cursors = input_expiring_candidates(client, 'fixture', 10_000_000)
    assert len(candidates) == 128
    assert len(cursors) == 6 and all(cursors.values())
    assert client.remaining['read'] == 0


if __name__ == '__main__':
    unittest.main()
