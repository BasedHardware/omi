import hashlib
import json
import os
from datetime import datetime, timedelta, timezone
import time
from types import SimpleNamespace

from scripts import stuck_sync_watchlist as worker


def ts(now, **delta):
    return now + timedelta(**delta)


def candidate(**updates):
    return {
        'account_ref': 'case-fixture-01',
        'mapping_status': 'confirmed',
        'pipeline_scope': 'batch_v1',
        'uid': 'synthetic-user-01',
        **updates,
    }


def custody(now, **updates):
    scope = 'a' * 64
    return {
        'receipt_scope': scope,
        'finalization_scope': scope,
        'receipt_at': ts(now, hours=-72),
        'checked_at': ts(now, minutes=-1),
        'finalization_state': 'pending',
        'finalized_at': None,
        'evidence_ref': 'private-fixture-ref',
        **updates,
    }


def probe(**updates):
    return {
        'account_exists': True,
        'acceptance_query_complete': True,
        'completion_query_complete': True,
        'pending_query_complete': True,
        'oldest_acceptance': None,
        'latest_completion': None,
        'oldest_pending': None,
        'read_ops': 6,
        **updates,
    }


def valid_ledger_completion(completed_at, work_scope):
    return {
        'status': 'completed',
        'completed_at': completed_at,
        'work_scope': work_scope,
        'result': {
            'failed_segments': 0,
            'total_segments': 1,
            'errors': [],
            'outcome': 'success',
        },
    }


def test_three_signatures_keep_distinct_conditions_and_unknown_coverage():
    now = datetime(2026, 12, 1, 12, tzinfo=timezone.utc)
    upload_evidence = {
        'latest_upload_at': ts(now, hours=-1),
        'upload_checked_at': ts(now, minutes=-1),
        'latest_upload_evidence_ref': 'private-upload-fixture',
    }
    stopped = worker.classify_account(
        candidate(affected_work_scope='a' * 64, custody=custody(now), **upload_evidence),
        probe(oldest_acceptance={'enqueued_at': ts(now, hours=-80).timestamp()}),
        now,
    )
    assert stopped['signatures']['whole_lane_stopped']['state'] == 'stuck'
    assert stopped['signatures']['uploaded_unfinalized']['state'] == 'stuck'

    completed = valid_ledger_completion(ts(now, minutes=-30), 'b' * 64)
    pending = {
        'capture_at': ts(now, hours=-80).timestamp(),
        'enqueued_at': ts(now, hours=-79).timestamp(),
        'lease_until': ts(now, hours=-1).timestamp(),
    }
    backlog = worker.classify_account(
        candidate(**upload_evidence),
        probe(
            oldest_acceptance={'enqueued_at': ts(now, hours=-80).timestamp()},
            latest_completion=completed,
            oldest_pending=pending,
        ),
        now,
    )
    assert backlog['signatures']['orphaned_accepted_backlog']['state'] == 'stuck'
    assert backlog['signatures']['whole_lane_stopped']['state'] == 'clear'
    assert backlog['signatures']['uploaded_unfinalized']['state'] == 'unknown'

    missing = worker.classify_account(candidate(mapping_status='unknown', uid=None), probe(), now)
    assert {row['state'] for row in missing['signatures'].values()} == {'unknown'}


def test_production_gate_requires_a_fresh_confirmed_mapping_and_same_work_custody():
    now = datetime(2026, 12, 1, 12, tzinfo=timezone.utc)
    scope = 'a' * 64
    rows = worker.validate_watchlist(
        {
            'schema_version': 1,
            'accounts': [
                {
                    **candidate(
                        affected_work_scope=scope,
                        affected_signature='whole_lane_stopped',
                        case_served_at=ts(now, hours=-2),
                    ),
                    'account_ref': 'case-fixture-01',
                }
            ],
        }
    )
    evidence = {
        'schema_version': 1,
        'source': 'SCA-4936',
        'account_ref': 'case-fixture-01',
        'uid_sha256': hashlib.sha256(b'synthetic-user-01').hexdigest(),
        'affected_work_scope': scope,
        'receipt_scope': scope,
        'finalization_scope': scope,
        'finalization_state': 'completed',
        'receipt_at': ts(now, hours=-3),
        'finalized_at': ts(now, hours=-1),
        'checked_at': ts(now, minutes=-5),
        'evidence_ref': 'private-fixture-ref',
    }
    assert worker.validate_preflight(evidence, rows, now=now)['receipt_scope'] == scope
    assert 'custody' not in rows[0]
    mismatched = {**evidence, 'finalization_scope': 'b' * 64}
    try:
        worker.validate_preflight(mismatched, rows, now=now)
    except worker.SafeStop as error:
        assert str(error) == 'custody_evidence_mismatch'
    else:
        raise AssertionError('mismatched work scopes must fail the production gate')


def test_preflight_is_separate_from_bounded_unfinalized_observation(tmp_path):
    now = datetime(2026, 12, 1, 12, tzinfo=timezone.utc)
    scope = 'a' * 64
    watchlist = {
        'schema_version': 1,
        'accounts': [
            candidate(
                account_ref='case-stuck',
                uid='synthetic-stuck',
                affected_work_scope=scope,
                affected_signature='uploaded_unfinalized',
                case_served_at=ts(now, hours=-1),
                custody=custody(
                    now,
                    receipt_scope=scope,
                    finalization_scope=scope,
                    finalization_state='pending',
                ),
            ),
        ],
    }
    preflight = {
        'schema_version': 1,
        'source': 'SCA-4936',
        'account_ref': 'case-stuck',
        'uid_sha256': hashlib.sha256(b'synthetic-stuck').hexdigest(),
        'affected_work_scope': scope,
        'receipt_scope': scope,
        'finalization_scope': scope,
        'finalization_state': 'completed',
        'receipt_at': ts(now, hours=-3),
        'finalized_at': ts(now, hours=-1),
        'checked_at': ts(now, minutes=-5),
        'evidence_ref': 'private-preflight-ref',
    }
    rows = worker.prepare_candidates(watchlist, preflight, now=now)
    assert rows[0]['custody']['finalization_state'] == 'pending'

    report = worker.run_pass(
        rows,
        now=now,
        collect=lambda _uid, _now, _deadline: probe(),
    )
    assert report['attempts'] == 1
    assert report['read_ops'] == 6
    assert report['signatures']['uploaded_unfinalized']['affected_accounts'] == 1
    assert report['accounts'][0]['signatures']['uploaded_unfinalized']['state'] == 'stuck'
    assert report['accounts'][0]['recovery'] is None

    os.chmod(tmp_path, 0o700)
    worker.write_outputs(tmp_path, report, basis_version=1)
    assert json.loads((tmp_path / 'sca-6004.json').read_text())['observations'] == []


def test_firestore_collector_uses_six_projected_reads_with_the_expected_caps():
    now = datetime(2026, 12, 1, 12, tzinfo=timezone.utc)
    reads = []

    class Snapshot:
        exists = True

        def __init__(self, doc_id='', data=None):
            self.id = doc_id
            self._data = data or {}

        def to_dict(self):
            return self._data

    class Aggregation:
        def __init__(self, query):
            self.query = query

        def get(self, **kwargs):
            reads.append(('count', self.query.root, self.query.limit_value, kwargs))
            return [[SimpleNamespace(value=1)]]

    class Query:
        def __init__(self, root):
            self.root = root
            self.filters = []
            self.order = None
            self.limit_value = None
            self.fields = None

        def where(self, *, filter):
            self.filters.append(filter)
            return self

        def order_by(self, field, direction=None):
            self.order = field
            return self

        def select(self, fields):
            self.fields = fields
            return self

        def limit(self, value):
            self.limit_value = value
            return self

        def count(self):
            return Aggregation(self)

        def get(self, **kwargs):
            reads.append(('query', self.root, self.order, self.limit_value, self.fields, kwargs))
            if self.root == 'ledger':
                return [
                    Snapshot(
                        'content-fixture',
                        {
                            'status': 'completed',
                            'completed_at': ts(now, hours=-1),
                            'result': {
                                'failed_segments': 0,
                                'total_segments': 1,
                                'errors': [],
                                'outcome': 'success',
                            },
                        },
                    )
                ]
            if self.order == 'enqueued_at':
                return [Snapshot('oldest-acceptance', {'enqueued_at': ts(now, hours=-80).timestamp()})]
            return [
                Snapshot(
                    'pending-job',
                    {
                        'state': 'retry',
                        'capture_at': ts(now, hours=-80).timestamp(),
                        'enqueued_at': ts(now, hours=-79).timestamp(),
                        'lease_until': ts(now, hours=-1).timestamp(),
                    },
                )
            ]

    class UserReference:
        def get(self, **kwargs):
            reads.append(('user', kwargs))
            return Snapshot('synthetic-user-01')

        def collection(self, name):
            assert name == 'sync_content_ledger'
            return Query('ledger')

    class UserCollection:
        def document(self, _uid):
            return UserReference()

    class Client:
        def collection(self, name):
            return UserCollection() if name == 'users' else Query('jobs')

    result = worker.collect_account(Client(), 'synthetic-user-01', now, time.monotonic() + 60)
    assert result['read_ops'] == 6
    assert len(reads) == 6
    assert all(item[2] == 500 for item in reads if item[0] == 'count')
    assert reads[0][1]['field_paths'] == ['created_at']
    assert [item[2] for item in reads if item[0] == 'query' and item[1] == 'jobs'] == [
        'enqueued_at',
        'capture_at',
    ]
    assert result['latest_completion']['work_scope'] == worker.scope_for('synthetic-user-01', 'content-fixture')


def test_missing_or_mismatched_custody_never_becomes_clear_or_recovered():
    now = datetime(2026, 12, 1, 12, tzinfo=timezone.utc)
    case = candidate(
        affected_work_scope='a' * 64,
        affected_signature='uploaded_unfinalized',
        custody=custody(now, finalization_scope='b' * 64, finalization_state='completed', finalized_at=now),
    )
    result = worker.classify_account(case, probe(), now)
    assert result['signatures']['uploaded_unfinalized']['state'] == 'unknown'
    assert result['recovery'] is None


def test_recovery_requires_same_scope_valid_completion_and_both_events_after_serving():
    now = datetime(2026, 12, 1, 12, tzinfo=timezone.utc)
    scope = 'a' * 64
    case = candidate(
        affected_work_scope=scope,
        affected_signature='uploaded_unfinalized',
        case_served_at=ts(now, hours=-1),
        custody=custody(
            now,
            receipt_scope=scope,
            finalization_scope=scope,
            checked_at=ts(now, seconds=-10),
            finalization_state='completed',
            finalized_at=ts(now, seconds=-20),
        ),
    )
    complete = valid_ledger_completion(ts(now, seconds=-30), scope)
    result = worker.classify_account(case, probe(latest_completion=complete), now)
    assert result['recovery'] == {
        'account': 'synthetic-user-01',
        'signature': 'uploaded_unfinalized',
        'affected_work_scope': scope,
        'recovered_at': '2026-12-01T11:59:40Z',
        'evidence_ref': 'private-fixture-ref',
    }

    before_case = {
        **case,
        'custody': {**case['custody'], 'finalized_at': ts(now, hours=-2)},
    }
    before_serving = worker.classify_account(
        before_case,
        probe(latest_completion=valid_ledger_completion(ts(now, hours=-2), scope)),
        now,
    )
    assert before_serving['recovery'] is None
    unrelated = worker.classify_account(
        case,
        probe(latest_completion=valid_ledger_completion(ts(now, seconds=-30), 'c' * 64)),
        now,
    )
    assert unrelated['recovery'] is None
    invalid_result = valid_ledger_completion(ts(now, seconds=-30), scope)
    invalid_result['result']['failed_segments'] = 1
    assert worker.classify_account(case, probe(latest_completion=invalid_result), now)['recovery'] is None


def test_run_stops_after_first_query_error_and_marks_unvisited_accounts_unknown():
    now = datetime(2026, 12, 1, 12, tzinfo=timezone.utc)
    rows = [candidate(account_ref=f'case-{index}') for index in range(3)]
    calls = []

    def collect(uid, _now, _deadline):
        calls.append(uid)
        raise worker.SafeStop('query_failed')

    report = worker.run_pass(rows, now=now, collect=collect)
    assert calls == ['synthetic-user-01']
    assert report['attempts'] == 1
    assert report['read_ops'] == 6
    assert report['stop_reason'] == 'query_failed'
    assert report['signatures']['whole_lane_stopped']['unknown_accounts'] == 3


def test_report_outputs_have_private_permissions_and_keep_uids_out_of_aggregates(tmp_path):
    now = datetime(2026, 12, 1, 12, tzinfo=timezone.utc)
    candidate_row = candidate(
        affected_work_scope='a' * 64,
        affected_signature='uploaded_unfinalized',
        case_served_at=ts(now, hours=-1),
        custody=custody(
            now,
            receipt_scope='a' * 64,
            finalization_scope='a' * 64,
            checked_at=ts(now, seconds=-10),
            finalization_state='completed',
            finalized_at=ts(now, seconds=-20),
        ),
    )
    report = worker.run_pass(
        [candidate_row],
        now=now,
        collect=lambda uid, _now, _deadline: probe(
            latest_completion=valid_ledger_completion(ts(now, seconds=-30), 'a' * 64)
        ),
    )
    os.chmod(tmp_path, 0o700)
    worker.write_outputs(tmp_path, report, basis_version=1)
    consumer = (tmp_path / 'sca-6004.json').read_text()
    current = (tmp_path / 'current.md').read_text()
    account_list = (tmp_path / 'accounts.json').read_text()
    assert 'synthetic-user-01' in consumer
    assert 'synthetic-user-01' not in current + account_list
    assert json.loads(consumer)['observations'][0]['account'] == 'synthetic-user-01'
    for name in ('current.md', 'accounts.json', 'sca-6004.json'):
        assert (tmp_path / name).stat().st_mode & 0o777 == 0o600


def test_recovery_contract_is_positive_observations_only_and_has_freshness_fields():
    now = datetime(2026, 12, 1, 12, tzinfo=timezone.utc)
    report = worker.summarize([], now=now, attempts=0, read_ops=0, stop_reason=None)
    assert report['observed_at'] == '2026-12-01T12:00:00Z'
    assert report['valid_until'] == '2026-12-02T12:00:00Z'
    assert all(
        metric
        == {
            'affected_accounts': 0,
            'assessed_accounts': 0,
            'unknown_accounts': 0,
            'oldest_stuck_age_seconds': 0,
        }
        for metric in report['signatures'].values()
    )
