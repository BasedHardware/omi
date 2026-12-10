"""live_stt_teardown_failure: one bounded line naming why a live attempt ended as failure (SCA-7923)."""

import logging
from types import SimpleNamespace
import asyncio
import threading
from unittest.mock import MagicMock

import pytest

from routers.listen.contracts import ListenSessionState
from routers.listen.runtime import ListenSessionRuntime
from utils.observability.listen_close import (
    live_failure_source,
    log_live_teardown_failure,
    note_ws_close,
    teardown_failure_cause,
)

_LOGGER = 'utils.observability.listen_close'


def _attempt(language='ja'):
    return SimpleNamespace(provider='modulate', platform='unknown', source='desktop', language=language)


def _line(caplog):
    lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith('live_stt_teardown_failure')]
    assert len(lines) == 1
    return lines[0]


@pytest.mark.parametrize(
    'reason,operation_error,expected',
    [
        ('lifetime_done', False, 'supervisor_lifetime_done'),
        ('crash', False, 'supervisor_crash'),
        ('disconnect', False, 'supervisor_disconnect'),
        ('anything-else', False, 'supervisor_other'),
        (None, True, 'operation_error'),
    ],
)
def test_failure_source_is_a_closed_vocabulary(reason, operation_error, expected):
    assert live_failure_source(reason, operation_error=operation_error) == expected


@pytest.mark.parametrize(
    'flags,cause',
    [
        ({'stt_terminal_failure': True, 'close_code': 1011}, 'stt_terminal'),
        ({'close_code': 1011}, 'close_1011'),
        (
            {'live_transcription_failed': True, 'live_transcription_failure_source': 'supervisor_lifetime_done'},
            'listen_failed',
        ),
    ],
)
def test_cause_names_the_flag_that_fired(caplog, flags, cause):
    state = ListenSessionState()
    for key, value in flags.items():
        setattr(state, key, value)
    assert teardown_failure_cause(state) == cause
    state.ws_close_initiator, state.ws_close_code = 'client', 1000
    with caplog.at_level(logging.WARNING, logger=_LOGGER):
        log_live_teardown_failure(state, _attempt(), teardown_failure_cause(state))
    line = _line(caplog)
    assert f'cause={cause}' in line
    assert 'provider=modulate platform=unknown source=desktop language=ja' in line
    assert 'close_initiator=client close_code_class=1000' in line


def test_unbounded_values_fold_and_no_identifiers_leak(caplog):
    state = ListenSessionState(close_code=1011)
    state.ws_close_initiator, state.ws_close_code = 'attacker', 4321
    with caplog.at_level(logging.WARNING, logger=_LOGGER):
        log_live_teardown_failure(state, _attempt(language='ja\nuid=secret'), 'uid=secret')
    line = _line(caplog)
    assert 'language=other' in line
    assert 'cause=other' in line
    assert 'close_initiator=unknown close_code_class=other' in line
    assert 'failure_source=none' in line
    assert 'secret' not in line


def test_log_never_raises(caplog):
    class Exploding:
        def __getattr__(self, name):
            raise RuntimeError('boom')

    with caplog.at_level(logging.WARNING, logger=_LOGGER):
        log_live_teardown_failure(Exploding(), _attempt(), 'listen_failed')
    assert any('teardown failure log failed' in r.getMessage() for r in caplog.records)


def _runtime(finished=False, **state):
    runtime = object.__new__(ListenSessionRuntime)
    runtime.state = ListenSessionState(**state)
    attempt = MagicMock(provider='modulate', platform='unknown', source='desktop', finished=finished)
    attempt.language = 'ja'
    runtime.state.live_transcription_attempt = attempt
    return runtime


def test_finish_records_failure_cause_without_logging(caplog):
    runtime = _runtime(live_transcription_failed=True)
    with caplog.at_level(logging.WARNING, logger=_LOGGER):
        ListenSessionRuntime._finish_live_transcription(runtime)
    runtime.state.live_transcription_attempt.finish.assert_called_once_with('failure', phase='teardown')
    assert runtime.state.live_teardown_failure == (runtime.state.live_transcription_attempt, 'listen_failed')
    assert not [r for r in caplog.records if r.getMessage().startswith('live_stt_teardown_failure')]


def test_already_finished_attempt_is_not_recorded():
    # A transcript was delivered (attempt finished as success); a later supervisor failure is a no-op terminal.
    runtime = _runtime(finished=True, live_transcription_failed=True)
    ListenSessionRuntime._finish_live_transcription(runtime)
    assert runtime.state.live_teardown_failure is None


def test_cancelled_teardown_is_not_recorded():
    runtime = _runtime()
    ListenSessionRuntime._finish_live_transcription(runtime)
    runtime.state.live_transcription_attempt.finish.assert_called_once_with('cancelled', phase='teardown')
    assert runtime.state.live_teardown_failure is None


def test_teardown_logs_after_the_close_is_observed(caplog):
    runtime = _runtime(live_transcription_failed=True, live_transcription_failure_source='supervisor_lifetime_done')
    blocked = threading.Event()
    blocked.set()
    runtime.request = MagicMock()
    runtime.request.owner_persistence_blocked = blocked
    runtime.receiver = None

    async def components():
        ListenSessionRuntime._finish_live_transcription(runtime)
        # Teardown observes or performs the close only after the attempt terminalized.
        note_ws_close(runtime.state, 'server', 1011)

    runtime._teardown_components = components
    with caplog.at_level(logging.WARNING, logger=_LOGGER):
        asyncio.run(ListenSessionRuntime._teardown(runtime))
    line = _line(caplog)
    assert 'cause=listen_failed failure_source=supervisor_lifetime_done' in line
    assert 'close_initiator=server close_code_class=1011' in line
