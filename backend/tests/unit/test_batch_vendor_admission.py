from concurrent.futures import ThreadPoolExecutor

import fakeredis
import pytest

from utils.batch_pipeline import route_selection, vendor_admission as gate, vendor_health as vh


@pytest.fixture
def fleet(monkeypatch):
    monkeypatch.setenv('BATCH_VENDOR_HEALTH_THRESHOLDS', '{"admission_epoch":"v1"}')
    client = fakeredis.FakeRedis()
    now = client.time()[0]
    for service in gate.MAXIMUM:
        client.hset(
            gate.policy_key(service),
            mapping=dict(
                epoch='v1',
                slots=20,
                finish=int(service == 'soniox'),
                micros_per_hour=3600000,
                daily_micros=100000000,
                until=now + 90,
                direction=0,
            ),
        )
    health = vh.VendorHealthService(shared=vh.RedisStore(client), enabled=lambda: True, background=False)
    monkeypatch.setattr(route_selection, 'serving_health', lambda: health)
    return health


def test_parallel_fleet_hour_and_shared_day(fleet):
    store = fleet.shared

    def send(i):
        return store.reserve('soniox' if i % 2 else 'modulate', 1000, 0, None, None, token=str(i))

    with ThreadPoolExecutor(8) as pool:
        assert list(pool.map(send, range(12))).count(vh.RESERVED) == 4
    assert store.reserve('modulate', 166.667, 0, None, None, token='over') == vh.DAY_CAP
    assert store.reserve('modulate', 166.666, 0, None, None, token='under') == vh.RESERVED
    ledger = gate.PREFIX + 'ledger'
    assert int(store.client.hget(ledger, 'daily')) == 4166666
    store.client.hset(ledger, 'daily', 99999999)
    store.client.hset(ledger, 'hourly', 0)
    assert store.reserve('soniox', 1, 0, None, None, token='next') == vh.DAY_CAP


def test_audio_caps_epoch_and_stale(fleet, monkeypatch):
    store = fleet.shared
    assert store.reserve('soniox', 2, 0, 1, None, token='day') == vh.DAY_CAP
    assert store.reserve('soniox', 2, 0, None, 1, token='month') == vh.MONTH_CAP
    monkeypatch.setenv('BATCH_VENDOR_HEALTH_THRESHOLDS', '{"admission_epoch":"other"}')
    assert store.reserve('soniox', 1, 0, None, None, token='other') == vh.DAY_CAP
    assert fleet.acquire_slot('soniox', 'late') is None
    monkeypatch.setenv('BATCH_VENDOR_HEALTH_THRESHOLDS', '{"admission_epoch":"v1"}')
    store.client.hset(gate.policy_key('soniox'), 'until', 0)
    assert store.reserve('soniox', 1, 0, None, None, token='old') == vh.DAY_CAP
    assert not store.client.exists(gate.PREFIX + 'ledger')


def test_ticket_is_bound_and_single_use_even_after_timeout(fleet):
    store = fleet.shared
    with gate.attempt('intent'):
        assert store.reserve('modulate', 3, 0, None, None, token='intent') == vh.RESERVED
        with pytest.raises(RuntimeError):
            gate.before_post('soniox', 3)
        with pytest.raises(RuntimeError):
            gate.before_post('modulate', 4)
        gate.before_post('modulate', 3)
        with pytest.raises(RuntimeError):
            gate.before_post('modulate', 3)
        assert store.reserve('modulate', 3, 0, None, None, token='intent') == vh.DAY_CAP
    assert int(store.client.hget(gate.PREFIX + 'ledger', 'daily')) == 3000


def test_missing_ledger_totals_rebuild_and_expired_ticket_refuses(fleet):
    store = fleet.shared
    client = store.client
    ledger = gate.PREFIX + 'ledger'
    assert not client.exists(ledger)
    assert store.reserve('soniox', 3, 0, None, None, token='first') == vh.RESERVED
    client.hdel(ledger, 'hourly', 'daily')
    assert store.reserve('soniox', 2, 0, None, None, token='second') == vh.RESERVED
    assert list(map(int, client.hmget(ledger, 'hourly', 'daily'))) == [5000, 5000]
    client.expire(gate.ticket_key('soniox', 'first'), 0)
    with gate.attempt('first'), pytest.raises(gate.AdmissionRefused, match='unavailable') as refused:
        gate.before_post('soniox', 3)
    assert str(refused.value.__cause__) == 'vendor ticket unavailable'


def test_priority_renewal_and_funds(fleet):
    store = fleet.shared
    key = gate.policy_key('soniox')
    store.client.hset(key, 'slots', 4)
    for i in range(2):
        assert fleet.acquire_slot('soniox', str(i))
    assert fleet.acquire_slot('soniox', 'old') is None
    lease = fleet.acquire_slot('soniox', 'fresh', rank=1)
    assert lease and fleet.acquire_slot('soniox', 'fresh', rank=1, expected_lease=lease)
    assert fleet.acquire_slot('soniox', 'another', rank=1) is None
    assert fleet.acquire_slot('soniox', 'finish', rank=0)
    gate.feedback(store.client, 'soniox', pushback=True)
    gate.feedback(store.client, 'soniox', pushback=True)
    assert int(store.client.hget(key, 'slots')) == 2
    assert fleet.acquire_slot('soniox', 'finish', rank=0, adopt=True) is None
    gate.feedback(store.client, 'soniox', funds=True)
    assert store.reserve('soniox', 1, 0, None, None, token='funds') == vh.DAY_CAP


def test_controller(fleet):
    control = gate.Controller(8)
    assert control.tick(16, 20, pushback=True).slots == 4
    assert control.tick(16, 20, stopped=True).slots == 0
    assert control.tick(16, 2).slots == 2
    assert control.tick(10, 20).tick(7, 20).tick(10, 20).slots == 8
    assert control.tick(10, 20).tick(10, 20).tick(10, 20).slots == 9
    client = fleet.shared.client
    args = dict(
        sampled_at=client.time()[0],
        capture_rate=100,
        capture_hours=12,
        micros_per_capture_hour=100,
        micros_per_hour=22000,
        per_unit=0.05,
        floor=1,
        quota=100,
        spend_slots=4,
        reserve_finish=True,
        stopped=False,
    )
    assert gate.publish(client, 'soniox', **args)
    assert not gate.publish(client, 'soniox', **args)
    assert int(client.hget(gate.policy_key('soniox'), 'daily_micros')) == 1200
    assert int(client.hget(gate.policy_key('soniox'), 'slots')) == 4


def test_local_only_health_refuses_before_reserving(fleet, monkeypatch):
    monkeypatch.setattr(fleet, 'shared', None)
    monkeypatch.setattr(fleet, 'reserve', lambda *args, **kwargs: pytest.fail('local reservation'))
    monkeypatch.setattr(fleet, 'allows', lambda service: (True, None))
    with pytest.raises(gate.AdmissionRefused) as refused:
        gate.before_post('soniox', 1)
    assert str(refused.value.__cause__) == 'shared vendor admission unavailable'


def test_direct_retry_reserves_again_and_missing_duration_waits(fleet, monkeypatch):
    monkeypatch.setattr(fleet, 'allows', lambda service: (True, None))
    monkeypatch.setattr(vh, '_admitted', lambda service: True)
    gate.before_post('modulate', 1)
    gate.before_post('modulate', 1)
    with pytest.raises(RuntimeError):
        gate.before_post('modulate', 0)
    assert int(fleet.shared.client.hget(gate.PREFIX + 'ledger', 'daily')) == 2000


def test_mixed_sender_manifest_cannot_publish(fleet):
    from scripts.vendor_admission_tick import tick

    client = fleet.shared.client
    with pytest.raises(ValueError, match='epoch'):
        tick(client, {'verified_sender_epoch': 'old'})
    with pytest.raises(ValueError, match='incomplete'):
        tick(client, {'verified_sender_epoch': 'v1', 'providers': {}, 'workerd_paid_routes_disabled': True})


def test_two_slots_protect_finish_and_fresh(fleet):
    fleet.shared.client.hset(gate.policy_key('soniox'), 'slots', 2)
    assert fleet.acquire_slot('soniox', 'ordinary', rank=2) is None
    assert fleet.acquire_slot('soniox', 'fresh', rank=1)
    assert fleet.acquire_slot('soniox', 'finish', rank=0)


def test_ordinary_error_does_not_cut_slots(fleet):
    from utils.observability.reasons import VendorAttemptOutcome

    fleet.record_attempt('soniox', VendorAttemptOutcome.ERROR_5XX)
    assert int(fleet.shared.client.hget(gate.policy_key('soniox'), 'slots')) == 20


def test_go_sender_must_be_excluded(fleet):
    from scripts.vendor_admission_tick import tick

    with pytest.raises(ValueError, match='workerd'):
        tick(fleet.shared.client, {'verified_sender_epoch': 'v1'})


@pytest.mark.asyncio
@pytest.mark.parametrize('refused', [False, True])
async def test_soniox_create_retry_and_local_refusal(fleet, monkeypatch, refused):
    from unittest.mock import AsyncMock
    import httpx
    from tests.unit.test_soniox_batch import FILE, TRANSCRIPTION, TRANSCRIPT
    from utils.stt import soniox_batch

    monkeypatch.setenv('SONIOX_API_KEY', 'synthetic-only-key')
    monkeypatch.setenv('BATCH_PIPELINE_INDEPENDENT_LANGUAGE_RECOVERY_ENABLED', 'true')
    monkeypatch.setattr(fleet, 'allows', lambda service: (True, None))
    monkeypatch.setattr(vh, '_admitted', lambda service: True)
    assert fleet.shared.reserve('soniox', 5, 0, None, None, token='unit') == vh.RESERVED
    if refused:
        gate.feedback(fleet.shared.client, 'soniox', funds=True)
    creates = []

    async def handler(request):
        if request.method == 'DELETE':
            return httpx.Response(204)
        if request.url.path == '/v1/files':
            return httpx.Response(201, json={'id': FILE})
        if request.url.path.endswith('/transcript'):
            return httpx.Response(200, json=TRANSCRIPT)
        creates.append(request.method)
        if len(creates) == 1:
            return httpx.Response(429)
        return httpx.Response(201, json={'id': TRANSCRIPTION, 'status': 'completed'})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with gate.attempt('unit'):
            call = soniox_batch.transcribe_async(b'synthetic', 5, client=client, sleep=AsyncMock())
            if refused:
                with pytest.raises(soniox_batch.SonioxBatchError) as caught:
                    await call
                assert not caught.value.submitted and caught.value.kind == 'admission_refused'
                assert not creates
            else:
                await call
                assert creates == ['POST', 'POST']
                assert int(fleet.shared.client.hget(gate.PREFIX + 'ledger', 'daily')) == 10000


@pytest.mark.parametrize('stop', ['funds', 'slots', 'cap', None])
def test_language_probe_has_its_own_modulate_ticket(fleet, monkeypatch, stop):
    from unittest.mock import Mock
    from utils.stt import batch_language as lid

    monkeypatch.setenv('MODULATE_API_KEY', 'synthetic')
    monkeypatch.setattr(fleet, 'allows', lambda service: (True, None))
    monkeypatch.setattr(vh, '_admitted', lambda service: True)
    monkeypatch.setattr(lid, 'breaker_allows', lambda endpoint: True)
    monkeypatch.setattr(lid, 'probe_wav', lambda audio: (b'probe', 2.5))
    post, burn, failure = Mock(), Mock(), Mock()
    post.return_value.json.return_value = {'predicted_language_code': 'en', 'confidence': 0.99}
    monkeypatch.setattr(lid.httpx.Client, 'post', post)
    monkeypatch.setattr(lid, 'record_vendor_burn', burn)
    monkeypatch.setattr(lid, 'note_provider_failure', failure)
    client = fleet.shared.client
    assert fleet.shared.reserve('modulate', 5, 0, None, None, token='stt') == vh.RESERVED
    if stop == 'funds':
        gate.feedback(client, 'modulate', funds=True)
    elif stop == 'slots':
        client.hset(gate.policy_key('modulate'), 'slots', 0)
    elif stop == 'cap':
        client.hset(gate.policy_key('modulate'), 'daily_micros', 5000)
    outcomes = []
    with gate.attempt('stt'):
        lid.detect(b'audio', outcome_sink=outcomes)
    assert float(client.get(gate.ticket_key('modulate', 'stt'))) == 5
    assert int(client.hget(gate.PREFIX + 'ledger', 'daily')) == (5000 if stop else 7500)
    failure.assert_not_called()
    if stop:
        assert outcomes == ['skipped']
        post.assert_not_called()
        burn.assert_not_called()
    else:
        assert outcomes == ['accepted']
        post.assert_called_once()
        burn.assert_called_once_with(lid.ENDPOINT_LID, 'ok', 2.5)
