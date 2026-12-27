"""Cold-start behavior for the sampled cap-hold fleet gauge."""

from types import SimpleNamespace

import pytest

from utils.sync import cap_hold_redrive

_EMPTY_FLEET = {
    'oldest_listed_at': None,
    'has_pending': False,
    'backlog_items': 0,
}


@pytest.fixture(autouse=True)
def _reset_snapshot_gate():
    cap_hold_redrive._snapshot_gate.update(inflight=False, attempt_at=None)
    yield
    cap_hold_redrive._snapshot_gate.update(inflight=False, attempt_at=None)


async def test_fleet_snapshot_starts_before_first_interval_on_cold_process(monkeypatch):
    calls = []

    def snapshot(firestore_client=None):
        calls.append(firestore_client)
        return dict(_EMPTY_FLEET)

    monkeypatch.setattr(cap_hold_redrive, 'time', SimpleNamespace(monotonic=lambda: 30.0))
    monkeypatch.setattr(cap_hold_redrive.store, 'fleet_snapshot', snapshot)
    task = cap_hold_redrive._schedule_fleet_snapshot()
    assert task is not None
    await task
    assert calls == [None]


async def test_pending_deletion_owner_is_skipped_by_cap_hold_redrive(monkeypatch):
    from utils.sync import cap_hold_redrive as redrive

    class Snapshot:
        id = 'hold-1'
        reference = SimpleNamespace(path='users/uid-pending/stt_cap_holds/hold-1')

    pending = Snapshot()
    calls = []

    async def direct(_executor, function, *args, **kwargs):
        if function is redrive.account_deletion_blocks_user_work:
            return True
        return function(*args, **kwargs)

    monkeypatch.setattr(redrive, '_schedule_fleet_snapshot', lambda: None)
    monkeypatch.setattr(redrive, 'run_blocking', direct)
    monkeypatch.setattr(
        redrive.store, 'discover', lambda kind, **_kwargs: [pending] if kind in {'staging', 'cleanup'} else []
    )
    monkeypatch.setattr(redrive, 'enabled', lambda: True)
    monkeypatch.setattr(redrive, 'execution_admission_configured', lambda: False)
    monkeypatch.setattr(redrive.live_cap_staging, 'seal', lambda *args, **kwargs: calls.append(('seal', args)))
    monkeypatch.setattr(redrive.live_cap_staging, 'cleanup', lambda *args, **kwargs: calls.append(('cleanup', args)))

    result = await redrive.sweep()

    assert result['sealed'] == 0
    assert calls == []


def test_default_fleet_snapshot_interval_preserves_freshness_headroom(monkeypatch):
    monkeypatch.delenv('CAP_HOLD_FLEET_SNAPSHOT_MIN_INTERVAL_SECONDS', raising=False)

    interval = cap_hold_redrive.fleet_snapshot_interval()

    assert interval == cap_hold_redrive.FLEET_SNAPSHOT_INTERVAL_SECONDS == 120.0
    assert interval < cap_hold_redrive.FLEET_SNAPSHOT_MAX_AGE_SECONDS == 300.0


@pytest.mark.asyncio
async def test_new_handoffs_settle_before_a_large_audio_recheck_backlog(monkeypatch, caplog):
    caplog.set_level('INFO', logger=cap_hold_redrive.__name__)
    from unittest.mock import Mock
    from utils.sync import cap_hold_recovery as recovery

    redrive = cap_hold_redrive
    handle = 'bp_go_' + 'a' * 64
    waiting = dict(state='awaiting_audio', batch_job_id=handle, go_usage_job=handle)
    fresh = dict(state='batch_admitted', batch_job_id=handle)
    rows = {f'a{i:06}': waiting for i in range(100_000)}
    rows['a000096'] = dict(waiting, partial_audio_blocked=True, partial_audio_unsaved=True)
    rows['a000097'] = dict(waiting, partial_audio_blocked=True)
    new = {f'z{i:02}' for i in range(50)}
    rows.update(dict.fromkeys(sorted(new), fresh))
    client = Mock()
    cursors = {}

    def cursor(kind):
        doc = Mock()
        doc.get.return_value.to_dict.return_value = cursors.get(kind)
        doc.set.side_effect = lambda value, **kwargs: cursors.update({kind: value})
        return doc

    class Query:
        after = ''

        def where(self, *, filter):
            self.states = filter.value if filter.field_path == 'state' else []
            return self

        def order_by(self, key):
            return self

        def start_after(self, value):
            self.after = value['__name__'].split('/')[-1]
            return self

        def limit(self, size):
            self.size = size
            return self

        def stream(self, **kwargs):
            n = 0
            for key, row in rows.items():
                if key > self.after and row['state'] in self.states:
                    ref = SimpleNamespace(path=f'users/synthetic/stt_cap_holds/{key}')
                    yield SimpleNamespace(id=key, reference=ref, to_dict=row.copy)
                    n += 1
                    if n == self.size:
                        break

    client.collection.return_value.document.side_effect = cursor
    client.collection_group.side_effect = lambda name: Query()
    client.document.side_effect = lambda path: path
    monkeypatch.setattr(redrive.store, 'get_firestore_client', lambda: client)
    monkeypatch.setattr(redrive, 'enabled', lambda: True)
    monkeypatch.setattr(redrive, '_schedule_fleet_snapshot', lambda: None)
    monkeypatch.setattr(redrive, 'execution_admission_configured', lambda: False)
    monkeypatch.setattr(redrive, 'account_deletion_blocks_user_work', lambda uid: False)
    monkeypatch.setattr(recovery.cap_hold_reservations, 'private_cloud_sync_explicitly_disabled', lambda uid: False)
    visits = []
    settled = []

    def receipt(uid, content, job):
        visits.append(content)
        return dict(seconds=1, projected=True, remaining_audio_saved=False)

    def settle(uid, snap, job, status):
        settled.append(snap.id)
        rows[snap.id] = waiting
        return True

    monkeypatch.setattr(recovery.go_backfill, 'terminal_hold', receipt)
    monkeypatch.setattr(recovery.cap_hold_reservations, 'settle_go', settle)
    await redrive.sweep()
    assert settled == sorted(new)
    assert visits[:50] == [recovery.cap_hold_admission.held_content_id('synthetic', key) for key in sorted(new)]
    assert len(visits) == 55
    assert cursors['awaiting_audio']['after'].endswith('/a000004')
    await redrive.sweep()
    assert len(settled) == 50 and len(visits) == 105
    assert cursors['awaiting_audio']['after'].endswith('/a000054')
    rows.update({f'zz{i:02}': fresh for i in range(9)})
    await redrive.sweep()
    assert len(settled) == 59 and len(visits) == 155
    assert cursors['awaiting_audio']['after'].endswith('/a000095')
    # Time spent on a slow RPC must not move the cursor past the rest of its page.
    clock = [0.0]
    monkeypatch.setattr(redrive, 'time', SimpleNamespace(monotonic=lambda: clock[0]))

    def slow(*args):
        clock[0] += 31
        return receipt(*args)

    monkeypatch.setattr(recovery.go_backfill, 'terminal_hold', slow)
    await redrive.sweep()
    assert cursors['awaiting_audio']['after'].endswith('/a000096')
    pages = [m for m in caplog.messages if 'outcome=audio_page ' in m]
    assert len(pages) == 4
    assert 'fetched=41 visited=41' in pages[2] and pages[2].endswith('budget_exit=0')
    assert (
        pages[3] == 'event=cap_hold_redrive outcome=audio_page fetched=50 visited=1 duration_seconds=31.000 '
        'partial_audio_blocked=1 partial_audio_unsaved=1 awaiting_python=0 budget_exit=1'
    )
    assert all('synthetic' not in page and handle not in page for page in pages)


@pytest.mark.asyncio
@pytest.mark.parametrize('policy,owner,expected', [(True, 'synthetic', 1), (False, 'synthetic', 0), (True, 'other', 0)])
async def test_opt_out_targets_only_owner_after_fresh_check(monkeypatch, policy, owner, expected):
    from unittest.mock import AsyncMock, Mock

    row = SimpleNamespace(reference=SimpleNamespace(path=f'users/{owner}/stt_cap_holds/held'))
    page = Mock(return_value=[row])
    finish = AsyncMock(return_value=True)
    monkeypatch.setattr(cap_hold_redrive.store, 'owner_audio_page', page)
    monkeypatch.setattr(
        cap_hold_redrive.cap_hold_reservations, 'private_cloud_sync_explicitly_disabled', lambda uid: policy
    )
    monkeypatch.setattr(cap_hold_redrive, 'account_deletion_blocks_user_work', lambda uid: False)
    monkeypatch.setattr(cap_hold_redrive.cap_hold_recovery, 'finish_handoff', finish)
    await cap_hold_redrive.recheck_opt_out('synthetic')
    assert finish.await_count == expected
    if policy:
        page.assert_called_once_with('synthetic', None)
    else:
        page.assert_not_called()


@pytest.mark.asyncio
async def test_sweep_resumes_python_after_retention_and_interrupted_owner_erase(monkeypatch):
    from utils.sync import cap_hold_recovery as recovery
    from unittest.mock import Mock

    redrive = cap_hold_redrive
    row = dict(
        state='awaiting_python', settled=True, python_projected=True, batch_job_id='bp_done', audio_opt_out_pending=True
    )
    snap = SimpleNamespace(reference=SimpleNamespace(path='users/synthetic/stt_cap_holds/source'), to_dict=row.copy)
    monkeypatch.setattr(
        redrive.store,
        'discover',
        lambda kind, **kw: [snap] if kind == 'awaiting_audio' and row['state'] in redrive.store.KINDS[kind][1] else [],
    )
    monkeypatch.setattr(redrive, '_schedule_fleet_snapshot', lambda: None)
    monkeypatch.setattr(redrive, 'enabled', lambda: True)
    monkeypatch.setattr(redrive, 'execution_admission_configured', lambda: False)
    monkeypatch.setattr(redrive, 'account_deletion_blocks_user_work', lambda uid: False)
    monkeypatch.setattr(recovery.cap_hold_reservations, 'private_cloud_sync_explicitly_disabled', lambda uid: True)
    erase = Mock(side_effect=[TimeoutError(), True])
    monkeypatch.setattr(recovery, '_erase_after_processing', erase)
    assert 'handoffs_erased' not in await redrive.sweep()
    assert (await redrive.sweep())['handoffs_erased'] == 1
    assert erase.call_count == 2 and 'awaiting_python' not in redrive.store.PENDING_STATES


@pytest.mark.asyncio
@pytest.mark.parametrize('state', ['awaiting_audio', 'awaiting_python'])
@pytest.mark.parametrize('opted_out', [True, False])
async def test_sweep_rechecks_current_policy_if_opt_out_task_never_runs(monkeypatch, state, opted_out):
    from unittest.mock import Mock

    from utils.sync import cap_hold_recovery as recovery

    # The request saved the opt-out, then died before recheck_opt_out ran.
    # Only the periodic sweep sees the hold. The owner may have opted back in.
    redrive = cap_hold_redrive
    row = dict(state=state, settled=True, audio_opt_out_pending=True)
    if state == 'awaiting_audio':
        job = 'bp_go_' + 'a' * 64
        row.update(batch_job_id=job, go_usage_job=job, attempt_content='b' * 64)
    else:
        row.update(batch_job_id='bp_done', python_projected=True)
    snap = SimpleNamespace(
        id='source', reference=SimpleNamespace(path='users/synthetic/stt_cap_holds/source'), to_dict=row.copy
    )
    monkeypatch.setattr(
        redrive.store,
        'discover',
        lambda kind, **kw: [snap] if kind == 'awaiting_audio' and state in redrive.store.KINDS[kind][1] else [],
    )
    monkeypatch.setattr(redrive, '_schedule_fleet_snapshot', lambda: None)
    monkeypatch.setattr(redrive, 'enabled', lambda: True)
    monkeypatch.setattr(redrive, 'execution_admission_configured', lambda: False)
    monkeypatch.setattr(redrive, 'account_deletion_blocks_user_work', lambda uid: False)
    monkeypatch.setattr(
        recovery.go_backfill, 'terminal_hold', Mock(return_value={'projected': True, 'remaining_audio_saved': False})
    )
    policy = Mock(return_value=opted_out)
    monkeypatch.setattr(recovery.cap_hold_reservations, 'private_cloud_sync_explicitly_disabled', policy)
    erase = Mock(return_value=True)
    monkeypatch.setattr(recovery, '_erase_after_processing', erase)

    counts = await redrive.sweep()

    policy.assert_called_once_with('synthetic')
    assert counts.get('handoffs_erased', 0) == int(opted_out)
    if opted_out:
        erase.assert_called_once()
        assert erase.call_args.args[:2] == ('synthetic', snap)
    else:
        erase.assert_not_called()
