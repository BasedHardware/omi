from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import Mock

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
