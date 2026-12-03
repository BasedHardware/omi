"""A phone listen session that sends no audio: what the server tells it at start and on renewal.

Reliability experiment ``one_capture_transport_v2``. A phone asks for the on-phone preview and then sends
nothing on the socket (its audio travels as uploaded files). The real app answers through the real
socket:

- a session the server transcribes in batch is told so and keeps the phone-file grant, experiment on or off;
- a session the server recognises live is, with the experiment on, refused the grant and told on every
  renewal that its audio is recognised live; off, it is granted as today and the renewal names no mode.
"""

import json

import pytest

from fakes.firestore import get_mock_firestore
from fakes.listen_pusher_wire import ScriptedPusherPeer, install_fake_firestore_transactions
from fakes.stt import install_streaming_stt_fake
from listen_test_helpers import is_conversation_session_event, is_ready_event, receive_until, seed_listen_user
from test_desktop_batch_only import remote  # noqa: F401  (fixture)

RENEWAL = json.dumps({'type': 'client_state', 'foreground': False, 'mobile_batch_capability_v1': True})


def _is_renewal(payload):
    return isinstance(payload, dict) and payload.get('status') == 'mobile_batch_admission'


@pytest.mark.parametrize('experiment', [False, True])
@pytest.mark.parametrize('batch_session', [True, False])
def test_silent_phone_session_start_and_renewal(client, test_uid, monkeypatch, remote, batch_session, experiment):
    import routers.listen.runtime as runtime
    import utils.pusher as pusher_client
    from config import reliability_experiments
    from config.server_batch import owned
    from tests.unit.test_audio_durable_outbox import Blob

    async def finalization(*args):
        return None

    peer = ScriptedPusherPeer(finalization).start()
    try:
        connect = pusher_client.websockets.connect
        target = peer.api_url.replace('http://', 'ws://') + '/'

        def loopback_connect(uri, *args, **kwargs):
            if str(uri).startswith(target):
                kwargs['close_timeout'] = 0.01
            return connect(uri, *args, **kwargs)

        monkeypatch.setattr(pusher_client.websockets, 'connect', loopback_connect)
        monkeypatch.setattr(Blob, 'exists', lambda self: self.data is not None, raising=False)
        install_fake_firestore_transactions(monkeypatch, get_mock_firestore())
        monkeypatch.setenv('SERVER_BATCH_ONLY_ENABLED', 'true')
        monkeypatch.setenv('HOSTED_PUSHER_API_URL', peer.api_url)
        monkeypatch.setenv('BATCH_PIPELINE_ENABLED', 'true')
        monkeypatch.setenv('BATCH_PIPELINE_PERCENT', '100')
        monkeypatch.setenv('BATCH_PIPELINE_LIVE_ADMISSION_ENABLED', 'false')
        # The platform ramp is what makes this phone session batch or live here; any other reason the
        # server recognises a session live (language, profile, capture ownership) reaches the same rule.
        monkeypatch.setenv('SERVER_BATCH_ONLY_MOBILE_PERCENT', '100' if batch_session else '0')
        monkeypatch.setenv('SERVER_BATCH_ONLY_AUTO_LANGUAGE_PERCENT', '0')
        monkeypatch.setenv('MOBILE_STANDARD_BATCH_ENABLED', 'false')
        if experiment:
            monkeypatch.setenv(reliability_experiments.ENV, 'one_capture_transport_v2')
        else:
            monkeypatch.delenv(reliability_experiments.ENV, raising=False)
        monkeypatch.setattr(runtime, 'PUSHER_ENABLED', True)
        monkeypatch.setattr(pusher_client, 'PusherAPI', peer.api_url)
        breaker = pusher_client.get_circuit_breaker()
        breaker._state = pusher_client.CircuitState.CLOSED
        breaker._failures.clear()
        breaker._probe_in_progress = False
        seed_listen_user(test_uid, uses_custom_stt=False, single_language_mode=True)
        user = get_mock_firestore().collection('users').document(test_uid)
        user.update({'private_cloud_sync_enabled': True, 'data_protection_level': 'standard'})
        sockets = install_streaming_stt_fake(monkeypatch)

        # No audio is sent, so the codec is not under test: pcm8 needs no native decoder on the runner.
        with client.websocket_connect(
            '/v4/listen?language=en&sample_rate=8000&codec=pcm8&source=omi&local_preview=enabled',
            headers={'Authorization': 'Bearer dev-token', 'X-App-Platform': 'ios'},
        ) as websocket:
            session = receive_until(websocket, is_conversation_session_event)
            ready = receive_until(websocket, is_ready_event)
            websocket.send_text(RENEWAL)
            renewal = receive_until(websocket, _is_renewal)

        granted = batch_session or not experiment
        assert ready.get('mobile_standard_batch', False) is granted
        assert ready.get('local_preview') is (True if granted else None)
        assert ready.get('server_batch_only') is (True if batch_session else None)
        assert renewal['mobile_standard_batch'] is granted
        assert renewal.get('local_preview') is (True if granted else None)
        if experiment:
            assert renewal['server_batch_only'] is batch_session
        else:
            assert 'server_batch_only' not in renewal
        # A live session the experiment refused opens its ordinary provider stream at once, and names it.
        if experiment and not batch_session:
            assert ready.get('provider')
            assert sockets
        else:
            assert 'provider' not in ready
            assert not sockets, 'a session holding the grant defers its provider stream until audio arrives'

        # No audio was sent: no relay frame left the server, and the recording row holds nothing. A batch
        # session's empty row is removed when the socket closes, so it never becomes a batch unit.
        assert not peer.frames_of_type(101)
        row = user.collection('conversations').document(session['conversation_id']).get().to_dict()
        if batch_session:
            assert row is None or (owned(row) and not row.get('has_content'))
        else:
            assert row is not None and not owned(row)
            assert not row.get('has_content')
    finally:
        peer.close()
