"""The Redis serving probe authenticates the way the serving Redis accepts."""

import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from database.redis_connection import redis_tls_kwargs

ROOT = Path(__file__).resolve().parents[3]
CHART = ROOT / 'backend/charts/redis-serving-probe'
IMAGE = 'probe@sha256:' + 'a' * 64


def _render(*overrides, check=True, skip_schema=False):
    helm = shutil.which('helm')
    if helm is None:
        pytest.skip('helm is not installed')
    args = [
        helm,
        'template',
        'probe',
        str(CHART),
        '--namespace',
        'prod-omi-backend',
        '--set-string',
        f'image={IMAGE}',
        '--set',
        'redisAddresses={172.25.30.4}',
        '--set',
        'dnsResolverAddresses={169.254.169.254}',
    ]
    if skip_schema:
        args.append('--skip-schema-validation')
    for override in overrides:
        args += ['--set-string', override]
    result = subprocess.run(args, check=False, capture_output=True, text=True)
    if not check:
        return result
    assert result.returncode == 0, result.stderr
    return {doc['kind']: doc for doc in yaml.safe_load_all(result.stdout) if doc}


def _probe(docs):
    pod = docs['Deployment']['spec']['template']['spec']
    container = pod['containers'][0]
    env = {item['name']: item.get('value', item.get('valueFrom')) for item in container['env']}
    credential = next(volume for volume in pod['volumes'] if volume['name'] == 'credential')['secret']
    return env, credential


def test_memorystore_default_uses_instance_auth_over_tls(monkeypatch):
    docs = _render()
    env, credential = _probe(docs)
    container_env = docs['Deployment']['spec']['template']['spec']['containers'][0]['env']
    redis_host_entry = next(item for item in container_env if item['name'] == 'REDIS_DB_HOST')
    assert redis_host_entry == {'name': 'REDIS_DB_HOST', 'value': '172.25.30.4'}
    assert 'valueFrom' not in redis_host_entry
    # Memorystore Standard HA blocks ACL SETUSER: no named user, AUTH <password>.
    assert 'REDIS_PROBE_USERNAME' not in env
    assert credential == {
        'secretName': 'prod-omi-backend-secrets',
        'defaultMode': 0o440,
        'items': [{'key': 'REDIS_MEMORYSTORE_AUTH', 'path': 'password'}],
    }
    assert env['REDIS_PROBE_PASSWORD_FILE'] == '/run/redis-probe/password'
    assert env['REDIS_DB_HOST'] == '172.25.30.4'
    assert env['REDIS_DB_PORT'] == '6378'
    assert env['REDIS_DB_TLS'] == 'true'
    assert env['REDIS_DB_TLS_CA_CERT'] == {
        'secretKeyRef': {'name': 'prod-omi-backend-secrets', 'key': 'REDIS_MEMORYSTORE_CA_CERT'}
    }
    monkeypatch.setenv('REDIS_DB_TLS', env['REDIS_DB_TLS'])
    monkeypatch.delenv('REDIS_DB_TLS_CA_CERT', raising=False)
    assert redis_tls_kwargs().get('ssl') is True


def test_named_acl_user_stays_supported():
    env, credential = _probe(
        _render(
            'redisAuth.username=omi-redis-serving-probe',
            'redisAuth.secretName=omi-redis-serving-probe-auth',
            'redisAuth.secretKey=password',
        )
    )
    assert env['REDIS_PROBE_USERNAME'] == 'omi-redis-serving-probe'
    assert credential['secretName'] == 'omi-redis-serving-probe-auth'
    assert credential['items'] == [{'key': 'password', 'path': 'password'}]


@pytest.mark.parametrize(
    'override',
    [
        'redisAuth.secretName=',
        'redisAuth.secretName=a..b',
        'redisAuth.secretName=a.-b',
        'redisAuth.secretName=a-.b',
        'redisAuth.secretName=.a',
        'redisAuth.secretName=a.',
        f'redisAuth.secretName={"a" * 254}',
        'redisAuth.secretKey=',
        'redisAuth.secretKey=.',
        'redisAuth.secretKey=..',
        'redisAuth.secretKey=..bad',
        f'redisAuth.secretKey={"k" * 254}',
        'redisAuth.username=bad user',
    ],
)
def test_unusable_credential_reference_refuses_to_render(override):
    assert _render(override, check=False).returncode != 0


@pytest.mark.parametrize(
    'override',
    [
        'redisAuth.secretName=',
        'redisAuth.secretName=a..b',
        'redisAuth.secretName=a.-b',
        f'redisAuth.secretName={"a" * 254}',
        'redisAuth.secretKey=',
        'redisAuth.secretKey=.',
        'redisAuth.secretKey=..',
        'redisAuth.secretKey=..bad',
        f'redisAuth.secretKey={"k" * 254}',
    ],
)
def test_template_guard_refuses_invalid_secret_reference_even_without_schema(override):
    assert _render(override, check=False, skip_schema=True).returncode != 0


def test_boundary_valid_secret_name_and_key_render():
    valid_name = 'a' * 253
    valid_key = 'k' * 253
    _, credential = _probe(_render(f'redisAuth.secretName={valid_name}', f'redisAuth.secretKey={valid_key}'))
    assert credential['secretName'] == valid_name
    assert credential['items'] == [{'key': valid_key, 'path': 'password'}]
