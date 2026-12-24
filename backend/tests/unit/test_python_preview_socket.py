from types import SimpleNamespace
from unittest.mock import Mock, AsyncMock

import pytest

from config.batch_live_preview import capture_snapshot
from database.python_preview_socket import use_socket
from routers.listen import local_preview, receiver
from routers.listen.runtime import ListenSessionRuntime
from tests.unit.test_local_preview_lane import make_host, make_receiver

VALID = {'environment': 'prod', 'cohort': 'uid:batch-owner'}
PYTHON = {'batch_engine': 'python', 'batch_engine_epoch': 1}


@pytest.mark.parametrize(
    'policy,owner,selected',
    [
        (None, PYTHON, False),
        ({**VALID, 'environment': 'dev'}, PYTHON, False),
        ({**VALID, 'cohort': 'uid:other'}, PYTHON, False),
        ({**VALID, 'cohort': 'pct:0'}, PYTHON, False),
        ({**VALID, 'cohort': 'pct:100'}, PYTHON, True),
        ({**VALID, 'cohort': 'pct:101'}, PYTHON, False),
        (VALID, PYTHON, True),
        (VALID, {}, False),
        (VALID, {'batch_engine': 'python'}, False),
        (VALID, {**PYTHON, 'go_batch_external': True}, False),
        (VALID, {**PYTHON, 'go_batch_handback_cursor': 1}, False),
        *[(VALID, {**PYTHON, 'batch_engine': pin}, False) for pin in ('go', 'to_go', 'to_python')],
    ],
)
def test_route(monkeypatch, policy, owner, selected):
    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    client = Mock()
    read = client.collection.return_value.document.return_value.get
    read.return_value.to_dict.side_effect = [policy, owner]
    assert use_socket('batch-owner', firestore_client=client) is selected
    assert read.call_count == 1 + int(policy == VALID or (policy or {}).get('cohort') == 'pct:100')


def test_failed_flag_read_keeps_previous_route(monkeypatch):
    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    client = Mock()
    client.collection.side_effect = TimeoutError()
    assert not use_socket('batch-owner', firestore_client=client)


@pytest.mark.asyncio
@pytest.mark.parametrize('selected', [True, False])
async def test_grant_and_renewal(monkeypatch, selected):
    monkeypatch.setattr(receiver, 'server_batch_suppresses_live', lambda _: True)
    monkeypatch.setattr(receiver, 'resolve_ondemand_config', lambda: SimpleNamespace(gate_enabled=False))
    monkeypatch.setattr(local_preview, 'local_preview_batch_owned', lambda _: True)
    host = make_host(batch_record_capture=capture_snapshot({'external_data': {'listen_python_socket': selected}}))
    host.persistence = SimpleNamespace(call=AsyncMock(return_value=selected))
    host.asend_event = AsyncMock()
    host.refresh_mobile_batch_admission = lambda: ListenSessionRuntime.refresh_mobile_batch_admission(host)
    fake = make_receiver(host)
    host.receiver = fake
    host.state.realtime_demand.observe = lambda payload: True
    assert await receiver.ListenReceiver._initialize_stt(fake)
    assert host.server_batch_only and fake.cloud_live_suppressed
    expected = not selected
    ready = ListenSessionRuntime._ready_event(host).to_json()
    assert ready['mobile_standard_batch'] is expected
    assert bool(ready.get('local_preview')) is expected
    host.persistence.call.return_value = not selected
    await receiver.ListenReceiver._handle_text(fake, '{"type":"client_state","mobile_batch_capability_v1":true}')
    event = host.asend_event.call_args.args[0].to_json()
    assert event['mobile_standard_batch'] is expected
    assert bool(event.get('local_preview')) is expected
    assert host.persistence.call.await_count == 0
