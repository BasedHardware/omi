from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import Mock

import pytest

from services import conversation_selfheal, selfheal_pilot
from utils.selfheal_pilot_accounting import reservation_exceeded, reservation_remaining_usd


def _priced_environment() -> dict[str, str]:
    return {
        'SELFHEAL_PILOT_MAX_NOTES_USD_PER_ROW': '0.02',
        'SELFHEAL_PILOT_MAX_DIARIZATION_USD_PER_ROW': '0.01',
        'SELFHEAL_PILOT_MAX_EMBEDDING_USD_PER_ROW': '0.01',
        'SELFHEAL_PILOT_MAX_DOWNSTREAM_USD_PER_ROW': '0.01',
        'SELFHEAL_PILOT_DIARIZATION_USD_PER_AUDIO_MINUTE': '0.03',
        'SELFHEAL_PILOT_EMBEDDING_USD_PER_CALL': '0.004',
        'LLM_GATEWAY_ACCOUNTING_ENABLED': 'true',
        'OMI_LLM_GATEWAY_FEATURE_MODE': 'gateway',
    }


def test_cost_meter_requires_every_cap_rate_and_gateway_accounting():
    environ = _priced_environment()
    assert selfheal_pilot.cost_ceiling_by_type(environ) == {
        'notes': 0.02,
        'diarization': 0.01,
        'embedding': 0.01,
        'downstream': 0.01,
    }
    for key in (
        'SELFHEAL_PILOT_MAX_NOTES_USD_PER_ROW',
        'SELFHEAL_PILOT_DIARIZATION_USD_PER_AUDIO_MINUTE',
        'SELFHEAL_PILOT_EMBEDDING_USD_PER_CALL',
        'LLM_GATEWAY_ACCOUNTING_ENABLED',
        'OMI_LLM_GATEWAY_FEATURE_MODE',
    ):
        missing = dict(environ)
        missing.pop(key)
        assert selfheal_pilot.cost_ceiling_by_type(missing) is None


def test_spend_cap_precedes_row_cap_and_never_overbooks():
    stop = selfheal_pilot.admission_stop_reason(
        admitted_count=5_000,
        spent_usd=99.99,
        reserved_usd=0,
        next_row_ceiling_usd=0.02,
    )
    assert stop == 'spend_cap'
    assert (
        selfheal_pilot.admission_stop_reason(
            admitted_count=5_000,
            spent_usd=90,
            reserved_usd=0,
            next_row_ceiling_usd=0.02,
        )
        == 'row_cap'
    )
    assert (
        selfheal_pilot.admission_stop_reason(
            admitted_count=4_999,
            spent_usd=99.98,
            reserved_usd=0,
            next_row_ceiling_usd=0.02,
        )
        is None
    )


def test_observed_cost_reduces_only_its_reserved_liability():
    row = {
        'reserved_cost_usd_by_type': {
            'notes': 0.02,
            'diarization': 0.01,
            'embedding': 0.01,
            'downstream': 0.01,
        },
        'cost_usd_by_type': {'notes': 0.007, 'diarization': 0.004, 'embedding': 0, 'downstream': 0},
    }

    assert round(reservation_remaining_usd(row), 6) == 0.039
    assert reservation_exceeded(row) is False

    overrun = {
        **row,
        'cost_usd_by_type': {**row['cost_usd_by_type'], 'diarization': 0.011},
    }
    assert round(reservation_remaining_usd(overrun), 6) == 0.033
    assert reservation_exceeded(overrun) is True


def test_oldest_candidate_selection_is_global_and_bounded():
    heap = []
    base = datetime(2026, 12, 1, tzinfo=timezone.utc)
    for sequence, seconds in enumerate((10, 1, 5, 2, 0), start=1):
        selfheal_pilot.retain_oldest_candidate(
            heap,
            {'path': f'users/u/conversations/{sequence}', 'sort_clock': base.replace(second=seconds)},
            limit=3,
            sequence=sequence,
        )
    assert [row['path'] for row in selfheal_pilot.ordered_candidates(heap)] == [
        'users/u/conversations/5',
        'users/u/conversations/2',
        'users/u/conversations/4',
    ]


def test_pilot_mode_refuses_to_scan_without_a_complete_cost_meter(monkeypatch):
    monkeypatch.setenv('SELFHEAL_PILOT_ENABLED', 'true')
    for key in _priced_environment():
        monkeypatch.delenv(key, raising=False)
    scanned = []
    result = conversation_selfheal.run_selfheal_tick(
        mode='pilot',
        firestore_client=object(),
        scan_fn=lambda **kwargs: scanned.append(kwargs),
    )
    assert result['stop_reason'] == 'spend_meter_unpriced'
    assert scanned == []


def test_pilot_dry_run_does_not_read_or_write(monkeypatch):
    monkeypatch.setenv('SELFHEAL_PILOT_ENABLED', 'true')
    scanned = []
    result = conversation_selfheal.run_selfheal_tick(
        mode='pilot',
        dry_run=True,
        firestore_client=object(),
        scan_fn=lambda **kwargs: scanned.append(kwargs),
    )
    assert result['stop_reason'] == 'dry_run'
    assert scanned == []


def test_halted_pilot_finishes_home_readback_without_admitting_more(monkeypatch):
    monkeypatch.setenv('SELFHEAL_PILOT_ENABLED', 'true')
    for key, value in _priced_environment().items():
        monkeypatch.setenv(key, value)
    states = iter(
        [
            {'status': 'prepared'},
            {'status': 'prepared'},
            {'status': 'halted', 'halt_reason': 'observed_spend_over_cap'},
        ]
    )
    monkeypatch.setattr(selfheal_pilot, 'get_state', lambda **kwargs: next(states))
    monkeypatch.setattr(
        selfheal_pilot,
        'get_candidates',
        lambda **kwargs: [
            {
                'uid': 'u1',
                'conversation_id': 'c1',
                'path': 'users/u1/conversations/c1',
                'status': 'admitted',
                'job_id': 'job-1',
            }
        ],
    )
    recorded = Mock()
    monkeypatch.setattr(selfheal_pilot, 'record_result', recorded)
    monkeypatch.setattr(conversation_selfheal.home_feed_db, '_visible', lambda row: True)

    def verify(entries, **kwargs):
        kwargs['result_callback'](entries[0], 'healed', {'status': 'completed'}, None)
        return []

    monkeypatch.setattr(conversation_selfheal, '_verify_pending_attempts', verify)
    request = Mock(side_effect=AssertionError('halted pilot must not admit'))
    result = conversation_selfheal._run_pilot_tick(
        firestore_client=object(),
        now=datetime(2026, 12, 17, tzinfo=timezone.utc),
        dry_run=False,
        scan_fn=lambda **kwargs: (_ for _ in ()).throw(AssertionError('cohort is already prepared')),
        request_finalization_fn=request,
        conversation_reader=lambda uid, cid: None,
        job_reader=lambda *args, **kwargs: None,
    )

    assert result['healed'] == 1
    assert result['stop_reason'] == 'observed_spend_over_cap'
    assert request.call_count == 0
    recorded.assert_called_once_with(
        'users/u1/conversations/c1',
        outcome='healed',
        home_visible_after=True,
        now=recorded.call_args.kwargs['now'],
        firestore_client=recorded.call_args.kwargs['firestore_client'],
    )


def test_pilot_kill_switch_defaults_on_only_in_pilot_mode(monkeypatch):
    monkeypatch.setenv('SELFHEAL_MODE', 'pilot')
    monkeypatch.delenv('SELFHEAL_PILOT_ENABLED', raising=False)
    assert conversation_selfheal.selfheal_mode() == 'pilot'
    for value in ('false', '0', '', 'invalid'):
        monkeypatch.setenv('SELFHEAL_PILOT_ENABLED', value)
        assert conversation_selfheal.selfheal_mode() == 'off'
    monkeypatch.delenv('SELFHEAL_PILOT_ENABLED')
    monkeypatch.delenv('SELFHEAL_MODE')
    assert conversation_selfheal.selfheal_mode() == 'off'


def test_pilot_ramp_waits_for_verified_recoveries_and_stops_on_failure():
    for healed, limit in ((0, 1), (1, 5), (4, 5), (5, 10)):
        state = {'admitted_count': healed + limit - 1, 'healed_count': healed, 'failed_count': 0}
        assert selfheal_pilot.ramp_stop_reason(state) is None
        state['admitted_count'] += 1
        assert selfheal_pilot.ramp_stop_reason(state) == 'awaiting_verification'
        state['failed_count'] = 1
        assert selfheal_pilot.ramp_stop_reason(state) == 'pilot_recovery_failed'
    assert selfheal_pilot.ramp_stop_reason({}) == 'pilot_state_unavailable'


def test_expired_pilot_lease_remains_pending(monkeypatch):
    monkeypatch.setattr(conversation_selfheal, 'account_deletion_blocks_user_work', lambda uid: False)
    now = datetime(2026, 12, 19, tzinfo=timezone.utc)
    entry = {'uid': 'u', 'conversation_id': 'c', 'job_id': 'j'}
    callback = Mock()
    pending = conversation_selfheal._verify_pending_attempts(
        [entry],
        firestore_client=object(),
        conversation_reader=Mock(),
        job_reader=lambda *a, **kw: {'status': 'leased', 'lease_expires_at': now},
        counters={},
        now=now,
        result_callback=callback,
    )
    assert pending == [entry]
    callback.assert_not_called()


def test_pilot_erasure_retries_children_before_removing_parent():
    from unittest.mock import MagicMock

    import pytest

    from database.user_data_deletion import purge_selfheal_pilot_rows

    client = MagicMock()
    query = (
        client.collection.return_value.document.return_value.collection.return_value.where.return_value.limit.return_value
    )
    snapshot = MagicMock()
    query.stream.side_effect = [[snapshot], [snapshot], []]
    ref = snapshot.reference
    event = Mock()
    event.delete.side_effect = [RuntimeError('interrupted'), None]
    ref.collection.return_value.list_documents.return_value = [event]
    with pytest.raises(RuntimeError, match='interrupted'):
        purge_selfheal_pilot_rows('u', client)
    ref.delete.assert_not_called()
    purge_selfheal_pilot_rows('u', client)
    ref.collection.assert_called_with('cost_events')
    assert event.delete.call_count == 2
    ref.delete.assert_called_once()


def _pilot_ledger(monkeypatch):
    from unittest.mock import MagicMock

    from utils import selfheal_pilot_accounting as meter

    monkeypatch.setattr(selfheal_pilot.firestore, 'transactional', lambda fn: fn)
    client = MagicMock()
    monkeypatch.setattr(meter, 'get_data_plane_firestore_client', lambda: client)
    run = client.collection.return_value.document.return_value
    row = run.collection.return_value.document.return_value
    event = row.collection.return_value.document.return_value
    event.get.return_value.exists = False
    state = dict(status='prepared', admitted_count=1, healed_count=0, failed_count=0, spent_usd=0.0, reserved_usd=0.04)
    data = dict(
        status='admitted',
        reserved_cost_usd_by_type={key: 0.01 for key in selfheal_pilot.PILOT_COST_LIMIT_ENV},
        reservation_remaining_usd=0.04,
        cost_usd_by_type={},
    )
    run.get.return_value.exists = row.get.return_value.exists = True
    run.get.return_value.to_dict.return_value = state
    row.get.return_value.to_dict.return_value = data

    def write(ref, updates, **kwargs):
        (state if ref is run else data).update(updates)

    transaction = client.transaction.return_value
    transaction.set.side_effect = transaction.update.side_effect = write
    transaction.create.side_effect = lambda ref, values: setattr(ref.get.return_value, 'exists', True)
    return client, state, data


@pytest.mark.parametrize(
    ('status', 'reserved_usd'),
    [('halted', 0.04), ('prepared', 0.0)],
    ids=['halted-meter', 'exhausted-global-reservation'],
)
def test_gateway_attempt_hold_rejects_halt_or_exhausted_reservation(monkeypatch, status, reserved_usd):
    from utils.selfheal_pilot_accounting import hold_gateway_attempt

    client, state, row = _pilot_ledger(monkeypatch)
    state['status'] = status
    state['reserved_usd'] = reserved_usd

    with pytest.raises(RuntimeError, match='pilot gateway attempt denied'):
        hold_gateway_attempt(
            selfheal_pilot.PILOT_ID,
            'u',
            'c',
            'jev_conversation_relevance',
            'attempt-1',
            1_000,
            firestore_client=client,
        )

    assert row.get('pending_gateway', {}) == {}


def test_incomplete_spend_meter_never_reserves(monkeypatch):
    client, state, row = _pilot_ledger(monkeypatch)
    row['status'] = 'selected'
    for missing in (None, 'spent_usd', 'reserved_usd'):
        state.update(spent_usd=99.95, reserved_usd=0.04, admitted_count=20, healed_count=19)
        if missing:
            del state[missing]
        ok, reason = selfheal_pilot.try_reserve_admission(
            'users/u/conversations/c',
            {key: 0.005 for key in selfheal_pilot.PILOT_COST_LIMIT_ENV},
            now=datetime.now(timezone.utc),
            firestore_client=client,
        )
        assert not ok
        assert reason == ('spend_meter_unreadable' if missing else 'spend_cap')
    client.transaction.return_value.set.assert_not_called()


def test_oversized_diarization_never_reaches_http(monkeypatch):
    import time

    import pytest

    from utils.selfheal_pilot_accounting import cost_row_scope
    from utils.stt import diarization

    _, state, _ = _pilot_ledger(monkeypatch)
    monkeypatch.setenv('HOSTED_DIARIZATION_API_URL', 'https://example.invalid')
    monkeypatch.setenv('SELFHEAL_PILOT_DIARIZATION_USD_PER_AUDIO_MINUTE', '0.03')
    post = Mock()
    monkeypatch.setattr(diarization.httpx, 'post', post)
    with cost_row_scope(selfheal_pilot.PILOT_ID, 'u', 'c'), pytest.raises(RuntimeError, match='exceeds reservation'):
        diarization.HttpDiarizer('pyannote').diarize(bytes(32000 * 600), deadline=time.monotonic() + 60)
    post.assert_not_called()
    assert state['spent_usd'] == 0


def test_terminal_row_retains_hold_and_books_late_gateway_attempt_once(monkeypatch):
    import pytest

    from database.llm_gateway_accounting import record_selfheal_pilot_cost
    from utils.selfheal_pilot_accounting import hold_gateway_attempt

    client, state, row = _pilot_ledger(monkeypatch)
    args = (selfheal_pilot.PILOT_ID, 'u', 'c', 'jev_conversation_relevance')
    hold_gateway_attempt(*args, 'attempt', 8000, firestore_client=client)
    with pytest.raises(RuntimeError, match='denied'):
        hold_gateway_attempt(*args, 'retry', 3000, firestore_client=client)
    selfheal_pilot.record_result(
        'users/u/conversations/c',
        outcome='healed',
        home_visible_after=True,
        now=datetime.now(timezone.utc),
        firestore_client=client,
    )
    assert state['reserved_usd'] == 0.04
    event = dict(
        selfheal_pilot_id=selfheal_pilot.PILOT_ID,
        selfheal_pilot_conversation_id='c',
        user_uid='u',
        attempt_id='attempt',
        feature='jev_conversation_relevance',
        estimated_cost_micro_usd=7000,
        cost_status='estimated',
    )
    record_selfheal_pilot_cost(client, event)
    record_selfheal_pilot_cost(client, event)
    assert state['reserved_usd'] == pytest.approx(0)
    assert state['spent_usd'] == 0.007
    assert row['cost_usd_by_type']['downstream'] == 0.007
    assert row['pending_gateway'] == {}
    assert row['status'] == 'healed'
