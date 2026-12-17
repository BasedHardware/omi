import asyncio
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from utils import product_telemetry as telemetry


@pytest.fixture(autouse=True)
def reset(monkeypatch):
    telemetry.set_product_telemetry_client_for_tests(None)
    for key in (*telemetry._CAPTURE_KEYS, 'POSTHOG_INTERNAL_UIDS', 'POSTHOG_TEST_UIDS', 'OMI_ENV_STAGE', 'ENVIRONMENT'):
        monkeypatch.delenv(key, raising=False)
    yield
    telemetry.set_product_telemetry_client_for_tests(None)


def test_defaults_privacy_and_roster(monkeypatch):
    fake = Mock()
    telemetry.set_product_telemetry_client_for_tests(fake)
    monkeypatch.setenv('POSTHOG_INTERNAL_UIDS', ' staff,other ')
    monkeypatch.setenv('POSTHOG_TEST_UIDS', 'tester')
    for uid in ('staff', 'tester', 'omi-release-probe', 'cfc_synthetic', 'external'):
        assert telemetry.emit_product_event(
            uid=uid,
            event='Example',
            properties={
                'uid': uid,
                'conversation_id': 'private',
                'query': 'private',
                'count': 2,
            },
        )
    props = [call.kwargs['properties'] for call in fake.capture.call_args_list]
    assert props[0] == {
        'count': 2,
        'internal': True,
        'source_platform': 'unknown',
        'test': False,
        'emitter': 'server',
        'environment': 'unknown',
    }
    assert all(p['test'] for p in props[1:4])
    assert 'internal' not in props[4]


@pytest.mark.parametrize('platform', sorted(telemetry.SOURCE_PLATFORMS))
def test_request_context_and_background_propagation(platform):
    from utils.executors import submit_with_context

    with ThreadPoolExecutor(max_workers=1) as executor:
        with telemetry.product_telemetry_context(
            headers={
                'x-app-platform': platform,
                'x-build-channel': 'testflight',
                'x-internal': 'true',
            }
        ):
            props = submit_with_context(executor, telemetry.server_event_properties, 'u', {}).result()
            assert props['source_platform'] == platform
            assert props['build_channel'] == 'testflight'
            assert 'internal' not in props
            assert props['test'] is False
            assert (
                telemetry.server_event_properties('u', {'source_platform': 'android'})['source_platform'] == 'android'
            )
        assert telemetry.server_event_properties('u', {})['source_platform'] == 'unknown'


def test_concurrent_requests_cannot_leak_context():
    async def request(platform):
        with telemetry.product_telemetry_context(headers={'x-app-platform': platform}):
            await asyncio.sleep(0)
            return telemetry.server_event_properties('u', {})['source_platform']

    async def run():
        return await asyncio.gather(request('ios'), request('web'))

    assert asyncio.run(run()) == ['ios', 'web']


def test_invalid_metadata_is_bounded():
    props = telemetry.server_event_properties(
        'u', {'app_platform': 'Darwin', 'build_channel': 'private@example.com', 'internal': 'true'}
    )
    assert props['source_platform'] == 'unknown'
    assert 'build_channel' not in props
    assert 'internal' not in props


def test_family_clients_are_lazy_and_constructed_once_under_concurrency(monkeypatch):
    factory = Mock(side_effect=lambda **kwargs: Mock(**kwargs))
    monkeypatch.setattr(telemetry.importlib, 'import_module', lambda _: SimpleNamespace(Posthog=factory))
    monkeypatch.setenv('POSTHOG_PRODUCT_CAPTURE_TOKEN', ' phc_product_capture ')
    monkeypatch.setenv('POSTHOG_PROJECT_API_KEY', 'disabled')
    monkeypatch.setenv('POSTHOG_EVENTS_API_KEY', 'phc_events')
    monkeypatch.setenv('POSTHOG_BILLING_API_KEY', 'phc_billing')
    factory.assert_not_called()
    events = ['Example', 'Billing Subscription Started', 'MCP Tool Use Succeeded'] * 12
    with ThreadPoolExecutor(max_workers=8) as executor:
        clients = list(executor.map(telemetry.get_server_posthog_client, events))
    assert len({id(client) for client in clients}) == 3
    assert factory.call_count == 3
    configuration = {call.kwargs['project_api_key']: call.kwargs for call in factory.call_args_list}
    assert configuration['phc_product_capture']['sync_mode'] is False
    assert configuration['phc_events']['sync_mode'] is False
    assert configuration['phc_billing']['sync_mode'] is True
    assert all(config['max_queue_size'] == 1000 for config in configuration.values())
    # Integration and extraction share the product family, not another SDK.
    assert telemetry.get_server_posthog_client('Integration Sync Succeeded') is clients[0]
    assert telemetry.get_server_posthog_client('Conversation Memories Extracted') is clients[0]
    assert factory.call_count == 3


@pytest.mark.parametrize('key', ['disabled', 'placeholder-phc_private', 'phx_personal'])
def test_invalid_keys_never_construct_sdk_or_leak(monkeypatch, caplog, key):
    monkeypatch.setenv('POSTHOG_PROJECT_API_KEY', key)
    monkeypatch.setattr(telemetry.importlib, 'import_module', lambda _: pytest.fail('invalid SDK construction'))
    assert not telemetry.emit_product_event(uid='u', event='Example', properties={})
    if key != 'disabled':
        assert key not in caplog.text


def test_disabled_product_capture_token_does_not_fall_back_to_project_key(monkeypatch):
    monkeypatch.setenv('POSTHOG_PRODUCT_CAPTURE_TOKEN', 'disabled')
    monkeypatch.setenv('POSTHOG_PROJECT_API_KEY', 'phc_project')
    monkeypatch.setattr(telemetry.importlib, 'import_module', lambda _: pytest.fail('invalid SDK construction'))
    assert not telemetry.emit_product_event(uid='u', event='Example', properties={})


def test_absent_product_capture_token_keeps_project_and_legacy_fallback_order(monkeypatch):
    assert telemetry._capture_project_key('Example') is None
    monkeypatch.setenv('POSTHOG_API_KEY', 'phc_legacy')
    assert telemetry._capture_project_key('Example') == 'phc_legacy'
    monkeypatch.setenv('POSTHOG_PROJECT_API_KEY', 'phc_project')
    assert telemetry._capture_project_key('Example') == 'phc_project'


def test_product_capture_token_wins_over_disabled_project_key(monkeypatch):
    factory = Mock(return_value=Mock())
    monkeypatch.setattr(telemetry.importlib, 'import_module', lambda _: SimpleNamespace(Posthog=factory))
    monkeypatch.setenv('POSTHOG_PRODUCT_CAPTURE_TOKEN', 'phc_product_capture')
    monkeypatch.setenv('POSTHOG_PROJECT_API_KEY', 'disabled')
    assert telemetry.emit_product_event(uid='u', event='Example', properties={})
    factory.assert_called_once()
    assert factory.call_args.kwargs['project_api_key'] == 'phc_product_capture'


@pytest.mark.parametrize(
    'configured,key',
    [
        ({'POSTHOG_CAPTURE_MARK_TOKEN': 'phc_mark'}, 'phc_mark'),
        ({'POSTHOG_CAPTURE_MARK_TOKEN': 'phc_mark', 'POSTHOG_PRODUCT_CAPTURE_TOKEN': 'phc_product'}, 'phc_mark'),
        ({'POSTHOG_PRODUCT_CAPTURE_TOKEN': 'phc_product'}, 'phc_product'),
        ({'POSTHOG_PROJECT_API_KEY': 'phc_project'}, 'phc_project'),
        ({'POSTHOG_CAPTURE_MARK_TOKEN': 'disabled', 'POSTHOG_PRODUCT_CAPTURE_TOKEN': 'phc_product'}, None),
        ({'POSTHOG_BILLING_API_KEY': 'phc_billing', 'POSTHOG_EVENTS_API_KEY': 'phc_mcp'}, None),
    ],
)
def test_capture_day_mark_admission_key(monkeypatch, configured, key):
    for name, value in configured.items():
        monkeypatch.setenv(name, value)
    assert telemetry._capture_project_key('Capture Day Marked') == key


def test_capture_mark_token_enables_only_the_mark_and_sends_synchronously(monkeypatch):
    sdk = Mock()
    factory = Mock(return_value=sdk)
    monkeypatch.setattr(telemetry.importlib, 'import_module', lambda _: SimpleNamespace(Posthog=factory))
    monkeypatch.setenv('POSTHOG_CAPTURE_MARK_TOKEN', 'phc_mark')
    for event in ('Example', 'Conversation Memories Extracted', 'MCP Daily Activity', 'Billing Subscription Started'):
        assert not telemetry.emit_product_event(uid='u', event=event, properties={})
    factory.assert_not_called()
    assert telemetry.emit_product_event(uid='u', event='Capture Day Marked', properties={})
    factory.assert_called_once()
    assert factory.call_args.kwargs['project_api_key'] == 'phc_mark'
    assert factory.call_args.kwargs['sync_mode'] is True
    assert sdk.capture.call_args.kwargs['event'] == 'Capture Day Marked'


@pytest.mark.parametrize(
    'configured,key',
    [
        ({'POSTHOG_EXPERIMENT_CAPTURE_TOKEN': 'phc_experiment'}, 'phc_experiment'),
        (
            {'POSTHOG_EXPERIMENT_CAPTURE_TOKEN': 'phc_experiment', 'POSTHOG_PRODUCT_CAPTURE_TOKEN': 'phc_product'},
            'phc_experiment',
        ),
        ({'POSTHOG_PRODUCT_CAPTURE_TOKEN': 'phc_product'}, 'phc_product'),
        ({'POSTHOG_EXPERIMENT_CAPTURE_TOKEN': 'disabled', 'POSTHOG_PRODUCT_CAPTURE_TOKEN': 'phc_product'}, None),
        ({'POSTHOG_PROJECT_API_KEY': 'disabled'}, None),
        ({'POSTHOG_CAPTURE_MARK_TOKEN': 'phc_mark', 'POSTHOG_BILLING_API_KEY': 'phc_billing'}, None),
    ],
)
@pytest.mark.parametrize(
    'event',
    [
        '$feature_flag_called',
        'First Week Silence Day Recorded',
        'First Week Recording Days',
        'Skip Day Silence Day Recorded',
        'Skip Day Recording Days',
    ],
)
def test_experiment_events_admission_key(monkeypatch, configured, key, event):
    for name, value in configured.items():
        monkeypatch.setenv(name, value)
    assert telemetry._capture_project_key(event) == key


def test_experiment_token_enables_only_the_experiment_events_and_sends_synchronously(monkeypatch):
    """The notifications job's token: its other events (Push Token Status) stay off."""
    sdk = Mock()
    factory = Mock(return_value=sdk)
    monkeypatch.setattr(telemetry.importlib, 'import_module', lambda _: SimpleNamespace(Posthog=factory))
    monkeypatch.setenv('POSTHOG_EXPERIMENT_CAPTURE_TOKEN', 'phc_experiment')
    monkeypatch.setenv('POSTHOG_PROJECT_API_KEY', 'disabled')
    for event in ('Push Token Status', 'Example', 'Capture Day Marked', 'MCP Daily Activity'):
        assert not telemetry.emit_product_event(uid='u', event=event, properties={})
    factory.assert_not_called()
    assert telemetry.emit_product_event(uid='u', event='$feature_flag_called', properties={'$feature_flag': 'x'})
    factory.assert_called_once()
    assert factory.call_args.kwargs['project_api_key'] == 'phc_experiment'
    assert factory.call_args.kwargs['sync_mode'] is True
    assert sdk.capture.call_args.kwargs['event'] == '$feature_flag_called'
    for _ in range(2):
        assert telemetry.emit_product_event(
            uid='u',
            event='$feature_flag_called',
            properties={'$feature_flag': 'wear-trial-morning-v1', '$insert_id': 'stable'},
        )
        assert sdk.capture.call_args.kwargs['uuid'] == 'stable'
    assert telemetry.emit_product_event(uid='u', event='Wear Morning Push Experiment Result', properties={})
    assert 'uuid' not in sdk.capture.call_args.kwargs
    sdk.capture.side_effect = RuntimeError('posthog down')
    assert not telemetry.emit_product_event(uid='u', event='First Week Silence Day Recorded', properties={})


def test_capture_failure_and_queue_rejection_are_not_success():
    fake = Mock()
    telemetry.set_product_telemetry_client_for_tests(fake)
    fake.capture.side_effect = RuntimeError('secret')
    assert not telemetry.emit_product_event(uid='u', event='Example', properties={})
    fake.capture.side_effect = None
    fake.capture.return_value = (False, {})
    assert not telemetry.emit_product_event(uid='u', event='Example', properties={})


def test_emitters_route_through_shared_capture():
    from utils import integration_telemetry

    fake = Mock()
    telemetry.set_product_telemetry_client_for_tests(fake)
    integration_telemetry.emit_posthog_event('u', 'Integration Sync Succeeded', {'app_platform': 'ios'})
    integration_telemetry.emit_posthog_event('u', 'Integration Auth Refresh Succeeded', {'source_platform': 'mcp'})
    assert fake.capture.call_args_list[0].kwargs['properties']['source_platform'] == 'ios'
    assert fake.capture.call_args_list[1].kwargs['properties']['source_platform'] == 'mcp'
    assert all(call.kwargs['properties']['emitter'] == 'server' for call in fake.capture.call_args_list)


def test_closed_experiment_names_survive_but_raw_identifiers_do_not():
    assert (
        telemetry.server_event_properties('u', {'experiment_id': 'EXP-001-day3-reengagement'})['experiment_id']
        == 'EXP-001-day3-reengagement'
    )
    assert 'experiment_id' not in telemetry.server_event_properties('u', {'experiment_id': 'private-uid'})


def test_disabled_project_with_valid_billing_key_enables_billing_only(monkeypatch):
    from utils import integration_telemetry

    sdk = Mock()
    factory = Mock(return_value=sdk)
    monkeypatch.setattr(telemetry.importlib, 'import_module', lambda _: SimpleNamespace(Posthog=factory))
    monkeypatch.setenv('POSTHOG_PROJECT_API_KEY', 'disabled')
    monkeypatch.setenv('POSTHOG_BILLING_API_KEY', 'phc_billing')
    # Construct billing first: its cached SDK must not enable any
    # other family, including the per-success MCP marker.
    assert telemetry.emit_product_event(uid='u', event='Billing Subscription Started', properties={})
    for event in (
        'Example',
        'Conversation Memories Extracted',
        'MCP Active',
        'MCP Tool Call',
        'MCP Tool Use Succeeded',
    ):
        assert not telemetry.emit_product_event(uid='u', event=event, properties={})
    integration_telemetry.emit_posthog_event('u', 'Integration Sync Succeeded', {})
    factory.assert_called_once()
    assert factory.call_args.kwargs['project_api_key'] == 'phc_billing'
    sdk.capture.assert_called_once()
    assert sdk.capture.call_args.kwargs['event'] == 'Billing Subscription Started'
    assert sdk.capture.call_args.kwargs['properties']['emitter'] == 'server'


@pytest.mark.parametrize(
    'configured,enabled',
    [
        ({'POSTHOG_EVENTS_API_KEY': 'phc_mcp'}, {'MCP Tool Use Succeeded'}),
        ({'POSTHOG_BILLING_API_KEY': 'phc_billing'}, {'Billing Subscription Started'}),
        ({'POSTHOG_PROJECT_API_KEY': 'phc_product'}, {'Example'}),
        ({'POSTHOG_API_KEY': 'phc_legacy'}, {'Example'}),
        ({'POSTHOG_PROJECT_API_KEY': 'disabled', 'POSTHOG_API_KEY': 'phc_legacy'}, set()),
        (
            {
                'POSTHOG_PROJECT_API_KEY': 'phc_product',
                'POSTHOG_BILLING_API_KEY': 'disabled',
                'POSTHOG_EVENTS_API_KEY': 'disabled',
            },
            {'Example'},
        ),
    ],
)
def test_family_enablement_never_falls_back_across_families(monkeypatch, configured, enabled):
    sdk = Mock()
    factory = Mock(return_value=sdk)
    monkeypatch.setattr(telemetry.importlib, 'import_module', lambda _: SimpleNamespace(Posthog=factory))
    for name, value in configured.items():
        monkeypatch.setenv(name, value)
    for event in ('Example', 'Billing Subscription Started', 'MCP Tool Use Succeeded'):
        assert telemetry.emit_product_event(uid='u', event=event, properties={}) is (event in enabled)
    assert {call.kwargs['event'] for call in sdk.capture.call_args_list} == enabled
    assert factory.call_count == bool(enabled)


def test_real_family_sdks_keep_keys_and_capture_independently_of_blocked_billing(monkeypatch):
    from threading import Event
    import posthog.client as sdk_module
    import posthog.consumer as consumer_module

    keys = {
        'Example': 'phc_product',
        'Billing Subscription Started': 'phc_billing',
        'MCP Tool Use Succeeded': 'phc_mcp',
    }
    for name, value in zip(
        ('POSTHOG_PROJECT_API_KEY', 'POSTHOG_BILLING_API_KEY', 'POSTHOG_EVENTS_API_KEY'), keys.values()
    ):
        monkeypatch.setenv(name, value)
    billing_started, release_billing = Event(), Event()
    delivered = {key: Event() for key in keys.values()}
    clients = []
    captures = []
    original_sdk = sdk_module.Client

    def factory(**kwargs):
        sdk = original_sdk(**kwargs)
        clients.append(sdk)
        return sdk

    def capture_transport(api_key, host, **kwargs):
        if api_key == 'phc_billing':
            billing_started.set()
            assert release_billing.wait(10)
        for message in kwargs['batch']:
            assert api_key == keys[message['event']]
            assert not any(key in repr(message) for key in keys.values())
            captures.append((message['event'], api_key))
        delivered[api_key].set()

    monkeypatch.setattr(telemetry.importlib, 'import_module', lambda _: SimpleNamespace(Posthog=factory))
    monkeypatch.setattr(sdk_module, 'batch_post', capture_transport)
    monkeypatch.setattr(consumer_module, 'batch_post', capture_transport)
    with ThreadPoolExecutor(max_workers=3) as executor:
        billing = executor.submit(
            telemetry.emit_product_event, uid='u', event='Billing Subscription Started', properties={}
        )
        try:
            assert billing_started.wait(10)
            for event in ('Example', 'MCP Tool Use Succeeded'):
                # Construction and capture both finish while billing's network
                # call is blocked. Native SDK consumers also deliver independently.
                assert executor.submit(telemetry.emit_product_event, uid='u', event=event, properties={}).result(5)
                assert delivered[keys[event]].wait(10)
            assert not billing.done()
        finally:
            release_billing.set()
        assert billing.result(5)
    for client in clients:
        if not client.sync_mode:
            client.shutdown()
    assert len(clients) == 3
    assert len(captures) == 3
    assert {client.api_key for client in clients} == set(keys.values())


def test_sdk_delivery_error_callback_reports_without_batch_content(caplog, monkeypatch):
    fallback = Mock()
    monkeypatch.setattr(telemetry, '_fallback', fallback)
    telemetry._capture_error(RuntimeError('private'), [{'content': 'secret-batch'}])
    fallback.assert_called_once()
    assert 'private' not in caplog.text
    assert 'secret-batch' not in caplog.text


@pytest.mark.parametrize('service', ['backend', ''])
def test_auto_monthly_server_events_use_the_experiment_client_only(monkeypatch, service):
    monkeypatch.setenv('K_SERVICE', service)
    monkeypatch.setenv('POSTHOG_EXPERIMENT_CAPTURE_TOKEN', 'phc_experiment')
    monkeypatch.setenv('POSTHOG_PROJECT_API_KEY', 'disabled')
    sdk = Mock()
    factory = Mock(return_value=sdk)
    monkeypatch.setattr(telemetry.importlib, 'import_module', lambda _: SimpleNamespace(Posthog=factory))
    for name in ('Assigned', 'Notice Sent', 'Paid', 'Declined', 'Skipped'):
        props = {'$insert_id': 'stable'} if name == 'Assigned' else {}
        event = f'Subscription Auto Monthly {name}'
        assert telemetry.emit_product_event(uid='a', event=event, properties=props)
        assert sdk.capture.call_args.kwargs.get('uuid') == props.get('$insert_id')
    assert factory.call_count == 1
    assert factory.call_args.kwargs['sync_mode'] is True
    assert factory.call_args.kwargs['project_api_key'] == 'phc_experiment'
    for unrelated in ('Subscription Auto Monthly Other', 'Push Token Status', 'Billing Subscription Started'):
        assert telemetry.get_server_posthog_client(unrelated) is None
    for silence in ('$feature_flag_called', 'Skip Day Recording Days', 'First Week Silence Day Recorded'):
        assert telemetry.get_server_posthog_client(silence) is (None if service else sdk)
    monkeypatch.setenv('POSTHOG_EXPERIMENT_CAPTURE_TOKEN', 'disabled')
    assert telemetry.get_server_posthog_client('Subscription Auto Monthly Paid') is None


def test_debug_named_events_are_capped_per_hour_and_day_but_product_and_billing_are_not():
    fake = Mock()
    telemetry.set_product_telemetry_client_for_tests(fake)
    hour = 3600.0 * 24 * 20_000  # a UTC midnight
    for _ in range(30):
        telemetry.emit_product_event(uid='u', event='Integration Sync Failed', properties={})
        telemetry.emit_product_event(uid='u', event='Integration Sync Succeeded', properties={})
        telemetry.emit_product_event(uid='u', event='Billing Subscription Churned', properties={})
    sent = [call.kwargs['event'] for call in fake.capture.call_args_list]
    assert sent.count('Integration Sync Failed') == telemetry.DEBUG_EVENT_HOURLY_CAP
    assert sent.count('Integration Sync Succeeded') == 30
    assert sent.count('Billing Subscription Churned') == 30

    telemetry.set_product_telemetry_client_for_tests(fake)
    allowed = [
        telemetry.debug_cap_reached('Listen Socket Error', now=hour + h * 3600) for h in range(10) for _ in range(30)
    ]
    assert allowed.count(False) == telemetry.DEBUG_EVENT_DAILY_CAP
    assert not telemetry.debug_cap_reached('Listen Socket Error', now=hour + 24 * 3600)
    assert not any(telemetry.debug_cap_reached('MCP Tool Call', now=hour) for _ in range(200))
    assert not telemetry.debug_cap_reached('Errored Thing', now=hour)


# SCA-5516: anonymous-priced server diagnostics.
_CONTRACT = __import__('pathlib').Path(__file__).resolve().parents[3] / 'contracts/analytics/posthog.json'
# #28870 restores full coverage for these conversion events; they keep person profiles.
_CONVERSION_EVENTS = frozenset(
    {
        'Subscription Auto Monthly Assigned',
        'Subscription Yearly Switch Failed',
        'Wear Morning Push Experiment Result',
        'wear_starter_email_experiment_delivered',
        'wear_starter_email_experiment_sent',
    }
)


@pytest.mark.parametrize('event', sorted(telemetry.PROPERTYLESS_SERVER_EVENTS))
def test_server_diagnostics_skip_person_processing(monkeypatch, event):
    monkeypatch.delenv(telemetry.PROPERTYLESS_EVENTS_ENV, raising=False)
    fake = Mock()
    telemetry.set_product_telemetry_client_for_tests(fake)
    assert telemetry.emit_product_event(uid='account', event=event, properties={'count': 1})
    call = fake.capture.call_args
    assert call.kwargs['distinct_id'] == 'account'
    assert call.kwargs['properties']['$process_person_profile'] is False
    assert call.kwargs['properties']['count'] == 1


@pytest.mark.parametrize(
    'event',
    sorted(
        _CONVERSION_EVENTS
        | telemetry.BILLING_EVENTS
        | telemetry.EXPERIMENT_EVENTS
        | telemetry.CAPTURE_MARK_EVENTS
        | {'Task Extracted', 'MCP Key Created'}
    ),
)
def test_person_events_keep_profiles(monkeypatch, event):
    monkeypatch.delenv(telemetry.PROPERTYLESS_EVENTS_ENV, raising=False)
    fake = Mock()
    telemetry.set_product_telemetry_client_for_tests(fake)
    telemetry.emit_product_event(uid='account', event=event, properties={})
    assert '$process_person_profile' not in fake.capture.call_args.kwargs['properties']


@pytest.mark.parametrize('value', ['false', '0', 'off'])
def test_propertyless_kill_switch_restores_identified_rows(monkeypatch, value):
    monkeypatch.setenv(telemetry.PROPERTYLESS_EVENTS_ENV, value)
    fake = Mock()
    telemetry.set_product_telemetry_client_for_tests(fake)
    telemetry.emit_product_event(uid='account', event='Diarization Completed', properties={})
    assert '$process_person_profile' not in fake.capture.call_args.kwargs['properties']


def test_propertyless_events_have_no_person_reader_and_no_protected_event():
    import json

    contract = json.loads(_CONTRACT.read_text())['events']
    protected = _CONVERSION_EVENTS | telemetry.BILLING_EVENTS | telemetry.EXPERIMENT_EVENTS
    protected |= telemetry.CAPTURE_MARK_EVENTS | telemetry.MCP_EVENTS
    assert not telemetry.PROPERTYLESS_SERVER_EVENTS & protected
    for event in telemetry.PROPERTYLESS_SERVER_EVENTS:
        entry = contract.get(event, {})
        # A reader may break an event down by person; adding one needs that reader's sign-off first.
        assert not entry.get('reader'), event
        assert entry.get('purpose') in (None, 'debug'), event


def test_propertyless_events_are_emitted_by_backend_source():
    import subprocess

    root = __import__('pathlib').Path(__file__).resolve().parents[2]
    for event in telemetry.PROPERTYLESS_SERVER_EVENTS:
        hits = subprocess.run(
            ['grep', '-rlF', '--include=*.py', event, 'utils', 'routers', 'services', 'database'],
            cwd=root,
            capture_output=True,
            text=True,
        ).stdout.split()
        assert [h for h in hits if h != 'utils/product_telemetry.py'], event


def test_server_client_never_fetches_posthog_flags(monkeypatch):
    """Backend flags come from the Omi flag store; the capture SDK must not poll or call /flags."""
    created = []

    class FakePosthog:
        def __init__(self, **kwargs):
            created.append(kwargs)

    monkeypatch.setenv('POSTHOG_PRODUCT_CAPTURE_TOKEN', 'phc_' + 'a' * 43)
    monkeypatch.setattr(telemetry.importlib, 'import_module', lambda name: SimpleNamespace(Posthog=FakePosthog))
    telemetry.get_server_posthog_client('Diarization Completed')
    assert created and all('personal_api_key' not in kwargs for kwargs in created)
