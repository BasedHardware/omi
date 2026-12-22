"""Synthetic operator gates. No cloud credentials or workerd required."""

from copy import deepcopy
import json
import os
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from database.batch_pipeline_privacy import privacy_owner_key
from scripts import go_handback_continue as tool
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from utils.batch_pipeline import go_session

ROW = ['synthetic-owner', 7, 'a' * 64]
RAMP = ('rollout_cohorts', '_ramp')
OWNER = ('batch_pipeline_prod_owners', privacy_owner_key(ROW[0]))
LEDGER = ('users', ROW[0], 'sync_content_ledger', ROW[2])
PRIVACY = (tool.PRIVACY_COLLECTION, OWNER[1])
CANARY = ['synthetic-canary', 7, ROW[2]]


def seed(uid, *, done=False, namespace='batch_pipeline_prod'):
    key = privacy_owner_key(uid)
    return {
        (f'{namespace}_owners', key): (
            {'batch_engine': 'python', 'batch_engine_epoch': 8}
            if done
            else {
                'batch_engine': 'to_python',
                'batch_engine_epoch': 7,
                tool.CURSOR: ROW[2],
                tool.fence.EXTERNAL_PIN: True,
            }
        ),
        ('users', uid): {'uid': uid},
        (tool.PRIVACY_COLLECTION, key): {tool.GO_BATCH_CUSTODY: True},
        ('users', uid, 'sync_content_ledger', ROW[2]): {
            'engine': 'go',
            'engine_epoch': 7,
            'job_id': 'bp_go_' + '1' * 64,
            'status': 'owner_cancelled',
        },
    }


@pytest.fixture
def plane(monkeypatch):
    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    monkeypatch.setenv('GO_BATCH_SESSION_UID_ALLOWLIST', 'protected')
    monkeypatch.setenv('GO_BATCH_SESSION_EDGE_KEY', 'x' * 32)
    monkeypatch.setenv('GO_BATCH_WORKERD_URL', tool.WORKERD)
    monkeypatch.setenv('GO_BATCH_WORKERD_AUDIENCE', tool.WORKERD)
    monkeypatch.delenv('FIRESTORE_EMULATOR_HOST', raising=False)
    db = StrictFirestore(
        {
            **seed(ROW[0]),
            **seed(CANARY[0], done=True),
            RAMP: {
                'schema_version': 1,
                'revision': 12,
                'envs': {
                    'prod': {
                        'locked_by': 'release',
                        'percents': {tool.go_batch.GO_BATCH_BUCKET_PERCENT: 0},
                    }
                },
            },
        }
    )
    db.project = 'based-hardware'
    db._database = 'omi-uc1'
    store = tool.FirestoreStore('batch_pipeline_prod', firestore_client=db)
    monkeypatch.setattr(
        store, 'run_read_only', lambda body: body(SimpleNamespace(transaction=db.transaction(), read_budget=None))
    )
    monkeypatch.setattr(tool, 'FirestoreStore', lambda namespace: store)
    delay = Mock()
    monkeypatch.setattr(tool, 'time', SimpleNamespace(sleep=delay))
    seal = Mock(side_effect=AssertionError('unexpected workerd call'))
    monkeypatch.setattr(go_session, 'sealed_receipts', seal)
    return SimpleNamespace(db=db, rows=db.rows, seal=seal, delay=delay, store=store)


def invoke(capsys, rows, flags=(), expected='stopped'):
    reader, writer = os.pipe()
    with os.fdopen(writer, 'wb') as stream:
        stream.write(json.dumps([12, rows]).encode())
    with os.fdopen(reader, 'rb') as stream:
        code = tool.main(flags, stream)
    assert code == int(expected not in ('eligible', 'complete'))
    assert capsys.readouterr() == (f'outcome={expected}\n', '')


def test_default_read_only(plane, capsys):
    before = deepcopy(plane.rows)
    invoke(capsys, [ROW], expected='eligible')
    assert plane.rows == before and not any(tx.has_written for tx in plane.db.transactions)
    plane.seal.assert_not_called()


@pytest.mark.parametrize(
    'rows,flags',
    [
        ([], ()),
        ([ROW], ('--uid', ROW[0])),
        ([ROW], ('--apply',)),
        ([ROW, ROW], ()),
        ([ROW, CANARY], ('--apply-canary',)),
        ([ROW], ('--apply-after-canary',)),
        ([ROW, CANARY], ('--apply-after-canary',)),
        ([['protected', 7, ROW[2]]], ()),
        ([[ROW[0], True, ROW[2]]], ()),
        ([[ROW[0], 8, ROW[2]]], ()),
        ([[ROW[0], 7, '']], ()),
        ([[ROW[0], 7, 'A' * 64]], ()),
        ([[ROW[0], 7, 'b' * 64]], ()),
    ],
)
def test_no_unscoped_apply_or_bad_input(plane, capsys, rows, flags):
    invoke(capsys, rows, flags)
    plane.seal.assert_not_called()


@pytest.mark.parametrize(
    'path,change',
    [
        (OWNER, {'batch_engine': 'to_go'}),
        (OWNER, {tool.fence.EXTERNAL_PIN: 1}),
        (OWNER, {tool.CURSOR: None}),
        (OWNER, {'batch_engine_epoch': 8}),
        (RAMP, {'revision': 13}),
        (RAMP, {'envs': {'prod': {'locked_by': 'release'}}}),
        (RAMP, {'envs': {'prod': {'percents': {tool.go_batch.GO_BATCH_BUCKET_PERCENT: 0}}}}),
        (RAMP, {'envs': {'prod': {'locked_by': 'release', 'percents': {tool.go_batch.GO_BATCH_BUCKET_PERCENT: 1}}}}),
        (PRIVACY, {'go_deleting': True}),
        (PRIVACY, {'purging': True}),
        (('users', ROW[0]), {'uid': 'other'}),
        (('users', ROW[0]), {'migration_status': 'active'}),
        (LEDGER, {'job_id': 'invalid'}),
        (LEDGER, {'engine_epoch': 6}),
    ],
)
def test_preconditions(plane, capsys, path, change):
    plane.rows[path].update(change)
    invoke(capsys, [ROW], ('--apply-canary',))
    plane.seal.assert_not_called()


def test_real_projection_bounded_and_paced(plane, capsys):
    plane.seal.side_effect = [[(key * 64, 'bp_go_' + key * 64, True)] for key in 'bc']
    invoke(capsys, [CANARY, ROW], ('--apply-after-canary',), 'page_limit')
    assert [call.args for call in plane.seal.call_args_list] == [(ROW[0], 7, char * 64) for char in 'ab']
    assert [call.args for call in plane.delay.call_args_list] == [(2,), (2,)]
    assert plane.rows[OWNER][tool.CURSOR] == 'c' * 64
    assert plane.rows[(*LEDGER[:-1], 'c' * 64)]['status'] == 'owner_cancelled'


def test_drift_between_screen_and_call(plane, capsys):
    plane.delay.side_effect = lambda _: plane.rows[RAMP].update(revision=13)
    invoke(capsys, [ROW], ('--apply-canary',))
    plane.seal.assert_not_called()


def test_conflict_rereads_and_aborts_remaining_batch(plane, capsys, monkeypatch):
    other = ['another-owner', *ROW[1:]]
    plane.rows.update(seed(other[0]))
    observe = Mock(wraps=tool.observe)
    monkeypatch.setattr(tool, 'observe', observe)
    plane.seal.side_effect = tool.fence.GoCustodyConflict('private ' + ROW[0] + ROW[2])
    invoke(capsys, [CANARY, ROW, other], ('--apply-after-canary',))
    plane.seal.assert_called_once()
    assert [call.args[1] for call in observe.call_args_list] == [CANARY, ROW, other, ROW, ROW]


@pytest.mark.parametrize(
    'change',
    [
        {},
        {'batch_engine_epoch': 9},
        {'batch_engine': 'python', 'batch_engine_epoch': 8},
        {tool.CURSOR: '0' * 64},
        {tool.fence.EXTERNAL_PIN: False},
    ],
)
def test_refuse_ambiguous_readback(plane, capsys, monkeypatch, change):
    def finish(*args):
        plane.rows[OWNER].update(change)
        return tool.fence.EnginePin('to_python', 7)

    monkeypatch.setattr(tool.fence, 'finish_external_go_handback', finish)
    invoke(capsys, [ROW], ('--apply-canary',))
    plane.delay.assert_called_once()


@pytest.mark.parametrize('change', ['ramp', 'generation', 'result'])
def test_changed_authority_or_wrong_result_stops_after_page(plane, capsys, monkeypatch, change):
    def finish(*args):
        plane.rows[OWNER][tool.CURSOR] = 'b' * 64
        plane.rows[(*LEDGER[:-1], 'b' * 64)] = plane.rows[LEDGER]
        if change == 'ramp':
            plane.rows[RAMP]['revision'] += 1
        elif change == 'generation':
            plane.rows[PRIVACY]['generation'] = 1
        else:
            return tool.fence.EnginePin('python', 8)
        return tool.fence.EnginePin('to_python', 7)

    monkeypatch.setattr(tool.fence, 'finish_external_go_handback', finish)
    invoke(capsys, [ROW], ('--apply-canary',))
    plane.delay.assert_called_once()


@pytest.mark.parametrize(
    'key', ['GO_BATCH_SESSION_UID_ALLOWLIST', 'GO_BATCH_SESSION_EDGE_KEY', 'GO_BATCH_WORKERD_URL', 'OMI_ENV_STAGE']
)
def test_missing_runtime(plane, capsys, monkeypatch, key):
    monkeypatch.delenv(key)
    invoke(capsys, [ROW])
    plane.seal.assert_not_called()
