"""Cap-held audio re-enters through batch admission once legacy is draining or dark (synthetic only)."""

import io
import json
import wave
from types import SimpleNamespace

import pytest
from fastapi.responses import JSONResponse

from database.cap_recovery_pacing import Decision
from utils.batch_pipeline import cap_hold_admission as adapter
from utils.batch_pipeline import intake
from utils.sync import cap_hold, cap_hold_recovery
from utils.sync.legacy_dark import LegacySyncMode
from tests.unit.test_held_content_deletion import authority, artifacts, settled_source  # noqa: F401
from tests.unit.fixtures.cap_rollout import full_cap_dispatch_rollout  # noqa: F401

UID = 'synthetic-owner'


def _wav(path, seconds, rate=16000):
    with wave.open(str(path), 'wb') as stream:
        stream.setparams((1, 2, rate, 0, 'NONE', 'not compressed'))
        stream.writeframes(b'\1\0' * int(seconds * rate))


def test_derived_content_id_is_stable_per_hold_and_never_the_legacy_one():
    first = adapter.held_content_id(UID, 'hold-1')
    assert first == adapter.held_content_id(UID, 'hold-1')
    assert first != adapter.held_content_id(UID, 'hold-2') != adapter.held_content_id('other', 'hold-1')
    assert len(first) == 64


@pytest.mark.parametrize(
    'row,expected',
    [
        ({'state': 'held'}, True),
        ({'state': 'held', 'piece_plan': {'a': {}}}, True),  # planning spends nothing
        ({'state': 'held', 'piece_receipts': {'a': {'state': 'dispatched'}}}, False),
        ({'state': 'held', 'processed_paths': ['a']}, False),
        ({'state': 'staging'}, False),
        ({'state': 'sealing'}, False),
        ({'state': 'batch_admitted', 'batch_job_id': 'bp_x'}, False),
        ({'state': 'completed'}, False),
    ],
)
def test_only_unspent_sealed_holds_are_eligible(row, expected):
    assert adapter.eligible(row) is expected
    assert adapter.enabled_for(row, LegacySyncMode.DRAINING) is expected
    assert adapter.enabled_for(row, LegacySyncMode.DARK) is expected
    assert adapter.enabled_for(row, LegacySyncMode.ON) is False


def test_cap_hold_retirement_reads_the_hold_owner(monkeypatch):
    from utils.sync import legacy_dark

    seen = []
    monkeypatch.setattr(legacy_dark, 'current_mode', lambda uid=None: seen.append(uid) or LegacySyncMode.DRAINING)
    assert adapter.enabled_for({'state': 'held'}, uid=UID)
    assert seen == [UID]


def test_held_wav_becomes_bounded_units_on_the_capture_clock(tmp_path):
    path = tmp_path / 'held.wav'
    _wav(path, 5.0, rate=8000)  # resampled to 16 kHz canonical PCM
    units = list(adapter.wav_units(str(path), 1000.0, 2.0))
    assert [u.capture_at for u in units] == [1000.0, 1002.0, 1004.0]
    assert [round(u.duration_seconds, 3) for u in units] == [2.0, 2.0, 1.0]
    with pytest.raises(ValueError):
        list(adapter.wav_units(str(path), 1000.0, 7201))


@pytest.fixture
def held(monkeypatch, tmp_path):
    meta = {
        'timestamp': 1700000000,
        'source': 'omi',
        'target_conversation_id': 'conv-1',
        'client_device_id': 'device-1',
        'client_platform': 'ios',
    }
    monkeypatch.setattr(cap_hold, 'metadata', lambda uid, row: dict(meta))
    monkeypatch.setattr(cap_hold, 'read_audio', lambda uid, row, path: _wav(path, 3.0))

    class Directory:
        name = str(tmp_path)
        cleaned = False

        def cleanup(self):
            Directory.cleaned = True

    monkeypatch.setattr(cap_hold, 'recovery_directory', lambda uid: Directory())
    calls = []
    decoded = []
    answer = {'response': JSONResponse(status_code=202, content={'status': 'queued'})}

    async def accept_upload(**kwargs):
        calls.append(kwargs)
        units = list(kwargs['decode'](3600))
        decoded.extend(units)
        assert units and units[0].capture_at == float(meta['timestamp'])
        return answer['response']

    monkeypatch.setattr(intake, 'accept_upload', accept_upload)
    return SimpleNamespace(
        calls=calls,
        decoded=decoded,
        meta=meta,
        answer=answer,
        directory=Directory,
        snapshot=SimpleNamespace(id='hold-1'),
    )


@pytest.mark.asyncio
async def test_admits_under_the_derived_identity_and_is_idempotent(held):
    row = {'state': 'held', 'created_at': 1700000100.0}
    first = await adapter.admit_held(UID, held.snapshot, row)
    second = await adapter.admit_held(UID, held.snapshot, row)
    content_id = adapter.held_content_id(UID, 'hold-1')
    assert first == second == adapter.HeldAdmission('admitted', 'bp_' + content_id[:32])
    call = held.calls[0]
    assert call['content_id'] == content_id and call['job_id'] == content_id[:32]
    assert call['should_lock'] is False and 'byok_enabled' not in call
    assert call['vendor_table'] is False
    assert (call['conversation_id'], call['source'], call['lane']) == ('conv-1', 'omi', 'backfill')
    assert call['backfill'].capture_facts() == {'hold_accepted_at': '2023-11-14T22:15:00+00:00'}
    assert held.calls[1]['content_id'] == content_id  # a retried sweep re-presents the same content
    assert held.directory.cleaned


@pytest.mark.asyncio
@pytest.mark.parametrize('created_at', [None, 0, 'yesterday'])
async def test_a_held_file_without_a_usable_time_is_released_all_the_same(held, created_at):
    result = await adapter.admit_held(UID, held.snapshot, {'state': 'held', 'created_at': created_at})
    assert result.outcome == 'admitted' and held.calls[0]['backfill'].capture_facts() == {}


@pytest.mark.asyncio
async def test_early_hold_enters_batch_with_frozen_storage_clock_and_raw_identity(held, monkeypatch):
    from utils.capture import coverage

    monkeypatch.setenv('SYNC_EARLY_CAPTURE_CLAMP_ENABLED', 'false')
    monkeypatch.setenv(coverage.FLAG, 'off')
    held.meta.update(timestamp=788918400, early_capture_offset=788918400 - (1800000000 - 3))
    result = await adapter.admit_held(UID, held.snapshot, {'state': 'held'})
    assert result.outcome == 'admitted'
    [unit] = held.decoded
    assert unit.capture_at == 788918400
    assert unit.stored_capture_at == 1800000000 - 3
    assert unit.stored_capture_at + unit.duration_seconds == 1800000000
    assert held.calls[0]['content_id'] == adapter.held_content_id(UID, 'hold-1')


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'response,expected',
    [
        (
            JSONResponse(status_code=409, content={'code': 'sync_content_in_progress', 'job_id': 'OWN'}),
            'already_admitted',
        ),
        (JSONResponse(status_code=409, content={'code': 'sync_content_in_progress', 'job_id': 'bp_other'}), 'retry'),
        (JSONResponse(status_code=409, content={'code': 'sync_batch_privacy_blocked'}), 'privacy_blocked'),
        (JSONResponse(status_code=503, content={'code': 'sync_batch_unavailable'}), 'retry'),
        (JSONResponse(status_code=503, content={'code': 'record_capture_pending'}), 'deferred'),
        (None, 'retry'),
    ],
)
async def test_non_admission_answers_never_hand_the_hold_off(held, response, expected):
    own = 'bp_' + adapter.held_content_id(UID, 'hold-1')[:32]
    if response is not None and json.loads(response.body).get('job_id') == 'OWN':
        response = JSONResponse(status_code=409, content={'code': 'sync_content_in_progress', 'job_id': own})
    held.answer['response'] = response
    assert (await adapter.admit_held(UID, held.snapshot, {'state': 'held'})).outcome == expected


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'branch,retry_owner',
    [
        ('conversation_deleted', False),
        ('recording_privacy_changed', False),
        ('owner_cancelled', False),
        (None, False),
        ('account_deleted', True),
        ('account_missing', True),
        ('data_protection_changed', True),
        ('privacy_generation_changed', True),
        ('recording_policy_changed', True),
        ('privacy_epoch_frozen', True),
        ('privacy_epoch_unavailable', True),
    ],
)
async def test_privacy_blocked_distinguishes_owner_wide_from_per_hold_branches(held, branch, retry_owner):
    from utils.sync import capture_receipt_telemetry

    response = JSONResponse(status_code=409, content={'code': 'sync_batch_privacy_blocked'})
    if branch is not None:
        capture_receipt_telemetry.mark(response, reason='sync_batch_privacy_blocked', branch=branch)
    held.answer['response'] = response
    result = await adapter.admit_held(UID, held.snapshot, {'state': 'held'})
    assert result == adapter.HeldAdmission('privacy_blocked', retry_owner=retry_owner)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'branch,expected',
    [
        ('go_missing_target', 'deferred'),
        ('python_intake_refused', 'waiting'),
        ('go_record_target', 'deferred'),
        ('intake_error', 'retry'),
    ],
)
async def test_an_unusable_target_passes_the_hold_over_and_refused_intake_waits(held, branch, expected):
    from utils.sync import capture_receipt_telemetry

    response = JSONResponse(status_code=503, content={'code': 'sync_batch_unavailable'})
    capture_receipt_telemetry.mark(response, reason='sync_batch_unavailable', branch=branch)
    held.answer['response'] = response
    result = await adapter.admit_held(UID, held.snapshot, {'state': 'held'})
    assert result.outcome == expected


@pytest.mark.asyncio
async def test_holds_with_legacy_spend_are_refused(held):
    with pytest.raises(ValueError):
        await adapter.admit_held(UID, held.snapshot, {'state': 'held', 'piece_receipts': {'a': {}}})
    assert held.calls == []


# --- the recover_selected hook ---------------------------------------------------------------------


@pytest.fixture
def hook(monkeypatch):
    events = []
    row = {'state': 'held', 'lease_token': 'lease'}
    monkeypatch.setattr(cap_hold, 'claim', lambda uid, ref, now: dict(row))
    monkeypatch.setattr(cap_hold, 'release', lambda uid, ref, token: events.append(('release', token)))

    async def save(uid, snapshot, current, updates):
        events.append(('save', updates))
        current.update(updates)
        return True

    async def legacy(uid, snapshot, current):
        events.append(('legacy',))
        return True

    monkeypatch.setattr(cap_hold_recovery, '_save', save)
    monkeypatch.setattr(cap_hold_recovery, '_recover_row', legacy)
    monkeypatch.setattr(cap_hold_recovery, '_erase', lambda uid, snapshot, current: events.append(('erase',)))
    monkeypatch.setattr(cap_hold_recovery, '_settle_and_erase', lambda *a: events.append(('settle_and_erase',)))
    monkeypatch.setattr(cap_hold_recovery, '_new_dispatch_allowed', lambda uid, lane: True)
    paced = []
    monkeypatch.setattr(
        cap_hold_recovery.cap_recovery_pacing,
        'reserve',
        lambda seconds: paced.append(seconds) or Decision('granted'),
    )

    async def selected_lane(uid, current):
        return 'sync'  # main #22494: recovery follows the hold's original lane (missing legacy origin = sync)

    monkeypatch.setattr(cap_hold_recovery, '_selected_lane', selected_lane)
    snapshot = SimpleNamespace(id='hold-1', reference=object(), to_dict=lambda: dict(row))
    return SimpleNamespace(events=events, snapshot=snapshot, row=row, paced=paced)


@pytest.mark.asyncio
async def test_draining_hands_the_hold_to_batch_and_never_runs_legacy(hook, monkeypatch):
    monkeypatch.setattr(adapter, 'enabled_for', lambda row, mode=None, uid=None: True)

    async def admit(uid, snapshot, row):
        return adapter.HeldAdmission('admitted', 'bp_job')

    monkeypatch.setattr(adapter, 'admit_held', admit)
    # The funded-capacity reservation (lane 6) lands before the hand-off is durable.
    monkeypatch.setattr(
        cap_hold_recovery.cap_hold_reservations,
        'reserve',
        lambda uid, hold_id, **kwargs: hook.events.append(('reserve', hold_id, kwargs['batch_job_id'])),
    )
    assert await cap_hold_recovery.recover_selected(UID, hook.snapshot) is True
    # No erase at hand-off: until batch projects it, the staged batch object is the only other copy
    # and the batch bucket may expire it by age. finish_handoff erases after projection.
    assert hook.events == [
        ('reserve', 'hold-1', 'bp_job'),
        ('save', {'state': 'batch_admitted', 'batch_job_id': 'bp_job'}),
        ('release', 'lease'),
    ]


@pytest.mark.asyncio
async def test_unadmitted_hold_stays_held_for_the_next_sweep(hook, monkeypatch):
    monkeypatch.setattr(adapter, 'enabled_for', lambda row, mode=None, uid=None: True)

    async def admit(uid, snapshot, row):
        return adapter.HeldAdmission('retry')

    monkeypatch.setattr(adapter, 'admit_held', admit)
    assert await cap_hold_recovery.recover_selected(UID, hook.snapshot) is False
    assert hook.events == [('release', 'lease')]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'result',
    [
        adapter.HeldAdmission('privacy_blocked'),
        adapter.HeldAdmission('deferred'),
        adapter.HeldAdmission('waiting'),
    ],
    ids=['per-hold-privacy', 'go-missing-target', 'refused-python-intake'],
)
async def test_per_hold_privacy_or_deferred_raises_and_releases_lease_without_erasing(hook, monkeypatch, result):
    monkeypatch.setattr(adapter, 'enabled_for', lambda row, mode=None, uid=None: True)

    async def admit(uid, snapshot, row):
        return result

    monkeypatch.setattr(adapter, 'admit_held', admit)
    with pytest.raises(cap_hold_recovery.HeldAdmissionDeferred) as caught:
        await cap_hold_recovery.recover_selected(UID, hook.snapshot)
    assert caught.value.reason == result.outcome
    assert hook.events == [('release', 'lease')]


@pytest.mark.asyncio
async def test_owner_wide_privacy_blocked_returns_false_to_park_owner(hook, monkeypatch):
    monkeypatch.setattr(adapter, 'enabled_for', lambda row, mode=None, uid=None: True)

    async def admit(uid, snapshot, row):
        return adapter.HeldAdmission('privacy_blocked', retry_owner=True)

    monkeypatch.setattr(adapter, 'admit_held', admit)
    assert await cap_hold_recovery.recover_selected(UID, hook.snapshot) is False
    assert hook.events == [('release', 'lease')]


@pytest.mark.asyncio
async def test_on_keeps_the_legacy_recovery_path(hook, monkeypatch):
    monkeypatch.setattr(adapter, 'enabled_for', lambda row, mode=None, uid=None: False)
    assert await cap_hold_recovery.recover_selected(UID, hook.snapshot) is True
    assert ('legacy',) in hook.events and ('erase',) not in hook.events


@pytest.mark.asyncio
async def test_an_automatic_release_never_falls_back_to_legacy_recovery(hook, monkeypatch):
    from utils import backlog_release

    monkeypatch.setattr(adapter, 'enabled_for', lambda row, mode=None, uid=None: False)
    token = backlog_release.source.set('trial')
    try:
        assert await cap_hold_recovery.recover_selected(UID, hook.snapshot) is False
    finally:
        backlog_release.source.reset(token)
    assert hook.events == [('release', 'lease')]


@pytest.mark.asyncio
async def test_restricted_or_capped_owner_keeps_the_audio_held(hook, monkeypatch):
    monkeypatch.setattr(adapter, 'enabled_for', lambda row, mode=None, uid=None: True)
    monkeypatch.setattr(cap_hold_recovery, '_new_dispatch_allowed', lambda uid, lane: False)
    monkeypatch.setattr(adapter, 'admit_held', lambda *a: pytest.fail('gated owner admitted'))
    assert await cap_hold_recovery.recover_selected(UID, hook.snapshot) is False
    assert hook.events == [('release', 'lease')]


@pytest.mark.asyncio
async def test_hand_off_spends_the_recovery_pacing_budget_first(hook, monkeypatch):
    hook.row.update(seconds=13.3)
    monkeypatch.setattr(adapter, 'enabled_for', lambda row, mode=None, uid=None: True)

    async def admit(uid, snapshot, row):
        hook.events.append(('admit',))
        return adapter.HeldAdmission('admitted', 'bp_job')

    monkeypatch.setattr(adapter, 'admit_held', admit)
    monkeypatch.setattr(cap_hold_recovery.cap_hold_reservations, 'reserve', lambda *a, **k: None)
    assert await cap_hold_recovery.recover_selected(UID, hook.snapshot) is True
    assert hook.paced == [13.3]
    assert hook.events[0] == ('admit',)  # nothing saved before the grant; admission follows it


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'decision', [Decision('deferred', 12.5), Decision('refused', 60, 'unavailable')], ids=['deferred', 'refused']
)
async def test_unpaced_hand_off_keeps_the_audio_held_and_schedules_a_retry(hook, monkeypatch, decision):
    hook.row.update(seconds=30.0)
    monkeypatch.setattr(adapter, 'enabled_for', lambda row, mode=None, uid=None: True)
    monkeypatch.setattr(cap_hold_recovery.cap_recovery_pacing, 'reserve', lambda seconds: decision)
    monkeypatch.setattr(cap_hold_recovery.time, 'time', lambda: 1000.0)
    monkeypatch.setattr(adapter, 'admit_held', lambda *a: pytest.fail('admitted without a pacing grant'))
    assert await cap_hold_recovery.recover_selected(UID, hook.snapshot) is False
    assert hook.events == [
        (
            'save',
            {
                'next_attempt_at': 1000.0 + decision.retry_after,
                'pacing_deferred_since': 1000.0,
                'pacing_reason': decision.reason,
            },
        ),
        ('release', 'lease'),
    ]


@pytest.mark.asyncio
async def test_a_hold_larger_than_the_burst_is_charged_one_full_bucket(hook, monkeypatch):
    # 60 audio-h/h with a 60 s burst is a 3600 s bucket; a 2 h hold must not be refused as oversized forever.
    monkeypatch.setenv('CAP_HOLD_RECOVERY_AUDIO_HOURS_PER_HOUR', '60')
    hook.row.update(seconds=7200.0)
    monkeypatch.setattr(adapter, 'enabled_for', lambda row, mode=None, uid=None: True)

    async def admit(uid, snapshot, row):
        return adapter.HeldAdmission('admitted', 'bp_job')

    monkeypatch.setattr(adapter, 'admit_held', admit)
    monkeypatch.setattr(cap_hold_recovery.cap_hold_reservations, 'reserve', lambda *a, **k: None)
    assert await cap_hold_recovery.recover_selected(UID, hook.snapshot) is True
    assert hook.paced == [3600.0]


@pytest.mark.asyncio
async def test_a_granted_hand_off_clears_an_earlier_pacing_deferral(hook, monkeypatch):
    hook.row.update(seconds=10.0, pacing_deferred_since=900.0, pacing_reason='capacity', next_attempt_at=950.0)
    monkeypatch.setattr(adapter, 'enabled_for', lambda row, mode=None, uid=None: True)

    async def admit(uid, snapshot, row):
        return adapter.HeldAdmission('admitted', 'bp_job')

    monkeypatch.setattr(adapter, 'admit_held', admit)
    monkeypatch.setattr(cap_hold_recovery.cap_hold_reservations, 'reserve', lambda *a, **k: None)
    assert await cap_hold_recovery.recover_selected(UID, hook.snapshot) is True
    assert hook.events[0] == ('save', {'pacing_deferred_since': 0, 'pacing_reason': '', 'next_attempt_at': 0})


@pytest.mark.asyncio
@pytest.mark.parametrize('projected, erased', [(True, [('erase',)]), (False, [])], ids=['projected', 'pending'])
async def test_reselecting_a_batch_admitted_row_erases_only_after_projection(hook, monkeypatch, projected, erased):
    monkeypatch.setattr(cap_hold_recovery, '_storage_disabled', lambda _: True)
    hook.row.update(state='batch_admitted', batch_job_id='bp_job')
    monkeypatch.setattr(cap_hold, 'claim', lambda *a: pytest.fail('terminal hand-off claimed again'))
    monkeypatch.setattr(adapter, 'admit_held', lambda *a: pytest.fail('terminal hand-off re-admitted'))
    monkeypatch.setattr(adapter, 'projected_result', lambda uid, job_id: _COMPLETED if projected else None)
    monkeypatch.setattr(cap_hold_recovery.cap_hold_reservations, 'release_projected', lambda *a: None)
    assert await cap_hold_recovery.recover_selected(UID, hook.snapshot) is True
    assert hook.events == erased  # never settles (no double bill); never erases unprojected audio


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'row',
    [
        {'state': 'held', 'batch_job_id': 'bp_job'},
        {'state': 'batch_admitted'},
        {'state': 'purged', 'batch_job_id': 'bp_job'},
    ],
    ids=['not-handed-off', 'no-job', 'already-purged'],
)
async def test_finish_handoff_ignores_rows_that_are_not_pending_hand_offs(hook, monkeypatch, row):
    monkeypatch.setattr(adapter, 'projected_result', lambda *a: pytest.fail('status read for a non hand-off'))
    assert await cap_hold_recovery.finish_handoff(UID, hook.snapshot, row) is False
    assert hook.events == []


@pytest.mark.asyncio
async def test_finish_handoff_keeps_the_audio_when_the_status_read_fails(hook, monkeypatch):
    def unreadable(uid, job_id):
        raise RuntimeError('store unavailable')

    monkeypatch.setattr(adapter, 'projected_result', unreadable)
    row = {'state': 'batch_admitted', 'batch_job_id': 'bp_job'}
    assert await cap_hold_recovery.finish_handoff(UID, hook.snapshot, row) is False
    assert hook.events == []


class _LedgerStore:
    def __init__(self, intakes, content):
        self.docs = {'intakes': intakes, 'content': content}

    def run(self, operation):
        return operation(SimpleNamespace(get=lambda collection, key: self.docs[collection].get(key)))


_COMPLETED = {'new_memories': [], 'updated_memories': [], 'total_segments': 1, 'failed_segments': 0, 'errors': []}


@pytest.mark.parametrize(
    'intake, ledger, expected',
    [
        ({'owner_id': UID, 'content_id': 'c'}, {'status': 'completed', 'result': _COMPLETED}, True),
        ({'owner_id': UID, 'content_id': 'c'}, {'status': 'processing'}, False),
        ({'owner_id': UID, 'content_id': 'c'}, {'status': 'partial', 'result': _COMPLETED}, False),
        ({'owner_id': UID, 'content_id': 'c'}, None, False),
        ({'owner_id': 'someone-else', 'content_id': 'c'}, {'status': 'completed', 'result': _COMPLETED}, False),
        (None, None, False),
    ],
    ids=['completed', 'processing', 'partial', 'no-ledger', 'foreign-owner', 'no-intake'],
)
def test_projected_result_needs_a_completed_ledger_for_this_owner(intake, ledger, expected):
    store = _LedgerStore({'bp_job': intake} if intake else {}, {f'{UID}/c': ledger} if ledger else {})
    assert adapter.projected_result(UID, 'bp_job', store=store) == (_COMPLETED if expected else None)


def test_batch_admitted_transition_leaves_nothing_held_so_checkpoint_decrements_the_summary():
    held = {'state': 'held', 'seconds': 42.0}
    assert cap_hold.remaining_seconds(held) == 42.0
    assert cap_hold.remaining_seconds({**held, 'state': 'batch_admitted', 'batch_job_id': 'bp_job'}) == 0.0


def test_checkpoint_decrements_the_held_summary_once_on_batch_admitted(monkeypatch):
    from contextlib import nullcontext
    from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore

    path = ('users', UID, 'stt_cap_holds', 'hold-1')
    summary = ('users', UID, cap_hold.SUMMARY_COLLECTION, 'current')
    client = StrictFirestore(
        {
            path: {'state': 'held', 'seconds': 42.0, 'lease_until': 0},
            summary: {'version': 2, 'seconds': 42.0, 'count': 1},
        }
    )
    ref = client.document('/'.join(path))
    monkeypatch.setattr(cap_hold, 'get_firestore_client', lambda: client)
    monkeypatch.setattr(cap_hold, 'external_write_fence', lambda _: nullcontext())
    monkeypatch.setattr(cap_hold, 'ensure_summary', lambda uid: None)
    monkeypatch.setattr(cap_hold, 'forget_request_reads', lambda uid: None)
    monkeypatch.setattr(cap_hold.time, 'time', lambda: 100.0)
    token = cap_hold.claim(UID, ref, 100.0)['lease_token']
    handoff = {'state': 'batch_admitted', 'batch_job_id': 'bp_job'}
    assert cap_hold.checkpoint(UID, ref, token, handoff)
    assert client.rows[summary] == {'version': 2, 'seconds': 0.0, 'count': 0}
    assert cap_hold.checkpoint(UID, ref, token, handoff)  # a retried save never double-decrements
    assert client.rows[summary] == {'version': 2, 'seconds': 0.0, 'count': 0}


@pytest.mark.asyncio
async def test_go_handoff_keeps_real_handle_and_requires_matching_projection_after_rollback(held, monkeypatch):
    from utils.batch_pipeline import go_session

    monkeypatch.setattr(cap_hold_recovery, '_storage_disabled', lambda _: True)
    handle = 'bp_go_' + 'b' * 64
    content = adapter.held_content_id(UID, held.snapshot.id)
    held.answer['response'] = JSONResponse(status_code=202, content={'job_id': handle})
    assert await adapter.admit_held(UID, held.snapshot, {'state': 'held'}) == adapter.HeldAdmission('admitted', handle)
    monkeypatch.delenv('GO_BATCH_BACKFILL_ROUTE', raising=False)
    row = {'state': 'batch_admitted', 'batch_job_id': handle}
    receipt = dict(content_id=content, job_id=handle, found=True, projected=True, seconds=2)
    calls = []
    monkeypatch.setattr(
        cap_hold_recovery.cap_hold_reservations, 'settle_go', lambda *args: calls.append('debit') or True
    )
    monkeypatch.setattr(cap_hold_recovery, '_erase', lambda *args: calls.append('erase'))
    for reply in (
        None,
        {},
        dict(receipt, projected=False),
        dict(receipt, content_id='a' * 64),
        dict(receipt, job_id='bp_go_' + '1' * 64),
        dict(receipt, seconds=-1),
    ):
        monkeypatch.setattr(go_session, '_call', lambda *args: reply)
        assert not await cap_hold_recovery.finish_handoff(UID, held.snapshot, row)
        assert calls == []
    monkeypatch.setattr(go_session, '_call', lambda *args: receipt)
    assert await cap_hold_recovery.finish_handoff(UID, held.snapshot, row)
    assert calls == ['debit', 'erase']


@pytest.mark.asyncio
async def test_go_all_failed_releases_capacity_and_marks_hold_retained(held, monkeypatch):
    from utils.batch_pipeline import go_session

    handle = 'bp_go_' + 'd' * 64
    content = adapter.held_content_id(UID, held.snapshot.id)
    row = {'state': 'batch_admitted', 'batch_job_id': handle}
    receipt = dict(content_id=content, job_id=handle, found=True, projected=False, failed=True, seconds=0)
    settled = []
    monkeypatch.setattr(go_session, '_call', lambda *args: receipt)
    monkeypatch.setattr(
        cap_hold_recovery.cap_hold_reservations, 'settle_go', lambda *args: settled.append(args) or True
    )
    monkeypatch.setattr(cap_hold_recovery, '_erase', lambda *args: pytest.fail('erased failed hold'))
    assert not await cap_hold_recovery.finish_handoff(UID, held.snapshot, row)
    assert settled == [(UID, held.snapshot, handle, receipt)]


def test_settle_go_failed_receipt_marks_hold_retained_without_charging(monkeypatch):
    from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
    import database.batch_pipeline_backfill_usage as backfill_usage
    from utils.sync import cap_hold_reservations

    handle = 'bp_go_' + 'f' * 64
    hold_id = 'hold-failed-1'
    hold_key = ('users', UID, 'sync_cap_holds', hold_id)
    res_key = ('users', UID, 'sync_cap_hold_reservations', 'active')
    client = StrictFirestore(
        {
            hold_key: {'state': 'batch_admitted', 'batch_job_id': handle},
            res_key: {'entries': {hold_id: {'batch_job_id': handle, 'period': '2026-12', 'seconds': 120}}},
        }
    )
    monkeypatch.setattr(cap_hold_reservations, 'get_firestore_client', lambda: client)
    monkeypatch.setattr(
        cap_hold_reservations,
        '_ref',
        lambda uid, c: c.collection('users').document(uid).collection('sync_cap_hold_reservations').document('active'),
    )
    monkeypatch.setattr(backfill_usage, 'publish', lambda c, u, write: write(c.transaction()))

    snap = SimpleNamespace(
        id=hold_id, reference=client.collection('users').document(UID).collection('sync_cap_holds').document(hold_id)
    )
    receipt = {'job_id': handle, 'projected': False, 'failed': True, 'seconds': 0}
    assert cap_hold_reservations.settle_go(UID, snap, handle, receipt) is True
    assert client.rows[res_key] == {'entries': {}}
    assert client.rows[hold_key]['state'] == 'retained'
    assert client.rows[hold_key]['next_attempt_at'] == cap_hold_reservations.RETAINED_NEXT_ATTEMPT_AT
    assert client.rows[hold_key]['go_usage_job'] == handle
    assert not any(k[2] == 'hourly_usage' for k in client.rows if len(k) > 2)


@pytest.mark.asyncio
async def test_whole_audio_confirmation_is_bound_to_the_decoded_units(held):
    from utils.batch_pipeline import go_session

    await adapter.admit_held(UID, held.snapshot, {'state': 'held'})
    (unit,) = held.decoded
    handle = go_session.upload_handle([go_session.chunk_key(UID.encode(), unit.wav, unit.capture_at)])
    held.answer['response'] = JSONResponse(status_code=202, content={'job_id': handle})
    assert (await adapter.admit_held(UID, held.snapshot, {'state': 'held'})).whole_audio
    held.meta['early_capture_offset'] = 1.0
    assert not (await adapter.admit_held(UID, held.snapshot, {'state': 'held'})).whole_audio


@pytest.mark.parametrize('change', ['collapsed', 'foreign_keys', 'purged', 'valid'])
async def test_full_upload_requires_same_manifest(artifacts, settled_source, monkeypatch, held, change):
    from unittest.mock import AsyncMock
    from utils.batch_pipeline import go_session

    recovery = cap_hold_recovery
    row, paths, objects, _, snap = artifacts
    monkeypatch.setenv('CAP_HOLD_SOURCE_RETENTION_ENABLED', 'true')
    monkeypatch.setattr(cap_hold, 'read_audio', lambda uid, row, path: _wav(path, 4))
    keys = []

    async def send(**kwargs):
        for unit in kwargs['decode'](2):
            keys.append(go_session.chunk_key(b'synthetic', unit.wav, unit.capture_at))
        return JSONResponse(status_code=202, content={'job_id': go_session.upload_handle(sorted(keys))})

    monkeypatch.setattr(intake, 'accept_upload', send)
    row.update(state='held', lease_token='synthetic')
    monkeypatch.setattr(recovery, '_selected_lane', AsyncMock(return_value='sync'))
    monkeypatch.setattr(recovery.cap_hold, 'claim', lambda *a: dict(row))
    monkeypatch.setattr(recovery.cap_hold, 'checkpoint', lambda u, ref, t, update: row.update(update) or True)
    monkeypatch.setattr(recovery.cap_hold, 'release', lambda *a: None)
    monkeypatch.setattr(recovery.cap_hold_admission, 'enabled_for', lambda *args, **kw: True)
    monkeypatch.setattr(recovery, '_new_dispatch_allowed', lambda *a: True)
    monkeypatch.setattr(recovery, '_handoff_paced', AsyncMock(return_value=True))
    monkeypatch.setattr(recovery.cap_hold_reservations, 'reserve', lambda *args, **kw: None)
    assert await recovery.recover_selected('synthetic', snap)
    job = row['batch_job_id']
    assert len(keys) == 2 and row['whole_audio_job'] == job
    if change == 'collapsed':
        keys = [job[6:]]
        assert go_session.upload_handle(keys) == job
    elif change == 'foreign_keys':
        keys = ['1' * 64, '2' * 64]
    receipt = dict(
        job_id=job,
        projected=True,
        cancelled=False,
        seconds=3,
        remaining_audio_saved=True,
        purged_count=int(change == 'purged'),
        segments=len(keys),
        audio_parts=dict.fromkeys(keys, 'saved'),
    )
    monkeypatch.setattr(recovery.go_backfill, 'terminal_hold', lambda *_: receipt)
    monkeypatch.setattr(go_session, 'status', lambda *a, **kw: None)
    monkeypatch.setattr(recovery.cap_hold_reservations, 'settle_go', lambda *a: True)
    assert await recovery.finish_handoff('synthetic', snap) is (change == 'valid')
    assert objects == (set() if change == 'valid' else paths)
