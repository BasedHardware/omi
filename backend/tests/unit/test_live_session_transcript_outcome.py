"""Headline SLI: one transcript-outcome counter per backend-STT listen session."""

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from routers.listen.edge import EDGE_SESSIONS
from routers.listen.runtime import ListenSessionRuntime
from utils.stt.live_metrics import WINDOW_CANARY_OUTCOME, COST_CANARY_OUTCOME


def _runtime(
    *,
    use_custom_stt=False,
    delivered=False,
    failed=False,
    terminal=False,
    close_code=1001,
    first_audio=None,
    last_audio=None,
    vad_gate='unset',
    total_speech_ms=None,
    speech_ms_total=None,
):
    runtime = object.__new__(ListenSessionRuntime)
    runtime.use_custom_stt = use_custom_stt
    runtime.state = SimpleNamespace(
        live_transcript_delivered=delivered,
        live_transcription_failed=failed,
        stt_terminal_failure=terminal,
        close_code=close_code,
        first_audio_byte_timestamp=first_audio,
        last_audio_received_time=last_audio,
    )
    runtime.request = SimpleNamespace(uid='uid-1', source='omi', client_conversation_id='recording-1')
    runtime.client_device_context = SimpleNamespace(platform='ios')
    if vad_gate == 'managed':
        runtime.receiver = SimpleNamespace(vad_gate=SimpleNamespace(total_speech_ms=total_speech_ms or 0))
    elif vad_gate == 'legacy':
        runtime.receiver = SimpleNamespace(
            vad_gate=SimpleNamespace(get_metrics=lambda: {'speech_ms_total': speech_ms_total or 0})
        )
    elif vad_gate == 'broken':
        runtime.receiver = SimpleNamespace(
            vad_gate=SimpleNamespace(get_metrics=lambda: (_ for _ in ()).throw(RuntimeError('boom')))
        )
    else:
        runtime.receiver = SimpleNamespace(vad_gate=None)
    return runtime


def _outcome(runtime):
    with patch('routers.listen.runtime.record_live_session_transcript_outcome') as record:
        ListenSessionRuntime._record_session_transcript_outcome(runtime)
        calls = [call.kwargs['outcome'] for call in record.call_args_list]
    # exactly once, and idempotent on a second teardown pass
    ListenSessionRuntime._record_session_transcript_outcome(runtime)
    assert record.call_count == len(calls)
    assert len(calls) == 1
    return calls[0]


def test_transcript_delivered_wins_over_everything():
    runtime = _runtime(delivered=True, terminal=True, close_code=1011)
    assert _outcome(runtime) == 'transcribed'


def test_canary_outcome_uses_stable_allocation_arm(monkeypatch):
    monkeypatch.setenv('STT_CONNECT_ORDER_FROM_CONFIG', 'true')
    runtime = _runtime(delivered=True)
    for percent, arm in [('100', 'window'), ('0', 'control')]:
        monkeypatch.setenv('PARAKEET_WINDOW_ALLOCATION_PERCENT', percent)
        before = WINDOW_CANARY_OUTCOME.labels(arm=arm, outcome='transcribed', demand_cohort='ineligible')._value.get()
        runtime._session_transcript_outcome_recorded = False
        _outcome(runtime)
        assert (
            WINDOW_CANARY_OUTCOME.labels(arm=arm, outcome='transcribed', demand_cohort='ineligible')._value.get()
            == before + 1
        )


def test_terminal_failure_is_never_excused_as_too_short():
    # The incident shape: initialize_stt exhausted the chain before any audio.
    runtime = _runtime(terminal=True, first_audio=None, last_audio=None)
    assert _outcome(runtime) == 'no_transcript'


def test_close_1011_without_terminal_flag_is_still_a_failure():
    runtime = _runtime(close_code=1011, first_audio=100.0, last_audio=160.0)
    assert _outcome(runtime) == 'no_transcript'


def test_heartbeat_idle_reap_of_silent_session_is_too_short():
    # lifetime_done (e.g. the 90s idle heartbeat reap) sets
    # live_transcription_failed without any STT failure; a silent session
    # keeps the too_short excuse instead of entering the failure ratio.
    runtime = _runtime(
        failed=True, close_code=1001, first_audio=100.0, last_audio=160.0, vad_gate='legacy', speech_ms_total=0
    )
    assert _outcome(runtime) == 'too_short'


def test_heartbeat_idle_reap_of_short_session_is_too_short():
    runtime = _runtime(failed=True, close_code=1001, first_audio=100.0, last_audio=105.0)
    assert _outcome(runtime) == 'too_short'


def test_lifetime_done_with_real_speech_is_still_no_transcript():
    # A genuine mid-session failure on a session that actually spoke is a
    # user-felt failure even though the flag is the generic one.
    runtime = _runtime(
        failed=True, close_code=1001, first_audio=100.0, last_audio=160.0, vad_gate='legacy', speech_ms_total=4200
    )
    assert _outcome(runtime) == 'no_transcript'


def test_short_audio_session_is_too_short():
    runtime = _runtime(first_audio=100.0, last_audio=105.0)
    assert _outcome(runtime) == 'too_short'


def test_no_audio_clean_teardown_is_too_short():
    runtime = _runtime(first_audio=None, last_audio=None)
    assert _outcome(runtime) == 'too_short'


def test_long_silent_session_with_vad_is_too_short():
    runtime = _runtime(first_audio=100.0, last_audio=160.0, vad_gate='legacy', speech_ms_total=0)
    assert _outcome(runtime) == 'too_short'


def test_long_silent_session_on_managed_chain_is_too_short():
    runtime = _runtime(first_audio=100.0, last_audio=160.0, vad_gate='managed', total_speech_ms=0)
    assert _outcome(runtime) == 'too_short'


def test_speechful_session_without_transcript_is_no_transcript():
    runtime = _runtime(first_audio=100.0, last_audio=160.0, vad_gate='legacy', speech_ms_total=4200)
    assert _outcome(runtime) == 'no_transcript'


def test_session_without_vad_falls_back_to_audio_span():
    runtime = _runtime(first_audio=100.0, last_audio=160.0, vad_gate=None)
    assert _outcome(runtime) == 'no_transcript'


def test_broken_gate_read_fails_open_to_no_transcript():
    runtime = _runtime(first_audio=100.0, last_audio=160.0, vad_gate='broken')
    assert _outcome(runtime) == 'no_transcript'


def test_custom_stt_sessions_are_not_counted():
    runtime = _runtime(use_custom_stt=True, delivered=True)
    with patch('routers.listen.runtime.record_live_session_transcript_outcome') as record:
        ListenSessionRuntime._record_session_transcript_outcome(runtime)
        ListenSessionRuntime._record_session_transcript_outcome(runtime)
    record.assert_not_called()


def test_teardown_seam_calls_the_recorder_after_attempt_terminalization():
    # The real seam: _teardown_components calls _finish_live_transcription then
    # the outcome recorder, so every disconnect path after STT init emits once.
    runtime = _runtime(delivered=True)
    runtime._finish_live_transcription = lambda: None
    with patch('routers.listen.runtime.record_live_session_transcript_outcome') as record:
        ListenSessionRuntime._record_session_transcript_outcome(runtime)
    record.assert_called_once_with(
        outcome='transcribed',
        demand_cohort='ineligible',
        uid='uid-1',
        source='omi',
        platform='ios',
        recording_id='recording-1',
    )


def test_no_transcript_outcome_emits_a_uid_scoped_product_counter():
    from utils.observability import transcription

    emitted = []
    with transcription._zero_transcript_events_lock:
        transcription._zero_transcript_events.clear()
    before = transcription.OMI_LIVE_SESSION_TRANSCRIPT_OUTCOME_TOTAL.labels(
        outcome='no_transcript', demand_cohort='ineligible'
    )._value.get()
    with patch.object(transcription, 'emit_product_event', side_effect=lambda **kwargs: emitted.append(kwargs)):
        transcription.record_live_session_transcript_outcome(
            outcome='no_transcript',
            uid='uid-1',
            source='omi',
            platform='ios',
            recording_id='recording-1',
        )

    after = transcription.OMI_LIVE_SESSION_TRANSCRIPT_OUTCOME_TOTAL.labels(
        outcome='no_transcript', demand_cohort='ineligible'
    )._value.get()
    assert after == before + 1
    assert emitted == [
        {
            'uid': 'uid-1',
            'event': 'Listen Socket Zero Transcript',
            'properties': {
                'transcription_source': 'omi',
                'app_platform': 'ios',
                'recording_correlation_id': 'ede9a6d90439902e',
                'coalesced_outcome_count': 1,
            },
        }
    ]


def test_no_transcript_product_events_coalesce_per_uid_but_aggregate_counts_every_session():
    from utils.observability import transcription

    emitted = []
    now = 1000.0
    with transcription._zero_transcript_events_lock:
        transcription._zero_transcript_events.clear()
    before = transcription.OMI_LIVE_SESSION_TRANSCRIPT_OUTCOME_TOTAL.labels(
        outcome='no_transcript', demand_cohort='ineligible'
    )._value.get()
    with (
        patch.object(transcription, '_zero_transcript_clock', side_effect=lambda: now),
        patch.object(transcription, 'emit_product_event', side_effect=lambda **kwargs: emitted.append(kwargs)),
    ):
        for recording_id in ('private-recording-a', 'private-recording-b'):
            transcription.record_live_session_transcript_outcome(
                outcome='no_transcript',
                uid='uid-coalesced',
                source='omi',
                platform='ios',
                recording_id=recording_id,
            )
        now += transcription._ZERO_TRANSCRIPT_EVENT_WINDOW_SECONDS
        transcription.record_live_session_transcript_outcome(
            outcome='no_transcript',
            uid='uid-coalesced',
            source='omi',
            platform='ios',
            recording_id='private-recording-c',
        )

    after = transcription.OMI_LIVE_SESSION_TRANSCRIPT_OUTCOME_TOTAL.labels(
        outcome='no_transcript', demand_cohort='ineligible'
    )._value.get()
    assert after == before + 3, 'Prometheus remains the authoritative outage signal'
    assert len(emitted) == 2
    assert emitted[1]['properties']['coalesced_outcome_count'] == 2
    correlations = [event['properties']['recording_correlation_id'] for event in emitted]
    assert all(len(value) == 16 for value in correlations)
    assert not any(value.startswith('private-recording') for value in correlations)


def test_transcribed_outcome_does_not_emit_uid_scoped_zero_transcript_event():
    from utils.observability import transcription

    with patch.object(transcription, 'emit_product_event') as emit:
        transcription.record_live_session_transcript_outcome(
            outcome='transcribed',
            uid='uid-1',
            source='omi',
            platform='ios',
        )

    emit.assert_not_called()


def test_outcome_children_are_queryable_from_process_start_without_increments():
    # All three children must exist before any session increments one: the
    # headline ratio's numerator is zero-filled in PromQL too, but a series
    # that was never born reads as No Data on a fresh pod, and the alert's
    # noDataState is OK. get_sample_value does not create children, so None
    # here means the pre-creation is missing.
    from prometheus_client import REGISTRY

    for outcome in ('transcribed', 'no_transcript', 'too_short'):
        sample = REGISTRY.get_sample_value(
            'omi_live_session_transcript_outcome_total', {'outcome': outcome, 'demand_cohort': 'ineligible'}
        )
        assert sample is not None, f'outcome="{outcome}" child must be pre-created at import'


def test_router_canary_counts_admission_arm_once_even_after_config_change(monkeypatch):
    runtime = _runtime(terminal=True)
    runtime._cost_routing_arm = 'on'
    monkeypatch.setenv('STT_ROUTING_MODE', 'shadow')
    counter = COST_CANARY_OUTCOME.labels(arm='on', outcome='no_transcript', demand_cohort='ineligible')
    before = counter._value.get()
    assert _outcome(runtime) == 'no_transcript'
    assert counter._value.get() == before + 1


def test_ineligible_session_has_no_router_canary_vote():
    runtime = _runtime(delivered=True)
    runtime._cost_routing_arm = None
    counters = [
        COST_CANARY_OUTCOME.labels(arm=arm, outcome='transcribed', demand_cohort='ineligible')
        for arm in ('on', 'control')
    ]
    before = [counter._value.get() for counter in counters]
    assert _outcome(runtime) == 'transcribed'
    assert [counter._value.get() for counter in counters] == before


@pytest.mark.parametrize('percent', ['broken', 'NaN', '101'])
def test_invalid_router_percent_cannot_abort_session_telemetry(monkeypatch, percent):
    from routers.listen import runtime as runtime_module

    runtime = _runtime(delivered=True)
    monkeypatch.setattr(runtime_module, 'managed_chain_enabled', lambda host: True)
    monkeypatch.setenv('STT_ROUTING_MODE', 'on')
    monkeypatch.setenv('STT_ROUTING_ON_PERCENT', percent)
    runtime._capture_cost_routing_arm()
    assert runtime._cost_routing_arm == 'control'
    assert _outcome(runtime) == 'transcribed'


@pytest.mark.parametrize(
    'batch,code,delivered,outcome',
    [
        (True, 1011, False, 'batch_failed'),
        (True, 1000, False, 'batch_closed'),
        (False, 1011, False, 'no_transcript'),
        (False, 1000, True, 'transcribed'),
    ],
)
def test_edge_teardown_counts_only_lep1_once(batch, code, delivered, outcome):
    counter = EDGE_SESSIONS.labels(outcome)
    before = counter._value.get()
    for edge in (False, True):
        runtime = _runtime(delivered=delivered, close_code=code)
        runtime.server_batch_only = batch
        runtime.request.listen_edge = edge
        with patch('routers.listen.runtime.record_live_session_transcript_outcome') as record:
            runtime._record_session_transcript_outcome()
            runtime._record_session_transcript_outcome()
        assert record.call_count == int(not batch)
        assert counter._value.get() == before + int(edge)
