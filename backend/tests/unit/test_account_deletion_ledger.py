"""Synthetic gateway wipe pages, guarded deletes and read bounds."""

from bisect import bisect_right
from datetime import datetime, timedelta, timezone
import hashlib

import pytest

from database import account_deletion_ledger as ledger
from database import go_queue_erase, legal_holds
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore

UID = 'synthetic-owner'
HASH = hashlib.sha256(UID.encode()).hexdigest()[:16]
NOW = datetime(2026, 12, 20, tzinfo=timezone.utc)
STAMP = {'ledger_expires_at': NOW + timedelta(days=30)}
ATTEMPTS = 'llm_gateway_attempts'
DAYS = 'llm_gateway_user_days'
MARKER = ('account_deletions', UID)


class _Snapshot:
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


class _Query:
    def __init__(self, db, name):
        self.db = db
        self.name = name
        self.start = 0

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
            yield _Snapshot(self, key)


class _Store(StrictFirestore):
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
            return _Query(self, name)
        return super().collection(name)

    def write_option(self, *, last_update_time):
        return last_update_time

    def transaction(self, **kwargs):
        txn = super().transaction(**kwargs)
        delete = txn.delete

        def conditional_delete(ref, *, option):
            assert option == NOW
            if self.rows[ref.path].get('changed'):
                raise RuntimeError('update time changed')
            delete(ref)

        txn.delete = conditional_delete
        return txn

    def wipe(self, before_page=lambda: None, claim=None):
        ledger.purge_gateway_ledger(
            UID, firestore_client=self, before_page=before_page, expected_job_id='job', claim=claim
        )

    def probe(self, remaining=lambda: 30.0):
        return ledger.probe_gateway_ledger(UID, firestore_client=self, remaining_seconds=remaining)


def test_walks_past_retained_and_deleted_page_ends_and_replays(monkeypatch):
    monkeypatch.setattr(ledger, '_PAGE_SIZE', 2)
    db = _Store()
    keep = {
        (ATTEMPTS, '01'): {'user_uid': UID, **STAMP},
        (ATTEMPTS, '02'): {'user_uid': UID, 'keyed_protocol': 1, **STAMP},
        (ATTEMPTS, '05'): {'user_uid': UID, 'ledger_expires_at': NOW - timedelta(days=1)},
        (ATTEMPTS, 'other'): {'user_uid': 'other'},
        (ATTEMPTS, 'anonymous'): {},
        (DAYS, 'anonymous'): {'uid_hash': 'anonymous'},
        (DAYS, 'other'): {'uid_hash': '0123456789abcdef'},
    }
    db.rows.update(keep)
    for i, stamp in enumerate(
        [
            {},
            {'expires_at': NOW},
            {'ledger_expires_at': None},
            {'ledger_expires_at': NOW.isoformat()},
            {'ledger_expires_at': NOW.replace(tzinfo=None)},
            {'ledger_expires_at': 123},
        ],
        start=3,
    ):
        key = i if i < 5 else i + 1
        db.rows[ATTEMPTS, f'{key:02}'] = {'user_uid': UID, 'keyed_protocol': 1, **stamp}
    for i in range(5):
        db.rows[DAYS, f'day-{i}'] = {'uid_hash': HASH}
    assert db.probe() == ([f'/{DAYS}'], False)
    db.wipe()
    assert {k: v for k, v in db.rows.items() if k[0] in (ATTEMPTS, DAYS)} == keep
    assert db.probe() == ([], True)
    db.rows[ATTEMPTS, 'late'] = {'user_uid': UID}
    assert db.probe() == ([f'/{ATTEMPTS}'], False)
    db.wipe()
    db.wipe()
    assert (ATTEMPTS, 'late') not in db.rows
    assert db.probe() == ([], True)
    db.rows[ATTEMPTS, 'notes_v2_claim'] = {'keyed_notes_owner': UID, **STAMP}
    assert db.probe() == ([f'/{ATTEMPTS}'], False)


@pytest.mark.parametrize('probe', [False, True], ids=['wipe', 'recheck'])
@pytest.mark.parametrize('residual', [False, True], ids=['retained', 'last-row-residual'])
def test_100k_retained_read_cost_and_last_row_residual(probe, residual):
    db = _Store()
    stamped = {'user_uid': UID, **STAMP}
    for i in range(100_000):
        db.rows[ATTEMPTS, f'{i:06}'] = stamped
    last = (ATTEMPTS, '099999')
    if residual:
        db.rows[last] = {'user_uid': UID}
    if probe:
        assert db.probe() == (([f'/{ATTEMPTS}'], False) if residual else ([], True))
    else:
        db.wipe()
        assert (last not in db.rows) == residual
    assert bool(db.transactions) == (residual and not probe)
    pages = [count for field, _, count in db.reads if field == 'user_uid']
    assert pages == [450] * 222 + [100]
    # Query reads only. Each empty equality probe has a one-read minimum.
    assert sum(max(1, count) for _, _, count in db.reads) == (100_002 if probe else 100_001)


def test_exact_cap_requires_empty_lookahead_overflow_never_succeeds(monkeypatch, caplog):
    monkeypatch.setattr(ledger, '_PAGE_SIZE', 2)
    monkeypatch.setattr(ledger, '_MAX_PAGES', 2)
    db = _Store()
    for i in range(4):
        db.rows[ATTEMPTS, str(i)] = {'user_uid': UID, **STAMP}
    db.wipe()
    assert db.reads[-1] == ('user_uid', 1, 0)
    assert db.probe() == ([], True)
    db.rows[ATTEMPTS, '4'] = {'user_uid': UID}
    for scan in (db.wipe, db.probe):
        with pytest.raises(ledger.LedgerScanIncomplete):
            scan()
        assert db.reads[-1] == ('user_uid', 1, 1)
    assert 'reason=ledger_page_limit' in caplog.text and UID not in caplog.text
    with pytest.raises(ledger.LedgerScanIncomplete):
        db.probe(remaining=lambda: 0)


def test_pre_policy_wipe_and_rewipe_do_not_query_ledger():
    db = _Store()
    del db.rows[MARKER]['gateway_ledger_wipe_job_id']
    db.wipe()
    db.rows[MARKER]['post_delete_rewiped'] = True
    db.wipe()
    assert not db.reads


@pytest.mark.parametrize('change', ['hold', 'job', 'claim', 'cancelled', 'lost_lease', 'restamped'])
def test_guard_changed_after_read_prevents_delete_and_retry_reclassifies(change):
    db = _Store()
    db.rows[MARKER].update({go_queue_erase.ARMED_AT: NOW, go_queue_erase.CLAIM: 'claim'})
    key = (ATTEMPTS, 'a')
    db.rows[key] = {'user_uid': UID}

    def after_read():
        if change == 'hold':
            db.rows['legal_holds', UID] = {
                'issuer': 'admin',
                'active': True,
                'schema_version': legal_holds.LEGAL_HOLD_SCHEMA_VERSION,
            }
        elif change == 'lost_lease':
            raise RuntimeError('lost lease')
        elif change == 'restamped':
            db.rows[key].update(**STAMP, changed=True)
        else:
            field = {'job': 'wipe_job_id', 'claim': go_queue_erase.CLAIM, 'cancelled': 'wipe_status'}[change]
            db.rows[MARKER][field] = 'changed'

    with pytest.raises(legal_holds.LegalHoldActive if change == 'hold' else RuntimeError):
        db.wipe(before_page=after_read, claim='claim')
    assert key in db.rows
    if change == 'restamped':
        db.wipe(claim='claim')
        assert db.rows[key]['ledger_expires_at'] == STAMP['ledger_expires_at']
