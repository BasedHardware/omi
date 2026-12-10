"""live_stt_teardown_failure: one bounded line naming why a live attempt ended as failure (SCA-7923)."""

import logging
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from routers.listen.contracts import ListenSessionState
from routers.listen.runtime import ListenSessionRuntime
from utils.observability.listen_close import live_failure_source, log_live_teardown_failure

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
    state.ws_close_initiator, state.ws_close_code = 'client', 1000
    with caplog.at_level(logging.WARNING, logger=_LOGGER):
        log_live_teardown_failure(state, _attempt())
    line = _line(caplog)
    assert f'cause={cause}' in line
    assert 'provider=modulate platform=unknown source=desktop language=ja' in line
    assert 'close_initiator=client close_code_class=1000' in line


def test_unbounded_values_fold_and_no_identifiers_leak(caplog):
    state = ListenSessionState(close_code=1011)
    state.ws_close_initiator, state.ws_close_code = 'attacker', 4321
    with caplog.at_level(logging.WARNING, logger=_LOGGER):
        log_live_teardown_failure(state, _attempt(language='ja\nuid=secret'))
    line = _line(caplog)
    assert 'language=other' in line
    assert 'close_initiator=unknown close_code_class=other' in line
    assert 'failure_source=none' in line
    assert 'secret' not in line


def test_log_never_raises(caplog):
    class Exploding:
        def __getattr__(self, name):
            raise RuntimeError('boom')

    with caplog.at_level(logging.WARNING, logger=_LOGGER):
        log_live_teardown_failure(Exploding(), _attempt())
    assert any('teardown failure log failed' in r.getMessage() for r in caplog.records)


def _runtime(**state):
    runtime = object.__new__(ListenSessionRuntime)
    runtime.state = ListenSessionState(**state)
    runtime.state.live_transcription_attempt = MagicMock(provider='modulate', platform='unknown', source='desktop')
    runtime.state.live_transcription_attempt.language = 'ja'
    return runtime


def test_teardown_failure_logs_once_with_its_source(caplog):
    runtime = _runtime(live_transcription_failed=True, live_transcription_failure_source='supervisor_lifetime_done')
    with caplog.at_level(logging.WARNING, logger=_LOGGER):
        ListenSessionRuntime._finish_live_transcription(runtime)
    runtime.state.live_transcription_attempt.finish.assert_called_once_with('failure', phase='teardown')
    line = _line(caplog)
    assert 'cause=listen_failed failure_source=supervisor_lifetime_done' in line


def test_cancelled_teardown_does_not_log(caplog):
    runtime = _runtime()
    with caplog.at_level(logging.WARNING, logger=_LOGGER):
        ListenSessionRuntime._finish_live_transcription(runtime)
    runtime.state.live_transcription_attempt.finish.assert_called_once_with('cancelled', phase='teardown')
    assert not [r for r in caplog.records if r.getMessage().startswith('live_stt_teardown_failure')]
