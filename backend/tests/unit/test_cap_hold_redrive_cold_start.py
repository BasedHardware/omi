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
async def test_new_handoffs_settle_before_a_large_audio_recheck_backlog(monkeypatch):
    from unittest.mock import Mock
    from utils.sync import cap_hold_recovery as recovery

    redrive = cap_hold_redrive
    handle = 'bp_go_' + 'a' * 64
    waiting = dict(state='awaiting_audio', batch_job_id=handle, go_usage_job=handle)
    fresh = dict(state='batch_admitted', batch_job_id=handle)
    rows = {f'a{i:06}': waiting for i in range(100_000)}
    new = {f'z{i:02}' for i in range(50)}
    rows.update(dict.fromkeys(sorted(new), fresh))
    client = Mock()
    cursors = {}

    def cursor(kind):
        doc = Mock()
        doc.get.return_value.to_dict.return_value = cursors.get(kind)
        doc.set.side_effect = lambda value: cursors.update({kind: value})
        return doc

    class Query:
        after = ''

        def where(self, *, filter):
            self.states = filter.value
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
    assert len(settled) == 50 and len(visits) == 60
    assert cursors['awaiting_audio']['after'].endswith('/a000009')
