"""live_stt_local_delivery_death: one bounded line naming the client build behind a local delivery death (SCA-7923)."""

import logging
from types import SimpleNamespace

import pytest

from utils.stt.live_recovery import log_local_delivery_death, note_session_local_exclusion

_LOGGER = 'utils.stt.live_recovery'


def _receiver(platform='ios', app_version='1.0.603+1683', codec='opus_fs320'):
    host = SimpleNamespace(
        client_device_context=SimpleNamespace(platform=platform, app_version=app_version),
        request=SimpleNamespace(codec=codec),
    )
    return SimpleNamespace(host=host, stt_socket=SimpleNamespace(routing_target=None))


def _lines(caplog):
    return [r.getMessage() for r in caplog.records if r.getMessage().startswith('live_stt_local_delivery_death')]


@pytest.mark.parametrize('reason', ['send_queue_full', 'replay_send_stalled', 'delivery_expired'])
def test_local_delivery_death_logs_platform_build_and_codec(caplog, reason):
    with caplog.at_level(logging.WARNING, logger=_LOGGER):
        note_session_local_exclusion(_receiver(), 'soniox', reason)
    assert _lines(caplog) == [
        f'live_stt_local_delivery_death provider=soniox reason={reason} platform=ios app_build=1683 codec=opus_fs320'
    ]


@pytest.mark.parametrize('reason', ['connection_lost', 'replay_ring_overflow', 'provider_5xx'])
def test_other_deaths_do_not_log(caplog, reason):
    with caplog.at_level(logging.WARNING, logger=_LOGGER):
        note_session_local_exclusion(_receiver(), 'soniox', reason)
    assert _lines(caplog) == []


def test_no_dead_provider_does_not_log(caplog):
    with caplog.at_level(logging.WARNING, logger=_LOGGER):
        note_session_local_exclusion(_receiver(), None, 'send_queue_full')
    assert _lines(caplog) == []


def test_unbounded_values_fold_and_no_identifiers_leak(caplog):
    receiver = _receiver(platform='uid=secret', app_version='evil uid=secret build', codec='uid=secret')
    with caplog.at_level(logging.WARNING, logger=_LOGGER):
        log_local_delivery_death(receiver, 'uid=secret', 'send_queue_full')
    (line,) = _lines(caplog)
    assert 'secret' not in line
    assert line == (
        'live_stt_local_delivery_death provider=unknown reason=send_queue_full platform=unknown '
        'app_build=unknown codec=other'
    )


def test_missing_device_context_logs_unknown(caplog):
    receiver = SimpleNamespace(host=SimpleNamespace(), stt_socket=None)
    with caplog.at_level(logging.WARNING, logger=_LOGGER):
        log_local_delivery_death(receiver, 'soniox', 'send_queue_full')
    (line,) = _lines(caplog)
    assert 'platform=unknown app_build=unknown codec=other' in line


def test_log_never_raises(caplog):
    class Exploding:
        def __getattr__(self, name):
            raise RuntimeError('boom')

    with caplog.at_level(logging.WARNING, logger=_LOGGER):
        log_local_delivery_death(Exploding(), 'soniox', 'send_queue_full')
    assert any('local delivery death log failed' in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize('codec', ['lc3', 'opus', 'pcm16'])
def test_normalized_runtime_codecs_are_named(caplog, codec):
    with caplog.at_level(logging.WARNING, logger=_LOGGER):
        log_local_delivery_death(_receiver(codec=codec), 'soniox', 'send_queue_full')
    (line,) = _lines(caplog)
    assert line.endswith(f'codec={codec}')
