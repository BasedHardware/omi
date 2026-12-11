"""Record what the serving Python does for the behaviours the Go shell reproduces.

The output, python_vectors.json beside this file, is what the Go tests in
internal/platform/apix and internal/platform/apix/rules compare against. Every vector
comes from calling the real Python function; nothing in the JSON is typed by hand.

Run from the repository's backend directory, against a private Redis that holds nothing
else (scripts/with-redis.sh starts one):

    cd backend
    ../backend-go/scripts/with-redis.sh .venv/bin/python \
        ../backend-go/internal/platform/apix/testdata/python_vectors.py \
        > ../backend-go/internal/platform/apix/testdata/python_vectors.json

It needs no network and no Google credentials, and refuses to run with any configured.
Firestore and Firebase are never called: every function that would reach them is replaced
before it is used.
"""

from __future__ import annotations

import ast
import asyncio
import json
import os
import subprocess
import sys
import tempfile

# --- environment: no ambient Google credentials, a private Redis, fixed keys -------------

for _name in ('GOOGLE_APPLICATION_CREDENTIALS', 'SERVICE_ACCOUNT_JSON', 'FIREBASE_AUTH_CREDENTIALS_PATH'):
    if os.environ.get(_name):
        sys.exit(f'{_name} is set: this recorder runs with no Google credentials')
_no_credentials = tempfile.mkdtemp(prefix='apix-vectors-no-adc-')
with open(os.path.join(_no_credentials, 'adc.json'), 'w', encoding='utf-8') as _handle:
    _handle.write('{"type": "apix_vectors_have_no_google_credentials"}')
os.environ['GOOGLE_APPLICATION_CREDENTIALS'] = os.path.join(_no_credentials, 'adc.json')
os.environ['CLOUDSDK_CONFIG'] = _no_credentials
os.environ.pop('GOOGLE_CLOUD_PROJECT', None)
os.environ.pop('LOCAL_DEVELOPMENT', None)

_redis_addr = os.environ.get('REDIS_TEST_ADDR')
if not _redis_addr:
    sys.exit('REDIS_TEST_ADDR is not set: run through backend-go/scripts/with-redis.sh')
_redis_host, _redis_port = _redis_addr.rsplit(':', 1)
if _redis_host not in ('127.0.0.1', 'localhost', '::1'):
    sys.exit('REDIS_TEST_ADDR must be a loopback address')
os.environ['REDIS_DB_HOST'] = _redis_host
os.environ['REDIS_DB_PORT'] = _redis_port
os.environ['REDIS_DB_PASSWORD'] = os.environ.get('REDIS_TEST_PASSWORD', '')

ADMIN_KEY = 'apitest-admin-key-0123456789abcdef'  # apitest.TestAdminKey
os.environ['ADMIN_KEY'] = ADMIN_KEY
os.environ['ADMIN_KEY_AUTH_ENABLED'] = 'true'
os.environ['ENCRYPTION_SECRET'] = 'apix-vectors-not-a-secret-0123456789abcdef'
os.environ['RATE_LIMIT_BOOST'] = '1.0'
os.environ.pop('RATE_LIMIT_SHADOW_MODE', None)
os.environ.pop('RATE_LIMIT_BOOST_EXEMPT', None)
for _name in ('HTTP_DEFAULT_TIMEOUT', 'HTTP_MAXIMUM_AGE_SECONDS', 'HTTP_CLOCK_SKEW_ALLOWANCE'):
    os.environ.pop(_name, None)

sys.path.insert(0, os.getcwd())

import redis as redis_pkg  # noqa: E402
from fastapi import FastAPI, HTTPException  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from firebase_admin.auth import InvalidIdTokenError  # noqa: E402
from pydantic import BaseModel  # noqa: E402
from starlette.middleware.cors import CORSMiddleware  # noqa: E402
from starlette.requests import Request  # noqa: E402

from database import redis_db  # noqa: E402
from database.account_deletion_policy import normalize_account_deletion_status  # noqa: E402
from utils import cloud_tasks, rate_limit_config  # noqa: E402
from utils.admin_key import has_valid_admin_key  # noqa: E402
from utils.other import endpoints, timeout as timeout_module  # noqa: E402

UID = 'uid-test-1'


class ItemBody(BaseModel):
    a: int


def _http(call):
    """Run call; return its value, or the HTTPException it raised, as plain data."""
    try:
        return {'returned': call()}
    except HTTPException as error:
        out = {'status': error.status_code, 'detail': error.detail}
        if error.headers:
            out['headers'] = dict(error.headers)
        return out


# --- 1. the account-deletion gate (endpoints.py:121-134) -------------------------------

def gate_vectors():
    markers = [
        {'exists': False, 'raw': None},
        {'exists': True, 'raw': 'pending_deletion'},
        {'exists': True, 'raw': ' pending_deletion '},
        {'exists': True, 'raw': 'pending'},
        {'exists': True, 'raw': 'in_progress'},
        {'exists': True, 'raw': 'completed'},
        {'exists': True, 'raw': 'blocked_operational_hold'},
        {'exists': True, 'raw': 'cancelled'},
        {'exists': True, 'raw': ' cancelled'},
        {'exists': True, 'raw': 'billing_failed'},
        {'exists': True, 'raw': 'Cancelled'},
        {'exists': True, 'raw': ''},
        {'exists': True, 'raw': '   '},
        {'exists': True, 'raw': None},
        {'exists': True, 'raw': 7},
        {'exists': True, 'raw': True},
    ]
    out = []
    original = endpoints.users_db.get_user_deletion_wipe_status
    try:
        for marker in markers:
            status = normalize_account_deletion_status(marker_exists=marker['exists'], raw_status=marker['raw'])
            endpoints.users_db.get_user_deletion_wipe_status = lambda _uid, status=status: status
            result = _http(lambda: endpoints.enforce_account_deletion_http_access(UID))
            out.append({'marker': marker, 'python': result})

        def unreadable(_uid):
            raise RuntimeError('firestore unavailable')

        endpoints.users_db.get_user_deletion_wipe_status = unreadable
        unavailable = _http(lambda: endpoints.enforce_account_deletion_http_access(UID))
    finally:
        endpoints.users_db.get_user_deletion_wipe_status = original
    return {'markers': out, 'unreadable': unavailable}


# --- 2. bearer parsing and the admin impersonation form (endpoints.py:157-243) ----------

def bearer_vectors():
    headers = [
        None,
        '',
        'Bearer',
        'Bearer ',
        'Bearer a b',
        'Bearer  ' + ADMIN_KEY + UID,
        ADMIN_KEY + UID,
        'Bearer ' + ADMIN_KEY + UID,
        'bearer ' + ADMIN_KEY + UID,
        'Token ' + ADMIN_KEY + UID,
        'Bearer ' + ADMIN_KEY,
        'Bearer ' + ADMIN_KEY[:-1] + 'X' + UID,
        'Bearer ' + ADMIN_KEY + 'uid with-dash_and.dot',
        'Bearer not-a-token',
    ]

    def refuse(_token, *args, **kwargs):
        raise InvalidIdTokenError('refused by the recorder')

    original = endpoints.auth.verify_id_token
    endpoints.auth.verify_id_token = refuse
    out = []
    try:
        for header in headers:
            result = _http(
                lambda: endpoints.get_current_user_uid_for_deletion_status(authorization=header, _read_scope=None)
            )
            out.append({'authorization': header, 'python': result})
    finally:
        endpoints.auth.verify_id_token = original
    return out


# --- 3. the admin key (utils/admin_key.py:7-14) ----------------------------------------

def admin_key_vectors():
    candidates = [None, '', ADMIN_KEY, ADMIN_KEY + 'x', ADMIN_KEY[:-1], 'wrong', ADMIN_KEY.upper()]
    return [{'presented': c, 'python': has_valid_admin_key(c)} for c in candidates]


# --- 4. internal OIDC (utils/cloud_tasks.py:745-776) -----------------------------------

def oidc_vectors():
    audience, invoker = 'https://apid.example.test/internal', 'invoker@example-project.iam.gserviceaccount.com'

    def request(headers):
        raw = [(k.lower().encode(), v.encode()) for k, v in headers.items()]
        return Request({'type': 'http', 'method': 'POST', 'path': '/internal', 'headers': raw, 'query_string': b''})

    cases = [
        {'name': 'not configured', 'audience': '', 'invoker': invoker, 'headers': {'authorization': 'Bearer good'}},
        {'name': 'no invoker configured', 'audience': audience, 'invoker': '', 'headers': {'authorization': 'Bearer good'}},
        {'name': 'no authorization header', 'audience': audience, 'invoker': invoker, 'headers': {}},
        {'name': 'not a bearer', 'audience': audience, 'invoker': invoker, 'headers': {'authorization': 'Basic good'}},
        {'name': 'lower-case scheme', 'audience': audience, 'invoker': invoker, 'headers': {'authorization': 'bearer good'}},
        {'name': 'token refused', 'audience': audience, 'invoker': invoker, 'headers': {'authorization': 'Bearer bad'}},
        {'name': 'another identity', 'audience': audience, 'invoker': invoker, 'headers': {'authorization': 'Bearer other'}},
        {'name': 'email not verified', 'audience': audience, 'invoker': invoker, 'headers': {'authorization': 'Bearer unverified'}},
        {'name': 'accepted', 'audience': audience, 'invoker': invoker, 'headers': {'authorization': 'Bearer good'}},
    ]
    claims = {
        'good': {'email': invoker, 'email_verified': True},
        'other': {'email': 'someone@example-project.iam.gserviceaccount.com', 'email_verified': True},
        'unverified': {'email': invoker, 'email_verified': False},
    }

    def verify(token, _request, audience=None):
        if token not in claims:
            raise ValueError('refused by the recorder')
        return claims[token]

    original, original_request = cloud_tasks.id_token.verify_oauth2_token, cloud_tasks._get_auth_request
    cloud_tasks.id_token.verify_oauth2_token = verify
    cloud_tasks._get_auth_request = lambda: None
    out = []
    try:
        for case in cases:
            result = _http(
                lambda: cloud_tasks.verify_configured_cloud_tasks_oidc(
                    request(case['headers']), audience=case['audience'], invoker_sa=case['invoker'], log_failure=False
                )
            )
            token = case['headers'].get('authorization', '').partition(' ')[2]
            out.append({**case, 'claims': claims.get(token), 'python': result})
    finally:
        cloud_tasks.id_token.verify_oauth2_token = original
        cloud_tasks._get_auth_request = original_request
    return out


# --- 5. the rate limit, on a real Redis (endpoints.py:754-791, redis_db.py:1141-1231) ---

def _private_redis():
    client = redis_db.r
    info = client.info('server')
    if client.dbsize() != 0:
        sys.exit('the Redis at REDIS_TEST_ADDR is not empty: refusing to write to it')
    return client, info.get('redis_version')


def rate_limit_vectors():
    client, version = _private_redis()
    sequences = [
        {
            'name': 'the request that reaches the maximum is the last one allowed',
            'policy': 'conversations:merge',
            'steps': [{'at': t} for t in (0, 1, 2, 3, 4, 5, 6)],
        },
        {
            'name': 'a new window opens when the first one expires',
            'policy': 'conversations:merge',
            'steps': [{'at': t} for t in (0, 10, 20, 30, 40, 50, 3599, 3600, 3601)],
        },
        {
            'name': 'refused requests keep counting and do not extend the window',
            'policy': 'users:budget_choice',
            'steps': [{'at': t} for t in (0, 1, 2, 3, 4, 5, 6, 30, 59, 60, 61)],
        },
        {
            'name': 'a counter that lost its expiry gets a fresh window',
            'policy': 'users:budget_choice',
            'steps': [{'at': 0}, {'at': 5}, {'at': 10, 'lose_expiry': True}, {'at': 69}, {'at': 70}],
        },
    ]
    out = []
    for index, sequence in enumerate(sequences):
        policy = sequence['policy']
        base_max, window = rate_limit_config.RATE_POLICIES[policy]
        key = f'uid-test-vector-{index}'
        redis_key = f'rl:{policy}:{key}'
        expires_at = None
        steps = []
        for step in sequence['steps']:
            now = step['at']
            # Move the key's clock to `now`: Redis keeps the real script and the real
            # counter; only the passage of time is replayed, as the remaining lifetime.
            if expires_at is not None:
                if now >= expires_at:
                    client.delete(redis_key)
                    expires_at = None
                elif client.exists(redis_key):
                    client.expire(redis_key, expires_at - now)
            if step.get('lose_expiry'):
                client.persist(redis_key)
                expires_at = None
            existed = bool(client.exists(redis_key))
            result = _http(lambda: endpoints._enforce_rate_limit(key, policy))
            count, ttl = int(client.get(redis_key)), client.ttl(redis_key)
            if not existed or expires_at is None:
                expires_at = now + ttl
            steps.append({**step, 'count': count, 'ttl': ttl, 'python': result})
        client.delete(redis_key)
        out.append({'name': sequence['name'], 'policy': policy, 'max': base_max, 'window': window, 'redis_key': redis_key, 'steps': steps})

    def down(*args, **kwargs):
        raise redis_pkg.exceptions.ConnectionError('refused by the recorder')

    original = endpoints.check_rate_limit
    endpoints.check_rate_limit = down
    try:
        outage = {
            'fail_open': _http(lambda: endpoints._enforce_rate_limit('uid-test-outage', 'conversations:merge')),
            'fail_closed': _http(
                lambda: endpoints._enforce_rate_limit('uid-test-outage', 'conversations:merge', fail_closed=True)
            ),
        }
    finally:
        endpoints.check_rate_limit = original

    shadow_key = 'uid-test-shadow'
    endpoints.RATE_LIMIT_SHADOW = True
    try:
        shadow = [_http(lambda: endpoints._enforce_rate_limit(shadow_key, 'conversations:merge')) for _ in range(7)]
    finally:
        endpoints.RATE_LIMIT_SHADOW = False
        client.delete(f'rl:conversations:merge:{shadow_key}')

    subjects = []

    class Context:
        def __init__(self, uid=None, app_id=None, key_id=None):
            self.uid, self.app_id, self.key_id = uid, app_id, key_id

    for fields in (
        {'uid': UID},
        {'uid': UID, 'app_id': 'app-test-1', 'key_id': 'key-test-1'},
        {'uid': UID, 'app_id': 'app-test-1'},
        {'uid': UID, 'key_id': 'key-test-1'},
        {},
    ):
        subjects.append({'context': fields, 'python': _http(lambda: endpoints.rate_limit_key_for_context(Context(**fields)))})

    return {
        'redis_version': version,
        'script': redis_db._RATE_LIMIT_LUA.script,
        'sequences': out,
        'outage': outage,
        'shadow': shadow,
        'subjects': subjects,
    }


def effective_limit_vectors():
    exempt = sorted(rate_limit_config.BOOST_EXEMPT_POLICIES)[0]
    out = []
    for policy in ('conversations:merge', 'users:budget_choice', 'chat:send_message', exempt):
        base, window = rate_limit_config.RATE_POLICIES[policy]
        for boost in (1.0, 0.5, 0.01, 0.19, 1.5, 2.5, 100.0, 0.0):
            effective, _ = rate_limit_config.get_effective_limit(policy, boost)
            out.append({
                'policy': policy, 'base': base, 'window': window, 'boost': boost,
                'exempt': policy in rate_limit_config.BOOST_EXEMPT_POLICIES, 'python': effective,
            })
    return out


# --- 6. the deadline and the clock-skew refusal (utils/other/timeout.py:102-161) --------

def timeout_vectors():
    now = 1_800_000_000.25

    class FixedTime:
        @staticmethod
        def time():
            return now

        monotonic = staticmethod(timeout_module.time.monotonic)

    app = FastAPI()

    @app.get('/fast')
    async def fast():
        return {'ok': True}

    @app.get('/slow')
    async def slow():
        await asyncio.sleep(0.5)
        return {'ok': True}

    app.add_middleware(timeout_module.TimeoutMiddleware, methods_timeout={}, paths_timeout={'/slow': 0.05})
    original = timeout_module.time
    timeout_module.time = FixedTime
    client = TestClient(app)
    out = {'now': now, 'skew': []}
    try:
        for header in (None, '', 'abc', 'nan', 'inf', '0', str(now - 599), str(now - 600), str(now - 600.26),
                       str(now - 601), str(now - 700.25), str(now - 700.75), str(now - 86400), str(now + 86400),
                       ' ' + str(now - 700) + ' ', '1_0', '1__0', '_10', '1e3', '-5'):
            headers = {} if header is None else {'x-request-start-time': header}
            response = client.get('/fast', headers=headers)
            out['skew'].append({'header': header, 'status': response.status_code, 'body': response.json()})
        timed_out = client.get('/slow')
        out['deadline'] = {
            'status': timed_out.status_code, 'body': timed_out.text,
            'content_type': timed_out.headers.get('content-type'),
        }
    finally:
        timeout_module.time = original
    middleware = timeout_module.TimeoutMiddleware(app, methods_timeout={}, paths_timeout={})
    out['defaults'] = {
        'default_timeout': middleware.default_timeout,
        'maximum_age_seconds': middleware.maximum_age_seconds,
        'clock_skew_allowance': middleware.clock_skew_allowance,
    }
    return out


# --- 7. FastAPI's own responses ---------------------------------------------------------

def fastapi_vectors():
    app = FastAPI()

    @app.post('/items/{n}')
    def create(n: int, body: ItemBody):
        return {'n': n, 'a': body.a}

    @app.get('/items/{n}')
    def read(n: int):
        return {'n': n}

    @app.get('/boom')
    def boom():
        raise RuntimeError('unhandled')

    client = TestClient(app, raise_server_exceptions=False)
    json_headers = {'content-type': 'application/json'}

    def shape(response, body='json'):
        return {
            'status': response.status_code,
            'body': response.json() if body == 'json' else response.text,
            'content_type': response.headers.get('content-type'),
            'allow': response.headers.get('allow'),
        }

    return {
        'no_route': shape(client.get('/nope')),
        'method_not_allowed': shape(client.put('/items/1')),
        'head_on_get_route': {'status': client.head('/items/1').status_code, 'allow': client.head('/items/1').headers.get('allow')},
        'bad_json': shape(client.post('/items/1', content=b'{"a": ', headers=json_headers)),
        'missing_body': shape(client.post('/items/1', content=b'', headers=json_headers)),
        'wrong_type': shape(client.post('/items/1', content=b'{"a": "z"}', headers=json_headers)),
        'unhandled': shape(client.get('/boom'), body='text'),
        'ok': shape(client.get('/items/1')),
    }


# --- 8. CORS, configured as backend/main.py configures it -------------------------------

def _main_cors_kwargs():
    """Read the CORSMiddleware keyword arguments out of main.py without importing it."""
    with open('main.py', encoding='utf-8') as handle:
        tree = ast.parse(handle.read())
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and getattr(node.func, 'attr', '') == 'add_middleware'
            and node.args
            and getattr(node.args[0], 'id', '') == 'CORSMiddleware'
        ):
            return {kw.arg: ast.literal_eval(kw.value) for kw in node.keywords if kw.arg != 'allow_origins'}
    sys.exit('main.py no longer adds CORSMiddleware')


def cors_vectors():
    kwargs = _main_cors_kwargs()
    allowed = ['https://app.example.test']
    app = FastAPI()

    @app.get('/thing')
    def thing():
        return {'ok': True}

    app.add_middleware(CORSMiddleware, allow_origins=allowed, **kwargs)
    client = TestClient(app)
    cases = [
        {'name': 'no origin', 'method': 'GET', 'headers': {}},
        {'name': 'allowed origin', 'method': 'GET', 'headers': {'origin': allowed[0]}},
        {'name': 'origin not on the list', 'method': 'GET', 'headers': {'origin': 'https://evil.example.test'}},
        {'name': 'preflight from an allowed origin', 'method': 'OPTIONS',
         'headers': {'origin': allowed[0], 'access-control-request-method': 'POST',
                     'access-control-request-headers': 'authorization, content-type'}},
        {'name': 'preflight with no requested headers', 'method': 'OPTIONS',
         'headers': {'origin': allowed[0], 'access-control-request-method': 'DELETE'}},
        {'name': 'preflight from an origin not on the list', 'method': 'OPTIONS',
         'headers': {'origin': 'https://evil.example.test', 'access-control-request-method': 'POST'}},
        {'name': 'preflight with requested headers from an origin not on the list', 'method': 'OPTIONS',
         'headers': {'origin': 'https://evil.example.test', 'access-control-request-method': 'POST',
                     'access-control-request-headers': 'authorization'}},
        {'name': 'options without a requested method is not a preflight', 'method': 'OPTIONS',
         'headers': {'origin': allowed[0]}},
    ]
    out = []
    for case in cases:
        response = client.request(case['method'], '/thing', headers=case['headers'])
        cors_headers = {
            k: v for k, v in response.headers.items() if k.startswith('access-control-') or k == 'vary'
        }
        out.append({**case, 'status': response.status_code, 'body': response.text, 'cors_headers': cors_headers})
    return {'allowed_origins': allowed, 'main_py_kwargs': kwargs, 'cases': out}


# --- 9. the policy manifest and the rate table, as Python reads them ---------------------

def _sha256(data):
    import hashlib

    return hashlib.sha256(data).hexdigest()


def manifest_vectors():
    """PyYAML's reading of the manifest, as a digest the Go subset reader must reproduce."""
    import yaml

    with open('route_policy_manifest.yaml', 'rb') as handle:
        raw = handle.read()

    def canon(value):
        if isinstance(value, dict):
            return {str(k): canon(v) for k, v in value.items()}
        if isinstance(value, list):
            return [canon(v) for v in value]
        if isinstance(value, bool):
            return 'true' if value else 'false'
        return None if value is None else str(value)

    document = yaml.safe_load(raw)
    canonical = json.dumps(canon(document), sort_keys=True, separators=(',', ':'), ensure_ascii=False)
    return {
        'sha256': _sha256(raw),
        'canonical_sha256': _sha256(canonical.encode('utf-8')),
        'routes': len(document['routes']),
    }


def rate_policy_vectors():
    with open('utils/rate_limit_config.py', 'rb') as handle:
        raw = handle.read()
    return {
        'sha256': _sha256(raw),
        'policies': {name: list(limit) for name, limit in rate_limit_config.RATE_POLICIES.items()},
    }


def main():
    commit = subprocess.run(['git', 'rev-parse', 'HEAD'], capture_output=True, text=True, check=True).stdout.strip()
    vectors = {
        'recorded_from': {
            'commit': commit,
            'recorder': 'backend-go/internal/platform/apix/testdata/python_vectors.py',
            'note': 'Every value under a "python" key, and every status and body, is what the real Python function returned.',
        },
        'admin_key': ADMIN_KEY,
        'uid': UID,
        'gate': gate_vectors(),
        'bearer': bearer_vectors(),
        'admin': admin_key_vectors(),
        'oidc': oidc_vectors(),
        'rate_limit': rate_limit_vectors(),
        'effective_limit': effective_limit_vectors(),
        'timeout': timeout_vectors(),
        'fastapi': fastapi_vectors(),
        'cors': cors_vectors(),
        'manifest': manifest_vectors(),
        'rate_policies': rate_policy_vectors(),
    }
    json.dump(vectors, sys.stdout, indent=1, sort_keys=True, ensure_ascii=False)
    sys.stdout.write('\n')


if __name__ == '__main__':
    main()
