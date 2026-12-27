"""Seven-day ledger rechecks, per-owner budgets and expiry alerts."""

from datetime import timedelta

from google.api_core.exceptions import DeadlineExceeded
import pytest

from database import account_deletion_ledger as ledger
from database import account_deletion_recheck as recheck_db
from services.users import account_deletion_recheck as recheck
from tests.support.account_deletion_ledger import ATTEMPTS, MARKER, NOW, STAMP, UID, LedgerQuery, LedgerStore


def _due_ledger(monkeypatch):
    db = LedgerStore()
    db.rows[MARKER].update(
        wipe_status='completed',
        wipe_completed_at=NOW - timedelta(days=7),
        post_delete_t7_status='pending',
        post_delete_t7_due_at=NOW,
        post_delete_t7_attempts=4,
    )

    def due(*, now, **_kwargs):
        return [
            dict(row, uid=uid)
            for (name, uid), row in db.rows.items()
            if name == 'account_deletions'
            and row.get('post_delete_t7_status') == 'pending'
            and row['post_delete_t7_due_at'] <= now
        ]

    monkeypatch.setattr(recheck_db, 'list_due_t7_rechecks', due)
    monkeypatch.setattr(recheck, '_storage_targets', lambda *_a, **_kw: [])
    monkeypatch.setattr(
        recheck,
        'verify_account_deletion',
        lambda *_a, **kw: {
            'checked_at': kw['now'],
            'clean': True,
            'residual': False,
            'probe_errors': [],
            'firestore_root_exists': False,
            'firestore_subcollections': [],
            'gcs_nonempty_buckets': [],
            'vector_nonempty_namespaces': [],
            'search_nonempty_indexes': [],
            'redis_keys': [],
        },
    )
    monkeypatch.setattr(
        recheck, 'sign_in_exists', lambda _uid: pytest.fail('stamped attempts cannot trigger a re-wipe')
    )
    monkeypatch.setenv('LLM_GATEWAY_ATTEMPTS_TTL', 'on')
    return db


@pytest.mark.parametrize('overdue', [False, True])
def test_three_days_after_expiry_is_a_strict_boundary(monkeypatch, caplog, overdue):
    db = _due_ledger(monkeypatch)
    expiry = NOW - timedelta(days=3, microseconds=int(overdue))
    db.rows[ATTEMPTS, 'stamp'] = {'user_uid': UID, 'ledger_expires_at': expiry}
    # Even overdue stamps remain under TTL's custody.
    db.rows[MARKER]['wipe_status'] = 'running'
    db.wipe()
    db.rows[MARKER]['wipe_status'] = 'completed'
    result = recheck.run_due_t7_checks(firestore_client=db, now=NOW)
    assert result['probe_error' if overdue else 'retained_expiring'] == 1
    check = db.rows[MARKER]['post_delete_t7_check']
    assert not check['clean'] and not check['residual'] and (ATTEMPTS, 'stamp') in db.rows
    assert ('reason=ledger_expiry_overdue' in caplog.text) is overdue
    assert check['probe_errors'] == (['gateway_ledger:LedgerExpiryOverdue'] if overdue else [])
    assert UID not in caplog.text


@pytest.mark.parametrize('budget', ['time', 'pages', 'mid_stream'])
@pytest.mark.parametrize('expiry_crosses', [False, True])
def test_t7_resumes_earliest_expiry_without_spending_attempts_or_starving_next_owner(
    monkeypatch, budget, expiry_crosses
):
    db = _due_ledger(monkeypatch)
    marker = db.rows[MARKER]
    marker['gateway_ledger_wipe_cursor'] = {'job_id': 'job', 'field': 'user_uid', 'after': 'z'}
    db.rows['account_deletions', 'peer'] = {
        'wipe_status': 'completed',
        'post_delete_t7_status': 'pending',
        'post_delete_t7_due_at': NOW,
    }
    expiry = NOW - timedelta(days=3) if expiry_crosses else STAMP['ledger_expires_at']
    db.rows[ATTEMPTS, 'a'] = {'user_uid': UID, 'ledger_expires_at': expiry}
    db.rows[ATTEMPTS, 'b'] = {'user_uid': UID, **STAMP}
    monkeypatch.setattr(ledger, '_PAGE_SIZE', 1)
    clock = [0.0]
    stream = LedgerQuery.stream

    def bounded(self, *, timeout, retry):
        if self.field == 'user_uid' and budget == 'mid_stream' and self.start:
            clock[0] += timeout
            raise DeadlineExceeded('bounded read')
        yield from stream(self, timeout=timeout, retry=retry)
        if self.field == 'user_uid' and budget == 'time':
            assert 0 < timeout <= 2.0
            clock[0] += timeout

    monkeypatch.setattr(LedgerQuery, 'stream', bounded)
    if budget == 'pages':
        monkeypatch.setattr(ledger, '_MAX_PAGES', 1)
    summary = recheck.run_due_t7_checks(firestore_client=db, now=NOW, budget_seconds=4, monotonic=lambda: clock[0])
    assert summary['pending'] == 1 and summary['clean'] == 1
    assert db.rows['account_deletions', 'peer']['post_delete_t7_status'] == 'clean'
    assert marker['post_delete_t7_status'] == 'pending' and marker['post_delete_t7_attempts'] == 4
    assert 'post_delete_t7_check' not in marker
    assert marker['post_delete_t7_ledger_cursor'] == {
        'job_id': 'job',
        'completed_at': marker['wipe_completed_at'],
        'after': 'a',
        'earliest_expiry': expiry,
    }
    assert marker['post_delete_t7_due_at'] == NOW + recheck_db.RECHECK_SKIP_DELAY
    del db.rows[ATTEMPTS, 'b']  # Even an empty suffix must preserve the retained prefix.
    monkeypatch.setattr(LedgerQuery, 'stream', stream)
    summary = recheck.run_due_t7_checks(firestore_client=db, now=marker['post_delete_t7_due_at'])
    assert summary['probe_error' if expiry_crosses else 'retained_expiring'] == 1
    assert not marker['post_delete_t7_check']['clean']


def test_resumed_expiry_alarm_requires_the_row_to_still_exist(monkeypatch, caplog):
    db = _due_ledger(monkeypatch)
    marker = db.rows[MARKER]
    marker['post_delete_t7_ledger_cursor'] = {
        'job_id': 'job',
        'completed_at': marker['wipe_completed_at'],
        'after': 'a',
        'earliest_expiry': NOW - timedelta(days=3, minutes=1),
    }
    # TTL removed the last retained attempt between the two slices.
    summary = recheck.run_due_t7_checks(firestore_client=db, now=NOW)
    assert summary['clean'] == 1 and summary['probe_error'] == 0
    assert 'reason=ledger_expiry_overdue' not in caplog.text
    assert marker['post_delete_t7_ledger_cursor'] is recheck_db.firestore.DELETE_FIELD


@pytest.mark.parametrize('stale', ['job', 'completion', 'missing_expiry'])
def test_t7_ignores_unrelated_or_incomplete_progress_and_rechecks_head(monkeypatch, stale):
    db = _due_ledger(monkeypatch)
    marker = db.rows[MARKER]
    marker['post_delete_t7_ledger_cursor'] = {
        'job_id': 'old' if stale == 'job' else 'job',
        'completed_at': NOW if stale == 'completion' else marker['wipe_completed_at'],
        'after': 'z',
        'earliest_expiry': None if stale == 'missing_expiry' else STAMP['ledger_expires_at'],
    }
    db.rows[ATTEMPTS, 'a'] = {'user_uid': UID}
    monkeypatch.setattr(recheck, 'sign_in_exists', lambda uid: True)
    assert recheck.run_due_t7_checks(firestore_client=db, now=NOW)['residual_found'] == 1
    assert marker['post_delete_t7_check']['firestore_subcollections'] == [f'/{ATTEMPTS}']


def test_first_page_rpc_failure_does_not_count_as_progress(monkeypatch):
    db = _due_ledger(monkeypatch)

    def unavailable(self, **kwargs):
        raise DeadlineExceeded('unavailable')

    monkeypatch.setattr(LedgerQuery, 'stream', unavailable)
    assert recheck.run_due_t7_checks(firestore_client=db, now=NOW)['probe_error'] == 1
    marker = db.rows[MARKER]
    assert marker['post_delete_t7_attempts'] == 5
    assert marker['post_delete_t7_check']['probe_errors'] == ['gateway_ledger:DeadlineExceeded']
