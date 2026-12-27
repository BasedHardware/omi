"""Firestore ledger pages with projected fields, ordered cursors and versioned writes."""

from bisect import bisect_right
from datetime import datetime, timedelta, timezone
import hashlib

from database import account_deletion_ledger as ledger
from database import legal_holds
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore

UID = 'synthetic-owner'
HASH = hashlib.sha256(UID.encode()).hexdigest()[:16]
NOW = datetime(2026, 12, 20, tzinfo=timezone.utc)
STAMP = {'ledger_expires_at': NOW + timedelta(days=30)}
ATTEMPTS = 'llm_gateway_attempts'
DAYS = 'llm_gateway_user_days'
MARKER = ('account_deletions', UID)


class LedgerSnapshot:
    """Only page cursors and actual deletes need a document reference."""

    __slots__ = ('query', 'key', 'data')
    update_time = NOW

    def __init__(self, query, key):
        self.query = query
        self.key = key
        data = query.db.rows[query.name, key]
        self.data = {k: data[k] for k in query.fields if k in data}

    @property
    def reference(self):
        return self.query.db.document(f'{self.query.name}/{self.key}')

    def to_dict(self):
        return self.data


class LedgerQuery:
    def __init__(self, db, name):
        self.db = db
        self.name = name
        self.start = 0

    def document(self, key):
        return self.db.document(f'{self.name}/{key}')

    def where(self, *, filter):
        self.field = filter.field_path
        assert filter.op_string == '=='
        assert filter.value == (HASH if self.name == DAYS else UID)
        self.ids = sorted(
            key
            for (name, key), data in self.db.rows.items()
            if name == self.name and data.get(self.field) == filter.value
        )
        return self

    def order_by(self, field):
        assert field == '__name__'
        return self

    def select(self, fields):
        assert fields == (['ledger_expires_at'] if self.field == 'user_uid' else [])
        self.fields = fields
        return self

    def start_after(self, cursor):
        ref = cursor['__name__']
        assert ref.path[0] == self.name
        self.start = bisect_right(self.ids, ref.id)
        return self

    def limit(self, size):
        assert 0 < size <= ledger._PAGE_SIZE
        self.size = size
        return self

    def stream(self, *, timeout, retry):
        assert 0 < timeout <= 15 and retry is None
        ids = self.ids[self.start : self.start + self.size]
        self.db.reads.append((self.field, self.size, len(ids)))
        for key in ids:
            yield LedgerSnapshot(self, key)


class LedgerStore(StrictFirestore):
    def __init__(self):
        super().__init__(
            {
                MARKER: {
                    'wipe_job_id': 'job',
                    'gateway_ledger_wipe_job_id': 'job',
                    'wipe_status': 'running',
                    'wipe_auth_deleted_at': NOW,
                },
                ('legal_hold_deletion_gates', UID): {
                    'schema_version': legal_holds.LEGAL_HOLD_DELETION_GATE_SCHEMA_VERSION,
                    'uid': UID,
                    'kind': 'account_deletion',
                    'token': f'account-deletion:{UID}',
                    'state': 'running',
                    'started_at': NOW,
                },
            }
        )
        self.reads = []

    def collection(self, name):
        if name in (ATTEMPTS, DAYS):
            return LedgerQuery(self, name)
        return super().collection(name)

    def write_option(self, *, last_update_time):
        return last_update_time

    def transaction(self, **kwargs):
        txn = super().transaction(**kwargs)
        txn._client = self
        delete = txn.delete

        def conditional_delete(ref, *, option):
            assert option == NOW
            if self.rows[ref.path].get('changed'):
                raise RuntimeError('update time changed')
            delete(ref)

        def merge_completion(ref, fields, *, merge):
            # This marker already exists. All completion fields are top-level replacements or deletions.
            assert merge and ref.path == MARKER and fields['wipe_status'] == 'completed'
            txn.update(ref, fields)

        txn.set = merge_completion
        txn.delete = conditional_delete
        return txn

    def wipe(self, before_page=lambda: None, claim=None):
        return ledger.purge_gateway_ledger(
            UID, firestore_client=self, before_page=before_page, expected_job_id='job', claim=claim
        )

    def probe(self, remaining=lambda: 30.0, *, now=NOW, progress=None):
        return ledger.probe_gateway_ledger(
            UID, firestore_client=self, remaining_seconds=remaining, now=now, progress=progress
        )
