"""One-shot operator. Use the strict store and synthetic seal responses."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
import os
from types import SimpleNamespace
from unittest.mock import patch

from google.cloud import firestore
import pytest

from scripts import go_handback_start as tool
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestoreTransaction
from tests.unit.test_go_handback_continue import LEDGER, OWNER, PRIVACY, RAMP, ROW, plane  # noqa: F401

APPLY = ('--apply-canary',)
FIRST = [ROW[2], 'bp_go_' + '1' * 64, True]
SECOND = ['b' * 64, 'bp_go_' + '2' * 64, False]


@pytest.fixture
def start(plane, monkeypatch):
    owner = plane.rows[OWNER]
    owner['batch_engine'] = 'to_go'
    del owner[tool.CURSOR]
    plane.rows[RAMP]['revision'] = 92
    plane.rows[RAMP]['envs']['prod']['locked_by'] = 'lead'
    monkeypatch.setattr(tool.fence, 'external_batch_rollback_active', lambda: True)
    monkeypatch.setattr(tool, 'time', SimpleNamespace(sleep=plane.delay))
    monkeypatch.setattr(tool, 'configure_runtime_percent', lambda: None)
    # Model the SDK timeout keywords and the field-delete sentinel on the strict fake.
    read = plane.db.get_all
    monkeypatch.setattr(
        plane.db, 'get_all', lambda refs, *, transaction, timeout, retry: read(refs, transaction=transaction)
    )
    update = StrictFirestoreTransaction.update

    def patched(tx, ref, patch):
        update(tx, ref, {k: v for k, v in patch.items() if v is not firestore.DELETE_FIELD})
        for key, value in patch.items():
            if value is firestore.DELETE_FIELD:
                plane.rows[ref.path].pop(key, None)

    monkeypatch.setattr(StrictFirestoreTransaction, 'update', patched)
    return plane


def request(page=(FIRST, SECOND), **changes):
    proof = dict(
        owner_key=OWNER[1],
        epoch=7,
        at=datetime.now(timezone.utc).isoformat(),
        stage='needs_park',
        sql_clear=True,
        refused=False,
        erased=False,
        sealed_through=None,
        chunks=0,
        publish=0,
        summary=0,
        purges=0,
        uncommitted=0,
        committed=len(page),
        cancelled=sum(row[2] for row in page),
    )
    proof.update(changes)
    return [92, ROW[0], ROW[1], proof, list(page)]


def terminal(page=(FIRST, SECOND), **changes):
    result = request(page, stage='check_ledger' if page else 'no_cursor', sealed_through=7)
    result[3].update(changes)
    return result


def invoke(capsys, data, flags=(), expected='stopped', *, reply=None, verify=False):
    reader, writer = os.pipe()
    with os.fdopen(writer, 'wb') as sender, os.fdopen(reader, 'rb') as receiver:
        sender.write(json.dumps(data).encode() + b'\n')
        sender.flush()

        def report(text, **kwargs):
            print(text, **kwargs)
            if text == 'outcome=verify_seal':
                if reply is not None:
                    sender.write(json.dumps(reply()).encode() + b'\n')
                sender.close()

        with patch.object(tool, 'print', report, create=True):
            code = tool.main(flags, receiver)
    assert code == int(expected == 'stopped')
    first = 'outcome=verify_seal\n' if verify else ''
    assert capsys.readouterr() == (first + f'outcome={expected}\n', '')


def test_operator_handback_works_at_percent_100_and_any_revision(start, monkeypatch):
    """The signed request names the revision; serving's percent-zero rule no longer gates the operator path."""
    start.rows[RAMP]['revision'] = 141
    start.rows[RAMP]['envs']['prod']['percents'] = {'go-batch-bucket-percent': 100}
    monkeypatch.setattr(tool.fence, 'external_batch_rollback_active', lambda: False)
    page = [FIRST]
    start.seal.side_effect = [[tuple(r) for r in page], []]

    def signed(data):
        data[0] = 141
        return data

    assert (
        tool.run(start.store, signed(request(page)), apply=True, terminal_screen=lambda: signed(terminal(page)))
        == 'complete'
    )
    assert start.rows[OWNER] == {'batch_engine': 'python', 'batch_engine_epoch': 8}


def test_dry_run(start, capsys):
    before = deepcopy(start.rows)
    invoke(capsys, request(), expected='eligible')
    assert start.rows == before and not any(tx.has_written for tx in start.db.transactions)
    start.seal.assert_not_called()


@pytest.mark.parametrize('page', [[], [FIRST], [FIRST, SECOND]])
@pytest.mark.parametrize('existing', [True, False])
def test_canary(start, page, existing):
    if not existing:
        del start.rows[LEDGER]
    start.seal.side_effect = [[tuple(r) for r in page], []] if page else [[]]
    assert tool.run(start.store, request(page), apply=True, terminal_screen=lambda: terminal(page)) == 'complete'
    assert start.rows[OWNER] == {'batch_engine': 'python', 'batch_engine_epoch': 8}
    assert [c.args for c in start.seal.call_args_list] == [(ROW[0], 7, '')] + (
        [(ROW[0], 7, page[-1][0])] if page else []
    )
    for content, handle, cancelled in page:
        saved = start.rows[(*LEDGER[:-1], content)]
        assert saved['job_id'] == handle and saved['engine_epoch'] == 7 and saved['engine'] == 'go'
        assert saved['status'] == ('owner_cancelled' if cancelled else 'go_session_receipt')


@pytest.mark.parametrize(
    'change',
    [
        {'owner_key': 'x'},
        {'epoch': 8},
        {'stage': 'needs_seal'},
        {'sql_clear': False},
        {'sealed_through': 8},
        {'sealed_through': 0},
        {'sealed_through': -1},
        {'sealed_through': True},
        {'refused': True},
        {'erased': True},
        {'chunks': 1},
        {'publish': 1},
        {'summary': 1},
        {'purges': 1},
        {'uncommitted': 1},
        {'committed': 3},
        {'cancelled': 0},
        {'cancelled': True},
        {'at': (datetime.now(timezone.utc) - timedelta(minutes=3)).isoformat()},
        {'at': (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat()},
        {'page': [SECOND, FIRST]},
        {'page': [FIRST, FIRST]},
        {'page': [[FIRST[0], FIRST[1], 1]]},
    ],
)
def test_reject_bad_screen(start, capsys, change):
    invoke(capsys, request(**change), APPLY)
    assert not any(tx.has_written for tx in start.db.transactions)
    start.seal.assert_not_called()


def test_page_bound(start):
    page = [[f'{i:064x}', f'bp_go_{i:064x}', False] for i in range(101)]
    with pytest.raises(ValueError):
        tool.run(start.store, request(page), apply=True, terminal_screen=lambda: terminal(page))
    start.seal.side_effect = [[tuple(r) for r in page[:100]], []]
    assert (
        tool.run(start.store, request(page[:100]), apply=True, terminal_screen=lambda: terminal(page[:100]))
        == 'complete'
    )
    assert start.seal.call_count == 2


@pytest.mark.parametrize(
    'path,change',
    [
        (LEDGER, {'engine_epoch': 6}),
        (LEDGER, {'job_id': SECOND[1]}),
        (LEDGER, {'engine': 'python'}),
        (LEDGER, {'status': 'go_session_receipt'}),
        (LEDGER, {'status': 'pending'}),
        (OWNER, {'batch_engine_epoch': 8}),
        (OWNER, {'batch_engine': 'go'}),
        (OWNER, {'batch_engine': 'to_python'}),
        (OWNER, {tool.CURSOR: ''}),
        (OWNER, {tool.fence.EXTERNAL_PIN: 1}),
        (PRIVACY, {'purging': True}),
        (('users', ROW[0]), {'private_cloud_sync_enabled': False}),
        (RAMP, {'revision': 93}),
    ],
)
def test_preexisting_conflict(start, capsys, path, change):
    start.rows[path].update(change)
    before = deepcopy(start.rows)
    invoke(capsys, request(), APPLY)
    assert start.rows == before
    start.seal.assert_not_called()


@pytest.mark.parametrize('change', [{'locked_by': 'other'}, {'locked_by': ' '}])
def test_lock_is_required(start, capsys, change):
    start.rows[RAMP]['envs']['prod'].update(change)
    invoke(capsys, request(), APPLY)
    assert not any(tx.has_written for tx in start.db.transactions)


@pytest.mark.parametrize(
    'path,change',
    [
        (OWNER, {'batch_engine_epoch': 8}),
        (RAMP, {'revision': 93}),
        (PRIVACY, {'generation': 1}),
        (LEDGER, {'status': 'go_session_receipt'}),
    ],
)
def test_change_during_park(start, monkeypatch, capsys, path, change):
    park = tool.fence.park_external_go_owner

    def race(*args, **kwargs):
        start.rows[path].update(change)
        return park(*args, **kwargs)

    monkeypatch.setattr(tool.fence, 'park_external_go_owner', race)
    invoke(capsys, request(), APPLY)
    assert not any(tx.has_written for tx in start.db.transactions)
    start.seal.assert_not_called()


@pytest.mark.parametrize(
    'response', [[], [tuple(SECOND)], [(FIRST[0], FIRST[1], False), tuple(SECOND)], TimeoutError()]
)
def test_no_release_on_wrong_workerd_page(start, capsys, response):
    start.seal.side_effect = [response]
    invoke(capsys, request(), APPLY)
    assert start.rows[OWNER]['batch_engine'] == 'to_python' and tool.CURSOR not in start.rows[OWNER]
    assert start.seal.call_count == 1 and (*LEDGER[:-1], SECOND[0]) not in start.rows


@pytest.mark.parametrize('mode', ['conflict', 'generation', 'ramp', 'missing', 'extra_page', 'timeout'])
def test_terminal_fence(start, capsys, mode):
    def seal(uid, epoch, cursor):
        if not cursor:
            return [tuple(FIRST), tuple(SECOND)]
        if mode == 'conflict':
            start.rows[LEDGER]['status'] = 'go_session_receipt'
        elif mode == 'generation':
            start.rows[PRIVACY]['generation'] = 1
        elif mode == 'ramp':
            start.rows[RAMP]['revision'] += 1
        elif mode == 'missing':
            del start.rows[LEDGER]
        elif mode == 'extra_page':
            return [('c' * 64, SECOND[1], False)]
        elif mode == 'timeout':
            raise TimeoutError
        return []

    start.seal.side_effect = seal
    invoke(capsys, request(), APPLY, reply=terminal, verify=mode not in ('extra_page', 'timeout'))
    assert start.rows[OWNER]['batch_engine'] == 'to_python' and start.rows[OWNER][tool.CURSOR] == SECOND[0]
    assert start.seal.call_count == 2


def test_single_apply_input_only(start, capsys):
    for flags in (('--apply',), ('--apply-canary', ROW[0]), ('--apply-after-canary',)):
        invoke(capsys, request(), flags)
    invoke(capsys, [request(), request()], APPLY)
    start.seal.assert_not_called()
    start.seal.side_effect = [[tuple(FIRST), tuple(SECOND)], []]
    invoke(capsys, request(), APPLY, 'complete', reply=terminal, verify=True)
    invoke(capsys, request(), APPLY)
    assert start.seal.call_count == 2


@pytest.mark.parametrize('previous', [1, 6, 7])
def test_previous_seal_allowed_only_at_start(start, capsys, previous):
    start.seal.side_effect = [[tuple(FIRST), tuple(SECOND)], []]
    invoke(capsys, request(sealed_through=previous), APPLY, 'complete', reply=terminal, verify=True)


@pytest.mark.parametrize(
    'reply',
    [
        None,
        lambda: terminal(chunks=1),
        lambda: terminal(sealed_through=None),
        lambda: terminal(sealed_through=6),
        lambda: terminal(sealed_through=8),
        lambda: terminal(page=[FIRST]),
        lambda: terminal(page=[FIRST, [SECOND[0], SECOND[1], True]]),
        lambda: terminal(owner_key='another'),
        lambda: terminal(at='2026-01-01T01:00:00+00:00'),
        lambda: terminal(stage='needs_park'),
        lambda: terminal(uncommitted=1),
    ],
)
def test_terminal_requires_fresh_exact_seal_and_page(start, capsys, reply):
    start.seal.side_effect = [[tuple(FIRST), tuple(SECOND)], []]
    invoke(capsys, request(sealed_through=6), APPLY, reply=reply, verify=True)
    assert start.rows[OWNER]['batch_engine'] == 'to_python' and start.rows[OWNER][tool.CURSOR] == SECOND[0]
    assert start.seal.call_count == 2


def test_partial_frame_timeout(monkeypatch):
    reader, writer = os.pipe()
    with os.fdopen(writer, 'wb') as sender, os.fdopen(reader, 'rb') as receiver:
        sender.write(b'[')
        sender.flush()
        times = iter([0, 1, 61])
        monkeypatch.setattr(tool, 'monotonic', lambda: next(times))
        with pytest.raises(ValueError):
            tool.frame(receiver.fileno())


@pytest.mark.parametrize('percent,allowed', [(100, False), (0, True)])
def test_handback_refused_while_intake_is_open_and_the_owner_is_in_the_percent(start, capsys, percent, allowed):
    """A retry could be admitted to Go while the epoch seals: open intake plus an in-bucket owner refuses."""
    start.rows[RAMP]['envs']['prod']['percents'] = {'go-batch-bucket-percent': percent}
    start.rows[('rollout_cohorts', 'go-batch-intake')] = {'schema_version': 1, 'environment': 'prod', 'open': True}
    invoke(capsys, request(), expected='eligible' if allowed else 'stopped')
    start.seal.assert_not_called()
