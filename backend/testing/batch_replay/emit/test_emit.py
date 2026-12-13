from datetime import datetime
import json
from pathlib import Path

import pytest

from testing.batch_replay.emit.canonical import canonical, seconds
from testing.batch_replay.emit.extract import extract
from testing.batch_replay.emit.records import Emitter
from testing.batch_replay.emit.tap import StoreTap, mirror_refresh_tap


class Transaction:
    def __init__(self):
        self.rows = {}

    def get(self, table, key):
        return self.rows.get((table, key), {})

    def put(self, table, key, row):
        self.rows[table, key] = row


def intake(content):
    return {'owner_id': 'owner', 'content_id': content, 'segment_ids': ['unit'], 'accepted_at': 3}


class RetryingStore:
    namespace = 'batch_pipeline_test_replay'

    def run(self, body):
        body(Transaction())
        return body(Transaction())


@pytest.fixture
def emitter():
    return Emitter('synthetic', '0' * 40, '1' * 64, lambda: 3)


def test_retry_publishes_only_successful_attempt(emitter):
    attempts = iter(['aborted', 'committed'])
    tap = StoreTap(RetryingStore(), emitter)
    tap.run(lambda tx: tx.put('intakes', 'job', intake(next(attempts))))
    assert [row['key']['subject']['id'] for row in emitter.records] == ['committed']
    assert emitter.records[0]['key']['seq'] == 1


def test_failed_transaction_publishes_nothing(emitter):
    tap = StoreTap(RetryingStore(), emitter)

    def fail(tx):
        tx.put('intakes', 'job', intake('aborted'))
        raise RuntimeError('rollback')

    with pytest.raises(RuntimeError, match='rollback'):
        tap.run(fail)
    assert not emitter.records


def test_refresh_hooks_are_scoped_and_deduplicated(emitter):
    from database import batch_pipeline_shadow_hook

    original = batch_pipeline_shadow_hook.mirror_refresh
    tap = StoreTap(RetryingStore(), emitter, lookup=lambda _table, _key: intake('upload'))
    with mirror_refresh_tap(tap):
        for _ in range(2):
            batch_pipeline_shadow_hook.mirror_refresh(tap.namespace, [('intakes', 'job')])
    assert batch_pipeline_shadow_hook.mirror_refresh is original
    assert len(emitter.records) == 1


def test_jcs_and_decimal_seconds():
    assert canonical({'\ue000': 0.000001, '\U0001f600': 1e21, 'a': -0.0}) == (
        '{"a":0,"😀":1e+21,"\ue000":0.000001}'.encode()
    )
    assert [seconds(x) for x in ('0.0005', '1.0015', '-0.0001')] == ['0.000', '1.002', '0.000']


@pytest.mark.parametrize(
    'table,before,after,boundary',
    [
        ('intakes', None, intake('upload'), 'intake'),
        ('jobs', {}, {'state': 'ready', 'duration_seconds': 2, 'capture_at': 1}, 'admission'),
        ('jobs', {'state': 'ready'}, {'state': 'leased', 'token': 'l', 'attempt': 1, 'lease_until': 123}, 'lease'),
        ('jobs', {'state': 'leased'}, {'state': 'result_ready'}, 'complete'),
        ('jobs', {'state': 'leased'}, {'state': 'retry', 'available_at': 7}, 'retry'),
        ('jobs', {'state': 'leased'}, {'state': 'quarantined'}, 'quarantine'),
        ('jobs', {'state': 'retry'}, {'state': 'dead_letter'}, 'dead_letter'),
        ('jobs', {'state': 'committed'}, {'state': 'committed', 'recovery_state': 'recovered'}, 'recovery'),
        ('results', {}, {'log_sequence': 1, 'capture_at': 1, 'projection_state': 'pending'}, 'merge_commit'),
        ('results', {'projection_state': 'pending'}, {'projection_state': 'persisted'}, 'projection_assign'),
        ('results', {'projection_state': 'persisted'}, {'projection_state': 'ready'}, 'projection_part'),
        ('results', {'projection_state': 'pending'}, {'projection_state': 'quarantine_held'}, 'projection_hold'),
        ('content', {'status': 'processing'}, {'status': 'completed'}, 'upload_complete'),
        ('content', {'status': 'completed'}, {'status': 'completed', 'usage_committed_seconds': 1}, 'usage_commit'),
        ('results', {'owner_id': 'owner'}, None, 'purge'),
        ('artifacts', {'owner_id': 'owner'}, None, 'retention_delete'),
        ('jobs', {'state': 'retry'}, {'state': 'allowance_held'}, 'allowance_hold'),
        ('jobs', {'state': 'allowance_held'}, {'state': 'ready'}, 'allowance_release'),
        ('jobs', {'state': 'allowance_held'}, {'state': 'dead', 'dead_letter_reason': 'input_expiring'}, 'expire'),
    ],
)
def test_extracts_boundary(table, before, after, boundary):
    after = None if after is None else {'owner_id': 'owner', **after}
    records, attributed = extract(table, 'owner/unit', before, after, 3)
    assert attributed
    assert boundary in [row['key']['boundary'] for row in records]


def test_unknown_write_has_no_attribution():
    assert extract('new_table', 'id', {}, {'state': 'unknown'}, 3) == ([], False)


def test_go_golden_wire_bytes():
    golden = Path(__file__).resolve().parents[4] / 'backend-go/internal/batchcompare/testdata/golden'
    paths = sorted(golden.glob('*.events.json'))
    assert paths, 'merge the batchcompare wire contract before checking goldens'
    count = 0
    for path in paths:
        for fixture in json.loads(path.read_bytes()):
            assert canonical(fixture['record']) == fixture['canonical'].encode()
            count += 1
    assert count >= 30


def test_committed_intake_matches_golden():
    golden = Path(__file__).resolve().parents[4] / 'backend-go/internal/batchcompare/testdata/golden/01.events.json'
    fixture = json.loads(golden.read_bytes())[0]
    envelope = fixture['record']['envelope']
    emitter = Emitter(
        envelope['case'],
        envelope['impl_sha'],
        envelope['policy_digest'],
        lambda: datetime.fromisoformat(envelope['emitted_at']).timestamp(),
    )
    StoreTap(RetryingStore(), emitter).run(
        lambda tx: tx.put(
            'intakes',
            'py-job',
            {'owner_id': 'replay-owner', 'content_id': 'replay-upload', 'segment_ids': ['a', 'b'], 'accepted_at': 3},
        )
    )
    # The first fixture also exercises Unicode in optional side-local evidence.
    emitter.records[0]['evidence'] = fixture['record']['evidence']
    assert emitter.jsonl() == fixture['canonical'].encode() + b'\n'


def test_allowance_expiry_emits_one_terminal_boundary():
    before = {'state': 'allowance_held', 'owner_id': 'synthetic'}
    after = {**before, 'state': 'dead', 'dead_letter_reason': 'input_expiring'}
    records, covered = extract('jobs', 'synthetic-unit', before, after, 0)
    assert covered
    assert [(record['key']['boundary'], record['disposition']) for record in records] == [
        ('expire', 'expired_unfunded')
    ]
