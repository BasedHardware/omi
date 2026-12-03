"""Experiment ``one_capture_transport_v2``: one transport per listen session.

Off (the default) the phone-file grant ignores how the session is transcribed: a session the server
recognises live is granted like any other, and the renewal carries no session mode. On, only a session
the server transcribes in batch gets the grant; a live session is refused with ``live_session``, keeps its
ordinary provider stream and gets no grant on renewal; and every renewal carries ``server_batch_only``.
"""

from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from config import reliability_experiments
from routers.listen import local_preview as local_preview_module
from routers.listen import receiver as receiver_module
from routers.listen import runtime as runtime_module
from routers.listen.contracts import ListenRequest
from routers.listen.local_preview import REASONS, admit_local_preview, local_preview_reason
from routers.listen.receiver import ListenReceiver
from routers.listen.runtime import ListenSessionRuntime
from utils.metrics import OMI_LISTEN_LOCAL_PREVIEW_SESSIONS_TOTAL

EXPERIMENT = 'one_capture_transport_v2'
RENEWAL = '{"type":"client_state","mobile_batch_capability_v1":true}'


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    monkeypatch.delenv('LOCAL_PREVIEW_BATCH_ENABLED', raising=False)
    monkeypatch.delenv('CLOUD_LIVE_STT_MODE', raising=False)
    monkeypatch.delenv(reliability_experiments.ENV, raising=False)
    monkeypatch.setenv('MOBILE_STANDARD_BATCH_ENABLED', 'false')
    monkeypatch.setattr(local_preview_module, 'local_preview_batch_owned', lambda uid: True)


def switch(monkeypatch, on):
    if on:
        monkeypatch.setenv(reliability_experiments.ENV, EXPERIMENT)


def counter(outcome):
    return sum(
        sample.value
        for family in OMI_LISTEN_LOCAL_PREVIEW_SESSIONS_TOTAL.collect()
        for sample in family.samples
        if sample.name.endswith('_total') and sample.labels.get('outcome') == outcome
    )


def make_host(**overrides):
    request = ListenRequest(websocket=None, uid='owner', local_preview=True, source='omi', sample_rate=16000)
    values = dict(
        request=request,
        use_custom_stt=False,
        is_multi_channel=False,
        private_cloud_sync_enabled=True,
        client_device_context=SimpleNamespace(platform='ios'),
    )
    values.update(overrides)
    return SimpleNamespace(**values)


def make_receiver(host):
    host.state = SimpleNamespace(realtime_demand=SimpleNamespace(totals=dict, observe=lambda payload: True))
    host.task_supervisor = SimpleNamespace(create_lifetime_task=Mock())
    host.persistence = SimpleNamespace(call=AsyncMock(side_effect=AssertionError('inventory read')))
    host.asend_event = AsyncMock()
    host.refresh_mobile_batch_admission = lambda: ListenSessionRuntime.refresh_mobile_batch_admission(host)
    fake = SimpleNamespace(host=host, cloud_live_suppressed=False, _telemetry_platform=lambda: 'ios')
    host.receiver = fake
    return fake


def provider_seam(monkeypatch, fake):
    """Let ``_initialize_stt`` run on to the receiver's own provider open, and record that open."""
    monkeypatch.setattr(receiver_module, 'attach_live_demand', lambda receiver: None)
    monkeypatch.setattr(receiver_module, 'managed_chain_enabled', lambda host: True)
    monkeypatch.setattr(receiver_module, 'record_live_connection', Mock())
    fake.recovery = None
    fake._build_stt_callbacks = lambda: ('parakeet callback', 'modulate callback', None)
    fake._create_stt_socket = AsyncMock(return_value='provider stream')
    fake._wrap_legacy_stt_socket = lambda raw, epoch: raw
    fake._record_selected_epoch = Mock()
    fake._serving_provider = lambda: 'soniox'
    fake._monitor_stt_death = Mock(return_value=None)
    fake.host.spawn = Mock()


def test_the_experiment_is_registered_and_the_outcome_is_a_metric_label():
    assert EXPERIMENT in reliability_experiments.EXPERIMENTS
    assert reliability_experiments.ONE_CAPTURE_TRANSPORT_FLAG_KEY == EXPERIMENT
    assert 'live_session' in REASONS


@pytest.mark.parametrize('batch_only', [True, False, None])
def test_off_the_grant_ignores_the_session_mode(batch_only):
    host = make_host() if batch_only is None else make_host(server_batch_only=batch_only)
    assert local_preview_reason(host) == 'admitted'


@pytest.mark.parametrize(
    ('batch_only', 'reason'), [(True, 'admitted'), (False, 'live_session'), (None, 'live_session')]
)
def test_on_only_a_batch_session_is_granted(monkeypatch, batch_only, reason):
    switch(monkeypatch, True)
    host = make_host() if batch_only is None else make_host(server_batch_only=batch_only)
    assert local_preview_reason(host) == reason


def test_on_a_session_that_did_not_ask_reads_the_session_mode_never(monkeypatch):
    switch(monkeypatch, True)
    host = make_host(server_batch_only=False)
    host.request = replace(host.request, local_preview=False)
    assert local_preview_reason(host) == 'not_requested'


def test_on_earlier_refusals_keep_their_own_outcome(monkeypatch):
    switch(monkeypatch, True)
    assert local_preview_reason(make_host(server_batch_only=False, private_cloud_sync_enabled=False)) == (
        'private_sync_off'
    )
    assert local_preview_reason(make_host(server_batch_only=False, use_custom_stt=True)) == 'custom_stt'


def test_on_a_live_session_is_counted_and_pinned_as_refused(monkeypatch):
    switch(monkeypatch, True)
    host = make_host(server_batch_only=False)
    before = counter('live_session')
    assert admit_local_preview(host) is False
    assert host.local_preview_batch is False
    assert counter('live_session') == before + 1
    # Pinned for the session: a later change of mode or switch cannot grant it.
    host.server_batch_only = True
    monkeypatch.delenv(reliability_experiments.ENV)
    assert admit_local_preview(host) is False


@pytest.mark.parametrize('on', [False, True])
@pytest.mark.asyncio
async def test_a_live_session_start_and_renewal(monkeypatch, on):
    """The whole start as the receiver runs it: admission, the grant on renewal and the renewal's fields."""
    switch(monkeypatch, on)
    monkeypatch.setattr(receiver_module, 'server_batch_suppresses_live', lambda host: False)
    monkeypatch.setattr(receiver_module, 'capture_batch_preview', Mock())
    monkeypatch.setattr(receiver_module, 'resolve_ondemand_config', lambda: SimpleNamespace(gate_enabled=False))
    monkeypatch.setattr(receiver_module, 'resolve_cloud_live_stt_mode', lambda: 'stream')
    fake = make_receiver(make_host())
    host = fake.host
    provider_seam(monkeypatch, fake)

    assert await ListenReceiver._initialize_stt(fake)
    if on:
        # Not deferred: the receiver opened its ordinary provider stream at start, once.
        fake._create_stt_socket.assert_awaited_once()
        assert fake._create_stt_socket.await_args.args == ('parakeet callback', 16000)
        assert fake.stt_socket == 'provider stream'
        assert fake.cloud_live_suppressed is False
        assert fake.cap_paused is False
    else:
        # Deferred behind the grant: no provider stream until audio reaches the socket.
        fake._create_stt_socket.assert_not_awaited()
        assert fake.cloud_live_suppressed is True
        assert fake._cloud_live_deferred_by == 'local_preview'

    assert host.server_batch_only is False
    assert host.local_preview_batch is (not on)

    await ListenReceiver._handle_text(fake, RENEWAL)
    payload = host.asend_event.call_args.args[0].to_json()
    assert payload['status'] == 'mobile_batch_admission'
    assert payload['mobile_standard_batch'] is (not on)
    assert payload.get('local_preview') is (None if on else True)
    # On, the renewal says the socket's audio is recognised live; off, it says nothing about the mode.
    assert payload.get('server_batch_only') is (False if on else None)
    assert ('server_batch_only' in payload) is on
    host.persistence.call.assert_not_awaited()


@pytest.mark.parametrize('on', [False, True])
@pytest.mark.asyncio
async def test_a_batch_session_keeps_its_grant_and_the_renewal_names_the_mode_only_when_on(monkeypatch, on):
    switch(monkeypatch, on)
    monkeypatch.setattr(receiver_module, 'server_batch_suppresses_live', lambda host: True)
    monkeypatch.setattr(receiver_module, 'capture_batch_preview', Mock(side_effect=AssertionError('provider selected')))
    monkeypatch.setattr(receiver_module, 'attach_live_demand', Mock(side_effect=AssertionError('demand attached')))
    monkeypatch.setattr(receiver_module, 'resolve_ondemand_config', lambda: SimpleNamespace(gate_enabled=False))
    fake = make_receiver(make_host())
    host = fake.host

    assert await ListenReceiver._initialize_stt(fake)
    assert host.server_batch_only is True
    assert host.local_preview_batch is True
    await host.refresh_mobile_batch_admission()
    ready = ListenSessionRuntime._ready_event(host).to_json()
    assert ready['server_batch_only'] is True and ready['mobile_standard_batch'] is True

    await ListenReceiver._handle_text(fake, RENEWAL)
    payload = host.asend_event.call_args.args[0].to_json()
    assert payload['mobile_standard_batch'] is True and payload['local_preview'] is True
    assert payload.get('server_batch_only') is (True if on else None)


@pytest.mark.asyncio
async def test_the_rule_is_learned_before_admission_for_a_session_that_asks(monkeypatch):
    events = []

    async def warm(uid):
        events.append(('learn', uid))

    read_rule = reliability_experiments.enabled

    def enabled(name, uid=None):
        if name == EXPERIMENT:
            events.append(('read', uid))
        return read_rule(name, uid)

    admit = receiver_module.admit_local_preview

    def admission(host):
        events.append(('admit', host.request.uid))
        return admit(host)

    monkeypatch.setattr(local_preview_module.reliability_experiments, 'warm', warm)
    monkeypatch.setattr(local_preview_module.reliability_experiments, 'enabled', enabled)
    monkeypatch.setattr(receiver_module, 'admit_local_preview', admission)
    monkeypatch.setattr(receiver_module, 'server_batch_suppresses_live', lambda host: True)
    monkeypatch.setattr(receiver_module, 'resolve_ondemand_config', lambda: SimpleNamespace(gate_enabled=False))
    asking = make_receiver(make_host())
    assert await ListenReceiver._initialize_stt(asking)
    # Learned first, then admission, and admission is where the rule is read.
    assert events == [('learn', 'owner'), ('admit', 'owner'), ('read', 'owner')]

    events.clear()
    silent = make_receiver(make_host())
    silent.host.request = replace(silent.host.request, local_preview=False)
    assert await ListenReceiver._initialize_stt(silent)
    # A session that does not ask is neither learned for nor read for.
    assert events == [('admit', 'owner')]


@pytest.mark.asyncio
@pytest.mark.parametrize('on', [False, True])
async def test_standard_grant_follows_mode_before_reusing_cached_inventory(monkeypatch, on):
    host = make_host(server_batch_only=True)
    host.request = replace(host.request, local_preview=False)
    fake = make_receiver(host)
    monkeypatch.setattr(receiver_module, 'resolve_ondemand_config', lambda: SimpleNamespace(gate_enabled=False))
    monkeypatch.setattr(runtime_module, 'mobile_standard_batch_enabled', lambda uid: True)
    host.persistence.call = AsyncMock(side_effect=[True, [], 0, False] * 2)
    # Start cold: the per-account answer is unavailable until warm finishes.
    warmed = set()

    async def warm(uid, key):
        assert key == EXPERIMENT
        warmed.add(uid)

    monkeypatch.setattr(reliability_experiments, 'warm', warm)
    monkeypatch.setattr(reliability_experiments, 'enabled', lambda key, uid: on and uid in warmed)

    async def renew(batch_only, expected):
        host.server_batch_only = batch_only
        await ListenReceiver._handle_text(fake, RENEWAL)
        payload = host.asend_event.call_args.args[0].to_json()
        assert payload['mobile_standard_batch'] is expected
        assert payload.get('server_batch_only') is (batch_only if on else None)

    await renew(False, not on)
    if on:
        host.persistence.call.assert_not_awaited()
    await renew(True, True)
    await renew(False, not on)
    await renew(True, True)
    assert warmed == {'owner'}
