"""Operator gates for one blocking Python hold. Synthetic accounts only."""

from copy import deepcopy
import json
import os
import stat
from types import SimpleNamespace

import pytest

from database import batch_engine_pin as fence, batch_pipeline_privacy
from database.batch_pipeline_privacy import privacy_owner_key
from database.batch_pipeline_staging import artifact_id
from scripts import go_handback_release_hold as tool
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from utils.batch_pipeline import go_session

UID, CONTENT, JOB = 'synthetic-owner', 'b' * 64, 'bp_' + 'c' * 32
KEY = privacy_owner_key(UID)
HANDLE = 'bp_go_' + 'd' * 64
OWNER = ('batch_pipeline_prod_owners', KEY)
ROW = ('users', UID, 'sync_content_ledger', CONTENT)
INTAKE = ('batch_pipeline_prod_intakes', JOB)
GROUP = ('batch_pipeline_prod_coalesce_groups', 'group')
ARTIFACT = ('batch_pipeline_prod_artifacts', artifact_id('source', 'gs://held/source#1'))
PRIVACY = (tool.PRIVACY_COLLECTION, KEY)


class Database(StrictFirestore):
    """Adds the SDK's read-only transactions and a hook that runs before a write transaction."""

    before_write = None

    def transaction(self, max_attempts=None, read_only=False):
        assert max_attempts == 1 or not read_only
        if not read_only and self.before_write:
            hook, self.before_write = self.before_write, None
            hook()
        tx = super().transaction(max_attempts)
        tx._read_only = read_only
        return tx


@pytest.fixture
def db():
    return Database(
        {
            OWNER: {
                'batch_engine': 'to_python',
                'batch_engine_epoch': 1,
                fence.EXTERNAL_PIN: True,
                tool.CURSOR: 'a' * 64,
                'watermark': 5,
            },
            ROW: {
                'owner_id': UID,
                'status': 'processing',
                'dispatch_protocol': 'batch_v1',
                'job_id': JOB,
                'batch_pipeline': {'namespace': 'batch_pipeline_prod'},
            },
            INTAKE: {
                'owner_id': UID,
                'content_id': CONTENT,
                'segment_ids': [],
                'coalesce_group': 'group',
                'privacy_generation': 3,
            },
            GROUP: {
                'owner_id': UID,
                'state': 'sealed',
                'mode': 'individual',
                'members': [
                    {
                        'content_id': CONTENT,
                        'job_id': JOB,
                        'item': {'segment_id': 'source'},
                        'uri': 'gs://held/source#1',
                    }
                ],
            },
            ARTIFACT: {'owner_id': UID, 'kind': 'audio'},
            PRIVACY: {'generation': 3},
        }
    )


@pytest.fixture
def call(db, tmp_path, monkeypatch, capsys):
    folder = tmp_path / 'private'
    folder.mkdir(mode=0o700)
    target, undo = folder / 'target.json', folder / 'undo.json'
    target.write_text(json.dumps({'uid': UID, 'content_id': CONTENT}))
    target.chmod(0o600)
    monkeypatch.delenv('FIRESTORE_EMULATOR_HOST', raising=False)
    monkeypatch.delenv('FIRESTORE_DATABASE_ID', raising=False)

    def client(*, project, database):
        assert (project, database) == ('based-hardware', 'omi-uc1')
        return db

    monkeypatch.setattr(tool.firestore, 'Client', client)

    def invoke(*flags, tier='prod-operator'):
        monkeypatch.setenv('GCP_AGENT_TIER', tier)
        code = tool.main(['--target-file', str(target), *flags])
        out = capsys.readouterr()
        for private in (UID, CONTENT, JOB, KEY, 'gs://'):
            assert private not in out.out + out.err
        report = json.loads(out.out)
        assert code == (report['outcome'] not in ('eligible', 'committed', 'already_repaired', 'already_restored'))
        return report

    invoke.target, invoke.undo = target, undo
    return invoke


def apply(call):
    plan = call(tier='ro-prod')['plan_sha256']
    return call('--apply', '--plan-sha256', plan, '--undo-file', str(call.undo))


def test_dry_run_writes_nothing(db, call):
    before = deepcopy(db.rows)
    report = call(tier='ro-prod')
    assert (report['outcome'], report['mode'], report['would_delete']) == ('eligible', 'dry_run', 1)
    assert report['pin'] == ['to_python', 1] and report['documents_read'] == 6
    assert db.rows == before and not any(tx.has_written for tx in db.transactions)
    assert os.listdir(call.target.parent) == ['target.json']


def test_apply_deletes_only_the_row_after_saving_it(db, call):
    before = deepcopy(db.rows)

    def saved_first():
        assert stat.S_IMODE(call.undo.stat().st_mode) == 0o600
        assert json.loads(call.undo.read_text())['row'] == before[ROW]

    db.before_write = saved_first
    report = apply(call)
    assert (report['outcome'], report['row_after']) == ('committed', 'absent')
    assert db.before_write is None
    assert db.rows == {k: v for k, v in before.items() if k != ROW}


@pytest.mark.parametrize(
    'path, change, reason',
    [
        (ROW, {'status': 'completed'}, 'row_shape'),
        (OWNER, {'batch_engine_epoch': 2}, 'changed_since_read'),
        (OWNER, {tool.CURSOR: 'a' * 63 + 'b'}, 'changed_since_read'),
        (OWNER, {'batch_engine': 'to_go'}, 'owner_state'),
        (INTAKE, {'segment_ids': ['unit']}, 'python_work_exists'),
    ],
)
def test_lost_compare_and_set_writes_nothing(db, call, path, change, reason):
    db.before_write = lambda: db.rows[path].update(change)
    report = apply(call)
    assert (report['outcome'], report['reason']) == ('refused', reason)
    assert ROW in db.rows and not any(tx.has_written for tx in db.transactions)


def test_unrelated_owner_counters_do_not_lose_the_compare_and_set(db, call):
    db.before_write = lambda: db.rows[OWNER].update(watermark=6)
    assert apply(call)['outcome'] == 'committed'


@pytest.mark.parametrize(
    'path, change, reason',
    [
        (OWNER, {'batch_engine': 'go'}, 'owner_state'),
        (OWNER, {'batch_engine': 'python', 'batch_engine_epoch': 2}, 'owner_state'),
        (OWNER, {fence.EXTERNAL_PIN: False}, 'owner_state'),
        (OWNER, {tool.CURSOR: CONTENT}, 'row_behind_cursor'),
        (ROW, {'status': 'owner_cancelled'}, 'row_shape'),
        (ROW, {'result': {}}, 'row_shape'),
        (INTAKE, {'owner_cancelled_at': 1}, 'owner_cancelled'),
        (INTAKE, {'coalesce_target': 'bp_other'}, 'python_work_exists'),
        (GROUP, {'mode': 'merged'}, 'group_state'),
        (GROUP, {'state': 'done'}, 'group_state'),
        (ARTIFACT, {'cleanup_after': 1}, 'held_audio'),
        (PRIVACY, {'blocked': True}, 'privacy_blocked'),
        (PRIVACY, {'generation': 4}, 'privacy_changed'),
    ],
)
def test_wrong_state_is_refused(db, call, path, change, reason):
    db.rows[path].update(change)
    report = call(tier='ro-prod')
    assert (report['outcome'], report['reason']) == ('refused', reason)


@pytest.mark.parametrize('replacement', [None, {'engine': 'go', 'job_id': HANDLE}])
def test_already_repaired_is_a_no_op(db, call, replacement):
    db.rows.pop(ROW)
    if replacement:
        db.rows[ROW] = replacement
    before = deepcopy(db.rows)
    report = call('--apply', '--plan-sha256', 'x', '--undo-file', str(call.undo))
    assert report['outcome'] == 'already_repaired'
    assert db.rows == before and not call.undo.exists()


def test_undo_restores_the_exact_row(db, call):
    before = deepcopy(db.rows)
    apply(call)
    assert call('--undo', '--undo-file', str(call.undo), tier='ro-prod')['would_create'] == 1
    assert ROW not in db.rows
    report = call('--undo', '--apply', '--undo-file', str(call.undo))
    assert (report['outcome'], report['row_after']) == ('committed', 'python_hold')
    assert db.rows == before
    assert call('--undo', '--apply', '--undo-file', str(call.undo))['outcome'] == 'already_restored'


@pytest.mark.parametrize(
    'path, change, reason',
    [
        (ROW, {'engine': 'go', 'job_id': HANDLE}, 'row_replaced'),
        (OWNER, {tool.CURSOR: 'a' * 63 + 'b'}, 'changed_since_read'),
        (OWNER, {'batch_engine': 'python', 'batch_engine_epoch': 2}, 'owner_state'),
    ],
)
def test_undo_never_overwrites_a_later_state(db, call, path, change, reason):
    apply(call)
    db.before_write = lambda: db.rows.setdefault(path, {}).update(change)
    report = call('--undo', '--apply', '--undo-file', str(call.undo))
    assert (report['outcome'], report['reason']) == ('refused', reason)


def test_apply_needs_the_operator_tier_the_approved_plan_and_a_new_undo_file(db, call):
    flags = ('--apply', '--undo-file', str(call.undo), '--plan-sha256')
    assert call(*flags, 'x', tier='ro-prod')['reason'] == 'wrong_tier'
    assert call(*flags, 'x')['reason'] == 'plan_changed'
    assert call('--apply', '--plan-sha256', 'x')['reason'] == 'undo_file_required'
    call.undo.write_text('earlier copy')
    assert apply(call)['reason'] == 'FileExistsError'
    assert call.undo.read_text() == 'earlier copy' and ROW in db.rows


def test_target_file_must_be_private(call):
    call.target.chmod(0o644)
    assert call(tier='ro-prod')['reason'] == 'private_file_mode'


def test_lost_commit_reply_is_reported_from_a_readback(db, call, monkeypatch):
    run = tool.Repair.run

    def lose_reply(self, body, *, read_only=False):
        result = run(self, body, read_only=read_only)
        if not read_only:
            raise TimeoutError(UID)
        return result

    monkeypatch.setattr(tool.Repair, 'run', lose_reply)
    report = apply(call)
    assert (report['outcome'], report['row_after']) == ('uncertain_commit', 'absent')


@pytest.mark.parametrize('cancelled, status', [(False, 'go_session_receipt'), (True, 'owner_cancelled')])
def test_handback_then_writes_go_s_own_receipt(db, call, monkeypatch, cancelled, status):
    """The real handback conflicts before the repair and finishes after it, keeping a cancellation."""
    monkeypatch.setattr(
        go_session, 'sealed_receipts', lambda _u, _e, after: [(CONTENT, HANDLE, cancelled)] if after < CONTENT else []
    )
    monkeypatch.setattr(batch_pipeline_privacy, 'assert_batch_write_allowed', lambda *_a, **_k: 3)
    store = SimpleNamespace(client=SimpleNamespace(transaction=db.transaction, collection=db.collection))
    store.namespace = 'batch_pipeline_prod'
    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')

    with pytest.raises(fence.GoCustodyConflict, match='conflicting durable custody'):
        fence.finish_external_go_handback(store, UID, 1)
    apply(call)
    assert fence.finish_external_go_handback(store, UID, 1).engine == 'to_python'
    row = db.rows[ROW]
    assert (row['engine'], row['engine_epoch'], row['job_id'], row['status']) == ('go', 1, HANDLE, status)
    assert fence.finish_external_go_handback(store, UID, 1) == fence.EnginePin('python', 2)
