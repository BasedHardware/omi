from types import SimpleNamespace

from routers.listen.realtime_demand import RealtimeDemandTracker
from utils.observability import background_transport as telemetry


def test_batch_background_exposure_and_close_use_reported_state():
    now = 5.0
    tracker = RealtimeDemandTracker(clock=lambda: now)
    tracker.observe({'foreground': False, 'transcript_visible': False})
    now = 16.0
    tracker.observe({'foreground': True, 'transcript_visible': True})
    now = 20.0
    tracker.observe({'foreground': False, 'transcript_visible': False})
    now = 31.0

    host = SimpleNamespace(
        request=SimpleNamespace(source='omi'),
        client_device_context=SimpleNamespace(platform='ios'),
        state=SimpleNamespace(realtime_demand=tracker, ws_close_code=1006),
        server_batch_only=True,
    )
    seconds = telemetry._CONNECTED.labels('ios', 'server_batch_only')._value
    abnormal = telemetry._SERVER_CLOSES.labels('ios', 'abnormal')._value
    before_seconds, before_closes = seconds.get(), abnormal.get()
    telemetry.record_teardown(host, ended_at=27.0)
    assert seconds.get() - before_seconds == 18
    assert abnormal.get() - before_closes == 1
    host.receiver = SimpleNamespace(watched_stream=SimpleNamespace(ever_opened=True))
    telemetry.record_teardown(host, ended_at=27.0)
    assert seconds.get() - before_seconds == 18
    host.receiver = SimpleNamespace(watched_stream=SimpleNamespace(ever_opened=False))
    telemetry.record_teardown(host, ended_at=27.0)
    assert seconds.get() - before_seconds == 36


def test_client_reports_are_bounded_and_paced(monkeypatch):
    host = SimpleNamespace(
        request=SimpleNamespace(source='omi'), client_device_context=SimpleNamespace(platform='android')
    )
    receiver = SimpleNamespace(host=host)
    monkeypatch.setattr(telemetry.time, 'monotonic', lambda: 100.0)
    disconnected = telemetry._EXPOSURE.labels('android', 'disconnected')._value
    before = disconnected.get()
    telemetry.observe_client_report(receiver, {'connected_ms': 10, 'disconnected_ms': 999_999_999})
    telemetry.observe_client_report(receiver, {'connected_ms': 10, 'disconnected_ms': 2000, 'gap_ms': 3000})
    telemetry.observe_client_report(receiver, {'connected_ms': 10, 'disconnected_ms': 2000, 'gap_ms': 3000})
    assert disconnected.get() - before == 2
