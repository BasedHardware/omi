"""Every Redis client takes an optional ACL username and is unchanged without one."""

import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from database import proactivity_redis, redis_connection
from utils.llm import vertex_reservation_state
from utils.stt import demand_presence, live_health

BACKEND = Path(__file__).resolve().parents[2]
USERNAME_ENVS = ('REDIS_DB_USERNAME', 'PROACTIVITY_REDIS_USERNAME', 'BPP_WRITE_REDIS_USERNAME')
# What each state of the env must send: unset and blank are today's behaviour.
STATES = pytest.mark.parametrize('value,named', [(None, None), ('', None), ('  ', None), ('omi-app', 'omi-app')])


@pytest.fixture(autouse=True)
def redis_env(monkeypatch):
    for name in USERNAME_ENVS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv('PROACTIVITY_REDIS_HOST', raising=False)
    monkeypatch.setenv('REDIS_DB_HOST', 'main.example')
    monkeypatch.setenv('REDIS_DB_PORT', '13151')
    monkeypatch.setenv('REDIS_DB_PASSWORD', 'synthetic-main')
    proactivity_redis._client.cache_clear()
    yield
    proactivity_redis._client.cache_clear()


def _set(monkeypatch, name, value):
    if value is not None:
        monkeypatch.setenv(name, value)


def _script(relative):
    spec = importlib.util.spec_from_file_location(Path(relative).stem, BACKEND / relative)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@STATES
def test_shared_builder_logs_in_as_default_unless_named(monkeypatch, value, named):
    _set(monkeypatch, 'REDIS_DB_USERNAME', value)
    assert redis_connection.redis_connection_kwargs() == {
        'host': 'main.example',
        'port': 13151,
        'username': named or 'default',
        'password': 'synthetic-main',
        'health_check_interval': 30,
    }
    with redis_connection.create_bounded_redis_client(0.1) as client:
        assert client.connection_pool.connection_kwargs == {
            'host': 'main.example',
            'port': 13151,
            'username': named or 'default',
            'password': 'synthetic-main',
            'health_check_interval': 30,
            'socket_connect_timeout': 0.1,
            'socket_timeout': 0.1,
        }


def test_each_env_prefix_reads_only_its_own_username(monkeypatch):
    monkeypatch.setenv('REDIS_DB_USERNAME', 'omi-app')
    monkeypatch.setenv('BPP_WRITE_REDIS_HOST', 'privacy.example')
    assert redis_connection.redis_connection_kwargs(env_prefix='BPP_WRITE_REDIS_')['username'] == 'default'
    monkeypatch.setenv('BPP_WRITE_REDIS_USERNAME', 'omi-privacy')
    assert redis_connection.redis_connection_kwargs(env_prefix='BPP_WRITE_REDIS_')['username'] == 'omi-privacy'
    assert redis_connection.redis_connection_kwargs()['username'] == 'omi-app'


@STATES
def test_explicit_proactivity_host_uses_its_own_username(monkeypatch, value, named):
    monkeypatch.setenv('PROACTIVITY_REDIS_HOST', 'v2.example')
    monkeypatch.setenv('PROACTIVITY_REDIS_PORT', '13151')
    monkeypatch.setenv('PROACTIVITY_REDIS_PASSWORD', 'synthetic-v2')
    # The main store's user is never borrowed for an explicit v2 host.
    monkeypatch.setenv('REDIS_DB_USERNAME', 'omi-main')
    _set(monkeypatch, 'PROACTIVITY_REDIS_USERNAME', value)
    factory = Mock()
    monkeypatch.setattr(proactivity_redis, 'create_shared_redis_client', factory)
    proactivity_redis.get_client()
    factory.assert_called_once_with(
        host='v2.example',
        port=13151,
        password='synthetic-v2',
        username=named or 'default',
        health_check_interval=30,
        socket_connect_timeout=0.2,
        socket_timeout=0.2,
    )


def test_inherited_proactivity_host_keeps_the_main_store_client(monkeypatch):
    monkeypatch.setenv('PROACTIVITY_REDIS_USERNAME', 'omi-v2')
    main = object()
    monkeypatch.setattr(proactivity_redis.redis_db, 'r', main)
    factory = Mock()
    monkeypatch.setattr(proactivity_redis, 'create_shared_redis_client', factory)
    assert proactivity_redis.get_client() is main
    factory.assert_not_called()


@STATES
def test_vertex_reservation_client_sends_a_username_only_when_named(monkeypatch, value, named):
    _set(monkeypatch, 'REDIS_DB_USERNAME', value)
    factory = Mock()
    monkeypatch.setattr(vertex_reservation_state, 'create_async_redis_client', factory)
    vertex_reservation_state.ReservationState().client()
    factory.assert_called_once_with(
        host='main.example',
        port=13151,
        password='synthetic-main',
        **({'username': named} if named else {}),
        socket_connect_timeout=0.2,
        socket_timeout=0.2,
        decode_responses=True,
    )


@STATES
@pytest.mark.asyncio
async def test_demand_presence_client_sends_a_username_only_when_named(monkeypatch, value, named):
    _set(monkeypatch, 'REDIS_DB_USERNAME', value)
    factory = Mock(return_value=AsyncMock(eval=AsyncMock(return_value=1)))
    monkeypatch.setattr(demand_presence, '_client', None)
    monkeypatch.setattr(demand_presence, 'create_async_redis_client', factory)
    await demand_presence.update_presence('user', 'phone', 'visible')
    factory.assert_called_once_with(
        host='main.example',
        port=13151,
        password='synthetic-main',
        **({'username': named} if named else {}),
        socket_connect_timeout=0.1,
        socket_timeout=0.1,
        retry_on_timeout=False,
    )


@STATES
def test_fleet_health_client_sends_a_username_only_when_named(monkeypatch, value, named):
    _set(monkeypatch, 'REDIS_DB_USERNAME', value)
    factory = Mock()
    monkeypatch.setattr(live_health, 'create_async_redis_client', factory)
    live_health.FleetHealth()._redis()
    factory.assert_called_once_with(
        host='main.example',
        port=13151,
        password='synthetic-main',
        **({'username': named} if named else {}),
        socket_connect_timeout=live_health._timeout(),
        socket_timeout=live_health._timeout(),
        retry_on_timeout=False,
        decode_responses=True,
    )


@STATES
def test_fleet_reset_script_sends_a_username_only_when_named(monkeypatch, value, named):
    _set(monkeypatch, 'REDIS_DB_USERNAME', value)
    module = _script('scripts/stt/reset_fleet_provider.py')
    built = Mock(return_value=SimpleNamespace(scan_iter=lambda match, count=0: iter(())))
    monkeypatch.setattr(module, 'create_shared_redis_client', built)
    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    monkeypatch.setenv('SONIOX_API_KEY', 'synthetic-credential')
    monkeypatch.setattr(sys, 'argv', ['reset_fleet_provider.py', 'soniox'])
    assert module.main() == 0
    built.assert_called_once_with(
        host='main.example',
        port=13151,
        password='synthetic-main',
        **({'username': named} if named else {}),
        socket_connect_timeout=0.075,
        socket_timeout=0.075,
        retry_on_timeout=False,
    )


@STATES
@pytest.mark.asyncio
async def test_cost_gate_reset_script_sends_a_username_only_when_named(monkeypatch, value, named):
    _set(monkeypatch, 'REDIS_DB_USERNAME', value)
    module = _script('scripts/reset_live_stt_cost_gate.py')
    built = Mock(return_value=AsyncMock())
    monkeypatch.setattr(module, 'create_async_redis_client', built)
    monkeypatch.setattr(module, 'reset_cost_target', AsyncMock(return_value={}))
    await module.run(SimpleNamespace(target='t', environment='dev', reason='r', stage=None, apply=False))
    built.assert_called_once_with(
        host='main.example',
        port=13151,
        password='synthetic-main',
        **({'username': named} if named else {}),
        socket_connect_timeout=2,
        socket_timeout=2,
        retry_on_timeout=False,
        decode_responses=True,
    )


@STATES
def test_census_passes_a_user_to_redis_cli_only_when_named(monkeypatch, value, named):
    module = _script('scripts/redis/census.py')
    monkeypatch.setattr(module, 'HOSTCTL_SECRETS', BACKEND / 'no-such-secrets-dir')
    monkeypatch.setenv('OMI_REDIS_DB_HOST', 'main.example')
    monkeypatch.setenv('OMI_REDIS_DB_PORT', '13151')
    monkeypatch.setenv('OMI_REDIS_DB_PASSWORD', 'synthetic-main')
    monkeypatch.delenv('OMI_REDIS_DB_USERNAME', raising=False)
    _set(monkeypatch, 'OMI_REDIS_DB_USERNAME', value)
    run = Mock(return_value=SimpleNamespace(returncode=0, stdout='PONG\n', stderr=''))
    monkeypatch.setattr(module.subprocess, 'run', run)
    assert module._cli('PING') == 'PONG\n'
    user_args = ['--user', named] if named else []
    assert run.call_args.args[0] == [
        'redis-cli',
        '-h',
        'main.example',
        '-p',
        '13151',
        *user_args,
        '--no-auth-warning',
        'PING',
    ]
    # The password stays out of argv either way.
    assert run.call_args.kwargs['env']['REDISCLI_AUTH'] == 'synthetic-main'
