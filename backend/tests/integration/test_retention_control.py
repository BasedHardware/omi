"""Synthetic loopback tests. Start the emulator with --rules ../firestore.rules."""

from contextlib import closing
from datetime import timedelta
from multiprocessing import get_context
import os
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from google.api_core.exceptions import FailedPrecondition
from google.cloud import firestore
import pytest
import requests

from scripts import retain_closed_captures as migration
from scripts import retention_control as control

pytestmark = pytest.mark.skipif(
    not os.getenv('FIRESTORE_EMULATOR_HOST', '').startswith('127.0.0.1:'),
    reason='requires a fresh loopback Firestore emulator with repository rules',
)


def options(rollback=False):
    return SimpleNamespace(apply=not rollback, rollback=rollback, expected_eligible=1, rate=200, pages=1)


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setattr(migration, 'fence_record_retention', lambda *args, **kwargs: None)
    client = firestore.Client(project='demo-retain-' + uuid4().hex[:12])
    ref = client.document('users/synthetic/conversations/fixture')
    ref.create(dict(status='in_progress', record_audio_closed=True, finished_at=migration.CUTOFF - timedelta(days=1)))
    control.initialize(client)
    paths = [tmp_path / f'{name}.sqlite' for name in ('first', 'second', 'resume', 'undo')]
    for path in paths:
        with closing(migration.checkpoint(path, True)) as db:
            assert not migration.scan_page(client, db)
    with closing(migration.checkpoint(paths[2], False)) as db, db:
        db.execute("UPDATE plan SET state='pending'")
        db.execute("UPDATE control SET pending=?", (uuid4().hex,))
    with closing(migration.checkpoint(paths[3], False)) as db, db:
        other = client.document('users/synthetic/conversations/other')
        saved = other.create(ref.get().to_dict())
        db.execute("UPDATE plan SET path=?, version=?", (other.path, control.revision(saved)))
    with closing(migration.checkpoint(paths[3], False)) as db:
        epoch = control.arm(client, control.hold(client), db, False)
        migration.run(client, db, options(), epoch=epoch)
    return client, ref, paths


def _executor(project, path, rollback, pipe, delay):
    """The trusted process owns the fixed checkpoint, options, client and privacy callback."""
    client = firestore.Client(project=project)
    with closing(migration.checkpoint(path, False)) as db, patch.object(migration, 'fence_record_retention') as privacy:
        commit = control.Execution.commit

        def pause(execution, batch):
            assert privacy.call_count == 1
            if delay == 'crash':
                os._exit(27)
            pipe.send_bytes(b'prepared')
            assert pipe.poll(30) and pipe.recv_bytes() == b'continue'
            return commit(execution, batch)

        with patch.object(control.Execution, 'commit', pause if delay else commit):
            try:
                # No method dispatch, caller-supplied path, options, writes or pickle.
                migration.run(client, db, options(rollback), epoch=pipe.recv_bytes(64).decode('ascii'))
            except PermissionError:
                assert privacy.call_count == 0
                pipe.send_bytes(b'refused')
            except FailedPrecondition:
                assert migration.summary(db)['pending'] == 1
                pipe.send_bytes(b'stale')
            else:
                pipe.send_bytes(b'done')


def launch(client, path, epoch, rollback=False, delay=False):
    ctx = get_context('spawn')
    parent, child = ctx.Pipe()
    proc = ctx.Process(target=_executor, args=(client.project, path, rollback, child, delay))
    proc.start()
    child.close()
    parent.send_bytes(epoch.encode('ascii'))
    return proc, parent


def finish(pair, expected):
    proc, pipe = pair
    proc.join(35)
    if proc.is_alive():
        proc.kill()
        proc.join()
        pytest.fail('executor timed out')
    assert proc.exitcode == 0
    assert pipe.poll(1) and pipe.recv_bytes() == expected


def test_request_only_cannot_arm_clear_or_patch(setup):
    client, ref, paths = setup
    held = control.hold(client)
    for command in ('arm', 'clear-hold', 'commit'):
        finish(launch(client, paths[0], command), b'refused')
    # This proves denied client calls only. Admin SDK IAM is an independent gate.
    host = os.environ['FIRESTORE_EMULATOR_HOST']
    base = f'http://{host}/v1/projects/{client.project}/databases/(default)/documents'
    for path, key, value in [
        (control.CONTROL, 'state', 'armed'),
        (control.CONTROL, 'state', 'active'),
        (ref.path, migration.RETAINED_AT, 'invalid'),
    ]:
        response = requests.patch(f'{base}/{path}', json={'fields': {key: {'stringValue': value}}}, timeout=5)
        assert response.status_code == 403
    assert control.revision(held) == control.revision(held.reference.get())
    assert migration.RETAINED_AT not in ref.get().to_dict()


@pytest.mark.parametrize('rollback', [False, True])
def test_hold_rejects_delayed_commit_and_other_checkpoints(setup, rollback):
    client, ref, paths = setup
    with closing(migration.checkpoint(paths[0], False)) as db:
        if rollback:
            migration.run(client, db, options(), epoch=control.arm(client, control.hold(client), db, False))
        epoch = control.arm(client, control.hold(client), db, rollback)
    before = control.revision(ref.get())
    pair = launch(client, paths[0], epoch, rollback, delay=True)
    try:
        assert pair[1].poll(15) and pair[1].recv_bytes() == b'prepared'
        held = control.hold(client)
        assert held.get('state') == 'stopped'
        competitors = [launch(client, path, epoch, path == paths[3]) for path in paths[1:]]
        for competitor in competitors:
            finish(competitor, b'refused')
        with closing(migration.checkpoint(paths[1], False)) as other, pytest.raises(PermissionError):
            control.arm(client, held, other, rollback)
    finally:
        pair[1].send_bytes(b'continue')
        finish(pair, b'stale')
    assert before == control.revision(ref.get())
    assert control.revision(held) == control.revision(held.reference.get())
    with closing(migration.checkpoint(paths[0], False)) as db:
        with pytest.raises(PermissionError):
            control.arm(client, held, db, not rollback)
        new_epoch = control.arm(client, held, db, rollback)
    finish(launch(client, paths[0], epoch, rollback), b'refused')
    finish(launch(client, paths[0], new_epoch, rollback), b'done')
    assert (migration.RETAINED_AT in ref.get().to_dict()) is not rollback
    assert control.hold(client).get('state') == 'held'


def test_stale_controller_and_wrong_owner_or_direction(setup):
    client, _, paths = setup
    before = control.hold(client)
    held = control.hold(client)
    with closing(migration.checkpoint(paths[0], False)) as db:
        with pytest.raises(FailedPrecondition):
            control.arm(client, before, db, False)
        epoch = control.arm(client, held, db, False)
    finish(launch(client, paths[1], epoch), b'refused')
    finish(launch(client, paths[0], epoch, True), b'refused')
    finish(launch(client, paths[0], epoch), b'done')
    finish(launch(client, paths[0], epoch), b'refused')


def test_interrupted_privacy_and_lost_hold_ack_stay_closed(setup):
    client, ref, paths = setup
    with closing(migration.checkpoint(paths[0], False)) as db:
        epoch = control.arm(client, control.hold(client), db, False)
        with patch.object(migration, 'fence_record_retention', side_effect=TimeoutError), pytest.raises(TimeoutError):
            migration.run(client, db, options(), epoch=epoch)
    update = control._update

    def lose_reply(*args):
        update(*args)
        raise TimeoutError

    with patch.object(control, '_update', lose_reply), pytest.raises(TimeoutError):
        control.hold(client)
    assert control.hold(client).get('state') == 'stopped'
    assert migration.RETAINED_AT not in ref.get().to_dict()
    with closing(migration.checkpoint(paths[0], False)) as db:
        retry = control.arm(client, control.hold(client), db, False)
        assert control.hold(client).get('state') == 'stopped'
        with pytest.raises(PermissionError):
            migration.run(client, db, options(), epoch=retry)


def test_three_pages_restart_after_second_commit(tmp_path, monkeypatch):
    client = firestore.Client(project='demo-retain-' + uuid4().hex[:12])
    control.initialize(client)
    calls = []
    monkeypatch.setattr(migration, 'fence_record_retention', lambda *args, action: calls.append(action))
    monkeypatch.setattr(migration, 'PAGE', 2)
    for i in range(5):
        client.document(f'users/synthetic/conversations/item{i}').create(
            dict(status='in_progress', record_audio_closed=True, finished_at=migration.CUTOFF - timedelta(days=1))
        )
    path = tmp_path / 'plan'
    args = options()
    args.expected_eligible = 5
    args.pages = 3
    commit = control.Execution.commit
    pages = []

    def lose_second(execution, batch):
        old = execution.ref.get()
        result = commit(execution, batch)
        pages.append(control.revision(execution.receipt))
        if len(pages) == 2:
            # A controller using the pre-commit snapshot cannot acknowledge a hold.
            with pytest.raises(FailedPrecondition):
                control._update(client, old, {'state': 'stopped'})
            raise TimeoutError
        return result

    with closing(migration.checkpoint(path, True)) as db:
        while migration.scan_page(client, db):
            pass
        epoch = control.arm(client, control.hold(client), db, False)
        with patch.object(control.Execution, 'commit', lose_second), pytest.raises(TimeoutError):
            migration.run(client, db, args, epoch=epoch)
        assert migration.summary(db)['pending'] == 2
    held = control.hold(client)
    assert held.get('state') == 'stopped' and held.get('version') == pages[-1]
    with closing(migration.checkpoint(path, False)) as db:
        epoch = control.arm(client, held, db, False)
        report = migration.run(client, db, args, epoch=epoch)
        assert report['marked'] == 5 and report['pending'] == 0
        assert calls == ['block'] * 5
        args.apply, args.rollback = False, True
        epoch = control.arm(client, control.hold(client), db, True)
        assert migration.run(client, db, args, epoch=epoch)['undone'] == 5
        assert calls.count('check-undo') == calls.count('undo') == 5
    assert control.hold(client).get('state') == 'held'
    assert migration.readback(client)['marked'] == 0


def test_changed_postimage_cannot_resolve_lost_commit(setup):
    client, ref, paths = setup
    commit = control.Execution.commit

    def lost(execution, batch):
        commit(execution, batch)
        raise TimeoutError

    with closing(migration.checkpoint(paths[0], False)) as db:
        epoch = control.arm(client, control.hold(client), db, False)
        with patch.object(control.Execution, 'commit', lost), pytest.raises(TimeoutError):
            migration.run(client, db, options(), epoch=epoch)
        ref.update({'unrelated': 1})
        epoch = control.arm(client, control.hold(client), db, False)
        with pytest.raises(ValueError):
            migration.run(client, db, options(), epoch=epoch)
        assert migration.summary(db)['pending'] == 1
        assert control.hold(client).get('state') == 'stopped'


def test_executor_crash_before_commit_preserves_pending_page(setup):
    client, ref, paths = setup
    with closing(migration.checkpoint(paths[0], False)) as db:
        epoch = control.arm(client, control.hold(client), db, False)
    proc, pipe = launch(client, paths[0], epoch, delay='crash')
    proc.join(20)
    assert proc.exitcode == 27
    held = control.hold(client)
    assert held.get('state') == 'stopped'
    assert migration.RETAINED_AT not in ref.get().to_dict()
    with closing(migration.checkpoint(paths[0], False)) as db:
        assert migration.summary(db)['pending'] == 1
        retry = control.arm(client, held, db, False)
    finish(launch(client, paths[0], retry), b'done')
    assert migration.RETAINED_AT in ref.get().to_dict()
