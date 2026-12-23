"""Exercise actual custody transactions on the strict fake. Inputs are synthetic."""

import asyncio
import json
import os
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock, patch

import pytest

from scripts import go_handback_pages as child
from scripts import go_handback_screen as parent
from scripts import go_handback_start as tool
from tests.unit import test_go_handback_start as fixtures
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestoreDocument
from tests.unit.test_go_handback_continue import (  # noqa: F401
    LEDGER,
    OWNER,
    PRIVACY,
    RAMP,
    ROW,
    plane,
)
from tests.unit.test_go_handback_start import request, terminal

start = fixtures.start


@pytest.fixture(autouse=True)
def owner_clock(monkeypatch):
    clock = Mock(side_effect=lambda: datetime.now(UTC))
    read = StrictFirestoreDocument.get

    def get(ref, *args, **kwargs):
        snap = read(ref, *args, **kwargs)
        if ref.path == OWNER:
            snap.read_time = clock()
        return snap

    monkeypatch.setattr(StrictFirestoreDocument, 'get', get)
    return clock


def groups():
    owner = {'batch_engine': 'to_go', 'batch_engine_epoch': 7, 'go_batch_external': True}
    return {
        'new': {u: owner.copy() for u in [ROW[0], 'canary', *[f"new-{i}" for i in range(28)]]},
        'previous': {f"old-{i}": owner.copy() for i in range(207)},
    }


def rows(n):
    return [[f'{i:064x}', 'bp_go_' + f'{i:064x}', bool(i % 2)] for i in range(1, n + 1)]


def workerd(data):
    def seal(uid, epoch, cursor):
        assert [uid, epoch] == ROW[:2]
        offset = int(cursor, 16) if cursor else 0
        return [tuple(r) for r in data[offset : offset + 100]]

    return seal


def confirmed(data, **changes):
    return terminal(data, stage='sealed_pages', **changes)


@pytest.mark.parametrize('n', [0, 1, 100, 101, 110, 200, 264, 4002])
def test_pages(start, n):
    data = rows(n)
    start.seal.side_effect = workerd(data)
    assert tool.run(start.store, request(data), paged=True) == 'eligible'
    start.seal.assert_not_called()
    assert (
        tool.run(start.store, request(data), paged=True, apply=True, terminal_screen=lambda: confirmed(data))
        == 'complete'
    )
    assert start.rows[OWNER] == {'batch_engine': 'python', 'batch_engine_epoch': 8}
    assert [args.args[2] for args in start.seal.call_args_list] == [''] + [
        data[min(n, i + 100) - 1][0] for i in range(0, n, 100)
    ]
    assert tool.run(start.store, confirmed(data), paged=True, completed=True) == 'complete'
    if n:
        start.rows[(*LEDGER[:-1], data[0][0])]['status'] = 'wrong'
        with pytest.raises(ValueError):
            tool.run(start.store, confirmed(data), paged=True, completed=True)


def test_over_budget_before_park(start):
    with pytest.raises(ValueError):
        tool.run(start.store, request(rows(4097)), paged=True, apply=True, terminal_screen=Mock())
    assert not any(tx.has_written for tx in start.db.transactions)


@pytest.mark.parametrize(
    'change',
    ['stale_cursor', 'future_entry', 'missing', 'mismatch', 'ramp', 'consent', 'timeout', 'empty', 'short', 'repeat'],
)
def test_race_after_first_page(start, change):
    data = rows(202)

    def seal(uid, epoch, cursor):
        page = workerd(data)(uid, epoch, cursor)
        if not cursor:
            return page
        if change == 'stale_cursor':
            start.rows[OWNER][tool.CURSOR] = data[102][0]
        elif change == 'future_entry':
            start.rows[(*LEDGER[:-1], data[103][0])] = start.rows[LEDGER]
        elif change == 'missing':
            del start.rows[(*LEDGER[:-1], data[99][0])]
        elif change == 'mismatch':
            return [(k, h, not c) for k, h, c in page]
        elif change == 'ramp':
            start.rows[RAMP]['revision'] += 1
        elif change == 'consent':
            start.rows[PRIVACY]['generation'] = 2
        elif change == 'timeout':
            raise TimeoutError
        elif change == 'empty':
            return []
        elif change == 'short':
            return page[:-1]
        elif change == 'repeat':
            return [tuple(x) for x in data[:100]]
        return page

    start.seal.side_effect = seal
    with pytest.raises((ValueError, TimeoutError)):
        tool.run(start.store, request(data), paged=True, apply=True, terminal_screen=lambda: confirmed(data))
    assert start.rows[OWNER]['batch_engine'] == 'to_python' and start.seal.call_count == 2
    assert (*LEDGER[:-1], data[100][0]) not in start.rows


@pytest.mark.parametrize('mode', ['held', 'newer_seal', 'earlier_seal', 'changed_row', 'revoked', 'missing_early'])
def test_seal_and_all_prior_pages_rechecked_at_release(start, mode):
    data = rows(201)
    start.seal.side_effect = workerd(data)

    def fresh():
        if start.seal.call_count < 4:
            return confirmed(data)
        if mode == 'held':
            return confirmed(data, chunks=1)
        if mode == 'newer_seal':
            return confirmed(data, sealed_through=8)
        if mode == 'earlier_seal':
            return confirmed(data, sealed_through=6)
        if mode == 'changed_row':
            changed = deepcopy(data)
            changed[0][1] = changed[-1][1]
            return confirmed(changed)
        if mode == 'revoked':
            start.rows[('users', ROW[0])]['private_cloud_sync_enabled'] = False
        if mode == 'missing_early':
            del start.rows[(*LEDGER[:-1], data[0][0])]
        return confirmed(data)

    with pytest.raises(ValueError):
        tool.run(start.store, request(data), paged=True, apply=True, terminal_screen=fresh)
    assert start.rows[OWNER]['batch_engine'] == 'to_python' and start.rows[OWNER][tool.CURSOR] == data[-1][0]


def test_clock_expiry_before_park(start, monkeypatch):
    data = rows(400)
    start.seal.side_effect = workerd(data)
    now = datetime.now(UTC)
    clock = Mock(wraps=datetime)
    clock.now.side_effect = lambda _: now
    monkeypatch.setattr(tool, 'datetime', clock)

    def delay(_):
        nonlocal now
        now += timedelta(seconds=121)

    start.delay.side_effect = delay
    with pytest.raises(ValueError):
        tool.run(start.store, request(data, at=now.isoformat()), paged=True, apply=True, terminal_screen=Mock())
    start.seal.assert_not_called()


def test_child_rejects_wrong_revision(capsys, monkeypatch):
    monkeypatch.setenv('K_SERVICE', 'backend-sync')
    monkeypatch.setenv('K_REVISION', 'backend-sync-tested')
    with patch.object(child, 'metadata', side_effect=AssertionError) as meta:
        r, w = os.pipe()
        with os.fdopen(w, 'wb') as stream:
            stream.write(json.dumps(['backend-sync-other', request()]).encode() + b'\n')
        with os.fdopen(r, 'rb') as stream:
            assert child.main(('--apply-one',), stream) == 1
        assert capsys.readouterr() == ('outcome=stopped\n', '')
        meta.assert_not_called()


@pytest.fixture
def connection():
    """Dedicated synthetic session, including real lock and cleanup flow."""

    conn = Mock(autocommit=True, read_only=True)
    conn.__enter__ = Mock(return_value=conn)
    conn.__exit__ = Mock(return_value=False)
    conn.execute.return_value.fetchone.return_value = (True,)
    with patch.object(parent, 'checked_store'):
        yield conn
    conn.__exit__.assert_called_once()


def test_no_conflicting_operator(connection):
    connection.execute.return_value.fetchone.return_value = (False,)
    with patch.object(parent, 'screen') as screen, pytest.raises(ValueError):
        parent.start_one(connection, 'backend-sync-test', groups(), ROW[0])
    screen.assert_not_called()


@pytest.mark.parametrize('mode', ['dry', 'lost', 'canary', 'again', 'changed', 'unapproved'])
def test_parent_order(mode, connection):
    data = rows(101)
    calls = []

    def invoke(revision, proof, flags, refresh=None):
        calls.append(flags)
        if flags == ('--apply-one',):
            if mode == 'lost':
                raise TimeoutError
            refresh()

    def sample(conn, subject, sealed):
        if sealed:
            return confirmed(data[:-1] if mode == 'changed' else data)
        return request(data)

    claim = Mock(return_value=mode != 'unapproved')

    def run():
        return parent.start_one(
            connection,
            'backend-sync-test',
            groups(),
            ROW[0],
            claim=None if mode == 'dry' else claim,
            canary_uid='canary' if mode == 'again' else None,
        )

    with patch.object(parent, 'screen', sample), patch.object(parent, '_invoke', invoke):
        if mode in ('lost', 'changed', 'unapproved'):
            with pytest.raises((TimeoutError, ValueError)):
                run()
            assert calls == ([()] if mode == 'unapproved' else [(), ('--apply-one',)])
        elif mode == 'dry':
            assert run() == 'eligible' and calls == [()]
            claim.assert_not_called()
        else:
            assert run() == 'complete'
            assert calls == ([('--read-back',)] if mode == 'again' else []) + [(), ('--apply-one',), ('--read-back',)]
            claim.assert_called_once()


@pytest.mark.parametrize(
    'case', ['changed_epoch', 'unexpected_state', 'cursor', 'external', 'missing', 'duplicate', 'previous', 'same']
)
def test_unapproved_members_never_reach_sql(case, connection):
    selected = groups()
    uid = ROW[0]
    row = selected['new'][uid]
    if case == 'changed_epoch':
        row['batch_engine_epoch'] = True
    if case == 'unexpected_state':
        row['batch_engine'] = 'to_python'
    if case == 'cursor':
        row[tool.CURSOR] = ''
    if case == 'external':
        row[tool.fence.EXTERNAL_PIN] = False
    if case == 'missing':
        del selected['new']['canary']
    if case == 'duplicate':
        selected['previous'][uid] = selected['previous'].pop('old-0')
    if case == 'previous':
        uid = 'old-1'
    with patch.object(parent, 'screen') as read:
        with pytest.raises(ValueError):
            parent.start_one(connection, 'backend-sync-demo', selected, uid, canary_uid=uid if case == 'same' else None)
        read.assert_not_called()


def test_renew_sql_for_slow_committed_pages(start, monkeypatch):
    data = rows(264)
    start.seal.side_effect = workerd(data)
    now = datetime.now(UTC)
    clock = Mock(wraps=datetime)
    clock.now.side_effect = lambda _: now
    monkeypatch.setattr(tool, 'datetime', clock)

    def delay(_):
        nonlocal now
        now += timedelta(seconds=35)

    start.delay.side_effect = delay
    proof = Mock(side_effect=lambda: confirmed(data, at=now.isoformat()))
    assert (
        tool.run(start.store, request(data, at=now.isoformat()), paged=True, apply=True, terminal_screen=proof)
        == 'complete'
    )
    assert proof.call_count == 3


@pytest.mark.parametrize('bad', ['runtime', 'service', 'project', 'database', 'binding', 'emulator'])
def test_runtime_identity(start, monkeypatch, bad):
    for key in (
        'GOOGLE_APPLICATION_CREDENTIALS',
        'SERVICE_ACCOUNT_JSON',
        'GCE_METADATA_HOST',
        'GCE_METADATA_IP',
        'PYTHONINSPECT',
        'GRPC_TRACE',
        'PYTHONOPTIMIZE',
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv('K_REVISION', 'backend-sync-demo')
    monkeypatch.setenv('K_SERVICE', 'backend-sync')
    monkeypatch.setenv('GOOGLE_CLOUD_PROJECT', 'based-hardware')
    monkeypatch.setenv('FIRESTORE_DATABASE_ID', 'omi-uc1')
    with patch.object(
        child,
        'metadata',
        side_effect=lambda path: (
            'based-hardware'
            if path == 'project/project-id'
            else 'backend-runtime@based-hardware.iam.gserviceaccount.com'
        ),
    ) as meta:
        assert child.checked_store('backend-sync-demo') is start.store
        if bad == 'runtime':
            meta.side_effect = lambda path: 'other'
        if bad == 'service':
            monkeypatch.setenv('K_SERVICE', 'backend')
        if bad == 'project':
            monkeypatch.setenv('GOOGLE_CLOUD_PROJECT', 'test')
        if bad == 'database':
            start.db._database = 'other'
        if bad == 'binding':
            monkeypatch.setenv('GO_BATCH_WORKERD_URL', 'https://localhost')
        if bad == 'emulator':
            monkeypatch.setenv('FIRESTORE_EMULATOR_HOST', 'localhost')
        with pytest.raises(ValueError):
            child.checked_store('backend-sync-demo')


@pytest.mark.parametrize("case", ["ok", "wrong_count", "cancelled", "held", "not_sealed", "missing_settings"])
def test_screen_uses_one_private_snapshot(case):
    conn = Mock()
    conn.transaction.return_value = context = Mock()
    context.__enter__ = Mock()
    context.__exit__ = Mock(return_value=False)
    conn.cursor.return_value = cursor = Mock()
    cursor.__enter__ = Mock(return_value=cursor)
    cursor.__exit__ = Mock(return_value=False)
    data = rows(101)
    proof = confirmed(data)[3]
    proof["at"] = datetime.now(UTC)
    if case == 'wrong_count':
        proof['committed'] -= 1
    if case == 'cancelled':
        proof['cancelled'] += 1
    if case == 'held':
        proof['chunks'] = 1
    if case == 'not_sealed':
        proof['sealed_through'] = 6
    fields = ('content_id', 'handle', 'cancelled')
    result = Mock()
    result.fetchone.return_value = None if case == 'missing_settings' else proof
    cursor.execute.side_effect = [None, None, None, result, [dict(zip(fields, row, strict=True)) for row in data]]
    if case == 'ok':
        assert parent.screen(conn, ROW[:2], True)[4] == data
    else:
        with pytest.raises(ValueError):
            parent.screen(conn, ROW[:2], True)
    conn.transaction.assert_called_once()
    assert 'REPEATABLE READ READ ONLY' in cursor.execute.call_args_list[0].args[0]
    assert cursor.execute.call_args_list[3].args[1] == tuple(ROW[:2])
    context.__exit__.assert_called_once()


def test_normal_sync_cannot_advance_operator_pages(start):
    from utils.batch_pipeline import go_session_intake

    data = rows(110)
    fence = tool.fence
    checked = []

    def seal(uid, epoch, cursor):
        before = deepcopy(start.rows)
        pin = fence.EnginePin('to_python', epoch)
        lease = start.rows[OWNER][fence.HANDBACK_LEASE]
        assert lease['epoch'] == epoch and lease['token']
        assert fence.pin_fields(start.rows[OWNER])[fence.HANDBACK_LEASE] == lease
        with pytest.raises(go_session_intake.GoAdmissionUnavailable, match='cannot hand back'):
            asyncio.run(go_session_intake.resume_external_handback(uid, start.store, pin))
        with pytest.raises(fence.GoCohortRefused):
            fence.park_external_go_owner(start.store, uid)
        with pytest.raises(fence.GoCohortRefused):
            fence.finish_external_go_handback(start.store, uid, epoch, operator_token='different')
        with pytest.raises(fence.GoCohortRefused):
            fence.finish_external_go_handback(start.store, uid, epoch, operator_check=Mock())
        with pytest.raises(fence.GoCohortRefused):
            fence._project_external_receipts(start.store, uid, pin, cursor, [tuple(data[-1])])
        with pytest.raises(fence.GoCohortRefused):
            fence._transition_handback(start.store, uid, sealed_epoch=epoch)
        assert start.rows == before
        checked.append(cursor)
        return workerd(data)(uid, epoch, cursor)

    start.seal.side_effect = seal
    assert (
        tool.run(start.store, request(data), paged=True, apply=True, terminal_screen=lambda: confirmed(data))
        == 'complete'
    )
    assert checked == ['', data[99][0], data[-1][0]]
    assert start.seal.call_count == 3 and fence.HANDBACK_LEASE not in start.rows[OWNER]


@pytest.mark.parametrize('n', [0, 1, 100, 101])
def test_expired_import_needs_a_checked_reclaim_only_after_first_cursor(start, owner_clock, n):
    data = rows(n)
    fence = tool.fence
    uid, epoch = ROW[:2]
    owner_clock.side_effect = None
    owner_clock.return_value = datetime.now(UTC)
    owner = start.rows[OWNER]

    def interrupt(uid, epoch, cursor):
        # Expire the lease between the initial owner read and the page or release transaction.
        if cursor or n < 100:
            owner_clock.return_value = owner[fence.HANDBACK_LEASE]['until']
        return workerd(data)(uid, epoch, cursor)

    start.seal.side_effect = interrupt
    with pytest.raises((fence.GoCohortRefused, ValueError)):
        tool.run(start.store, request(data), paged=True, apply=True, terminal_screen=lambda: confirmed(data))
    assert owner['batch_engine'] == 'to_python'
    cursor = data[99][0] if n >= 100 else ''
    assert owner.get(tool.CURSOR, '') == cursor
    token = owner[fence.HANDBACK_LEASE]['token']
    with pytest.raises(fence.GoCohortRefused):
        fence.finish_external_go_handback(start.store, uid, epoch, operator_token=token)
    with pytest.raises(fence.GoCohortRefused):
        fence.park_external_go_owner(start.store, uid, operator_token='second', operator_check=Mock())
    start.seal.reset_mock()
    start.seal.side_effect = workerd(data)
    if cursor:
        with pytest.raises(fence.GoCohortRefused):
            fence.finish_external_go_handback(start.store, uid, epoch)
        start.seal.assert_not_called()
        assert tool.run(start.store, confirmed(data), paged=True, reclaim_after=cursor) == 'eligible'
        assert (
            tool.run(
                start.store,
                confirmed(data),
                paged=True,
                apply=True,
                reclaim_after=cursor,
                terminal_screen=lambda: confirmed(data),
            )
            == 'complete'
        )
        assert start.seal.call_args_list[0].args[2] == cursor
        assert start.rows[OWNER] == {'batch_engine': 'python', 'batch_engine_epoch': 8}
        return
    pin = fence.finish_external_go_handback(start.store, uid, epoch)
    assert start.seal.call_args.args[2] == cursor
    assert fence.HANDBACK_LEASE not in start.rows[OWNER]
    if pin.engine == 'to_python':
        pin = fence.finish_external_go_handback(start.store, uid, epoch)
    assert pin == fence.EnginePin('python', epoch + 1)
    assert tool.run(start.store, confirmed(data), paged=True, completed=True) == 'complete'


@pytest.mark.parametrize('bad', [None, {}, {'token': 'other', 'epoch': 8, 'until': datetime(2000, 1, 1, tzinfo=UTC)}])
def test_malformed_or_foreign_lease_never_allows_normal_writer(start, bad):
    fence = tool.fence
    start.rows[OWNER].update(batch_engine='to_python', **{fence.HANDBACK_LEASE: bad})
    with pytest.raises(fence.GoCohortRefused):
        fence.finish_external_go_handback(start.store, ROW[0], ROW[1])
    start.seal.assert_not_called()


@pytest.mark.parametrize('change', ['cancelled', 'dropped', 'ledger', 'lease', 'cursor', 'generation', 'unexpired'])
def test_reclaim_requires_same_full_prefix_before_and_during_the_checked_claim(start, owner_clock, change):
    fence = tool.fence
    uid, epoch = ROW[:2]
    data = rows(201)
    cursor = data[99][0]
    start.seal.side_effect = workerd(data)

    # Stop immediately after the first page, before any approval to continue.
    with pytest.raises(TimeoutError):
        tool.run(start.store, request(data), paged=True, apply=True, terminal_screen=Mock(side_effect=TimeoutError))
    lease = start.rows[OWNER][fence.HANDBACK_LEASE]
    owner_clock.side_effect = None
    owner_clock.return_value = lease['until']
    if change == 'unexpired':
        owner_clock.return_value -= timedelta(seconds=1)
    else:
        assert tool.run(start.store, confirmed(data), paged=True, reclaim_after=cursor) == 'eligible'
    if change == 'cancelled':
        data[1][2] = True  # SQL purge of a receipt behind the cursor.
    elif change == 'dropped':
        data.pop(0)
    elif change == 'ledger':
        start.rows[(*LEDGER[:-1], data[1][0])]['status'] = 'owner_cancelled'
    elif change == 'lease':
        lease['proof'] = 'different'
    elif change == 'cursor':
        cursor = data[199][0]
    elif change == 'generation':
        start.rows[PRIVACY]['generation'] = 2
    before = deepcopy(start.rows)
    start.seal.reset_mock()
    with pytest.raises(fence.GoCohortRefused):
        fence.finish_external_go_handback(start.store, uid, epoch)
    with pytest.raises((fence.GoCohortRefused, ValueError)):
        tool.run(
            start.store,
            confirmed(data),
            paged=True,
            apply=True,
            reclaim_after=cursor,
            terminal_screen=lambda: confirmed(data),
        )
    assert before == start.rows
    start.seal.assert_not_called()


def test_reclaim_rechecks_imported_ledger_in_lease_transaction(start, monkeypatch, owner_clock):
    fence = tool.fence
    data = rows(101)
    start.seal.side_effect = workerd(data)
    with pytest.raises(TimeoutError):
        tool.run(start.store, request(data), paged=True, apply=True, terminal_screen=Mock(side_effect=TimeoutError))
    lease = deepcopy(start.rows[OWNER][fence.HANDBACK_LEASE])
    owner_clock.side_effect = None
    owner_clock.return_value = lease['until']
    park = fence.park_external_go_owner

    def race(*args, **kwargs):
        start.rows[(*LEDGER[:-1], data[1][0])]['status'] = 'owner_cancelled'
        return park(*args, **kwargs)

    monkeypatch.setattr(fence, 'park_external_go_owner', race)
    with pytest.raises(ValueError):
        tool.run(
            start.store,
            confirmed(data),
            paged=True,
            apply=True,
            reclaim_after=data[99][0],
            terminal_screen=lambda: confirmed(data),
        )
    assert start.rows[OWNER][fence.HANDBACK_LEASE] == lease
    assert start.seal.call_count == 1


def test_reclaim_demands_new_approval_scoped_to_cursor_and_alerts_on_failure(connection):
    data = rows(101)
    cursor = data[99][0]
    claim = Mock(return_value=True)
    with patch.object(parent, 'screen', return_value=confirmed(data)), patch.object(
        parent, '_invoke', side_effect=[None, TimeoutError]
    ) as invoke:
        with pytest.raises(parent.ReconciliationRequired, match='reconcile receipts'):
            parent.start_one(connection, 'backend-sync-test', groups(), ROW[0], claim=claim, reclaim_after=cursor)
        assert [c.args[2] for c in invoke.call_args_list] == [('--verify-reclaim',), ('--reclaim-one',)]
    claim.assert_called_once_with(tuple(ROW[:2]), None, cursor)
