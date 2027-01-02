import unicodedata
import json
import os
import time
from datetime import timedelta
from pathlib import Path
from types import ModuleType

import pytest
from google.api_core.exceptions import Aborted, DeadlineExceeded, InvalidArgument, ServiceUnavailable
from google.cloud.firestore_v1.transaction import transactional

from testing.import_isolation import load_module_fresh, stub_modules
from utils.mcp_memories import (
    McpVerifiedAuth,
    build_mcp_default_memory_read_context,
    build_mcp_default_memory_write_context,
)
from utils.memory.product_authorization import (
    authorize_memory_external_default_memory_read,
    authorize_memory_external_default_memory_write,
)

_BACKEND = Path(__file__).resolve().parents[2]

os.environ['MCP_OAUTH_CHATGPT_CLIENT_ID'] = 'omi-chatgpt-prod'
os.environ['MCP_OAUTH_CHATGPT_CLIENT_SECRET'] = 'client-secret'
os.environ['MCP_OAUTH_CHATGPT_REDIRECT_URIS'] = 'https://chatgpt.com/connector_platform_oauth_redirect'
os.environ['MCP_OAUTH_PUBLIC_REDIRECT_URIS'] = 'https://chatgpt.com/connector_platform_oauth_redirect'
os.environ.setdefault('ENCRYPTION_SECRET', 'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv')


class _DocSnapshot:
    def __init__(self, reference, data=None):
        self.reference = reference
        self.id = reference.id
        self._data = data
        self.exists = data is not None

    def to_dict(self):
        return dict(self._data or {})


class _DocReference:
    def __init__(self, collection, doc_id):
        self._collection = collection
        self.id = doc_id

    # ``**_read_options`` mirrors the real Firestore signature: reads on the MCP
    # auth path pass retry/timeout to bound their deadline (database/mcp_auth_read.py).
    def get(self, transaction=None, **_read_options):
        return _DocSnapshot(self, self._collection._docs.get(self.id))

    def set(self, data, merge=False):
        if merge and self.id in self._collection._docs:
            _deep_merge(self._collection._docs[self.id], data)
        else:
            self._collection._docs[self.id] = dict(data)

    def update(self, data):
        self._collection._docs.setdefault(self.id, {}).update(data)

    def delete(self):
        self._collection._docs.pop(self.id, None)


class _Query:
    def __init__(self, collection, field, expected):
        self._collection = collection
        self._field = field
        self._expected = expected

    def stream(self, **_read_options):
        for doc_id, data in self._collection._docs.items():
            if data.get(self._field) == self._expected:
                yield _DocSnapshot(_DocReference(self._collection, doc_id), data)


def _deep_merge(target, source):
    for key, value in source.items():
        if isinstance(value, dict) and isinstance(target.get(key), dict):
            _deep_merge(target[key], value)
        else:
            target[key] = value


class _Collection:
    def __init__(self):
        self._docs = {}

    def document(self, doc_id):
        return _DocReference(self, doc_id)

    def where(self, field, op, expected):
        assert op == '=='
        return _Query(self, field, expected)


class _DB:
    def __init__(self):
        self._collections = {}

    def collection(self, name):
        self._collections.setdefault(name, _Collection())
        return self._collections[name]

    def transaction(self, **_kwargs):
        return _Transaction()


class _Transaction:
    def update(self, ref, data):
        ref.update(data)

    def set(self, ref, data, merge=False):
        ref.set(data, merge=merge)


class _FakeRedis:
    """Hermetic stand-in for ``redis_db.r`` covering the string/set operations
    the OAuth token cache and CIMD cache use. ``failing`` simulates an outage:
    every operation raises, exercising the fail-closed paths."""

    def __init__(self):
        self.strings = {}
        self.sets = {}
        self.failing = False

    def _check(self):
        if self.failing:
            raise ConnectionError("fake redis outage")

    @staticmethod
    def _live(store, key):
        entry = store.get(key)
        if entry is not None and entry[1] is not None and entry[1] <= time.time():
            store.pop(key, None)
            return None
        return entry

    def get(self, key):
        self._check()
        entry = self._live(self.strings, key)
        return entry[0] if entry else None

    def set(self, key, value, ex=None, nx=False, **_kwargs):
        self._check()
        if nx and self._live(self.strings, key) is not None:
            return None
        self.strings[key] = [value, (time.time() + ex) if ex else None]
        return True

    def exists(self, *keys):
        self._check()
        return sum(
            1 for key in keys if self._live(self.strings, key) is not None or self._live(self.sets, key) is not None
        )

    def delete(self, *keys):
        self._check()
        removed = 0
        for key in keys:
            removed += self.strings.pop(key, None) is not None
            removed += self.sets.pop(key, None) is not None
        return removed

    def sadd(self, key, *members):
        self._check()
        entry = self.sets.setdefault(key, [set(), None])
        entry[0].update(members)
        return len(members)

    def smembers(self, key):
        self._check()
        entry = self._live(self.sets, key)
        return set(entry[0]) if entry else set()

    def expire(self, key, seconds):
        self._check()
        for store in (self.strings, self.sets):
            entry = store.get(key)
            if entry is not None:
                entry[1] = time.time() + seconds
                return True
        return False

    def ttl(self, key):
        self._check()
        entry = self._live(self.strings, key) or self._live(self.sets, key)
        if entry is None:
            return -2
        if entry[1] is None:
            return -1
        return int(entry[1] - time.time())


@pytest.fixture(scope="module", autouse=True)
def _mcp_oauth_module():
    """Load ``database.mcp_oauth`` fresh against a stubbed firestore chain.

    ``database.mcp_oauth`` decorates its transaction helpers with
    ``@firestore.transactional`` at import time. The real decorator requires a
    live Firestore ``Transaction`` object (it reads ``_read_only`` /
    ``_max_attempts`` and calls ``_commit``), which is incompatible with the
    in-memory ``_Transaction`` these tests use. We therefore stub
    ``google.cloud.firestore`` with an identity ``transactional`` and re-exec the
    module via ``load_module_fresh`` so the decorator is a no-op, then swap ``db``
    for the in-memory ``_DB``. The freshly loaded module is published as the
    ``mcp_oauth`` global so the existing test bodies resolve to it unchanged. See
    ``backend/docs/test_isolation.md`` (reserve ``stub_modules`` finder case).
    """
    google_pkg = ModuleType("google")
    google_pkg.__path__ = []  # type: ignore[attr-defined]
    google_cloud_pkg = ModuleType("google.cloud")
    google_cloud_pkg.__path__ = []  # type: ignore[attr-defined]
    firestore_stub = ModuleType("google.cloud.firestore")
    firestore_stub.transactional = lambda fn: fn

    fakes = {
        "google": google_pkg,
        "google.cloud": google_cloud_pkg,
        "google.cloud.firestore": firestore_stub,
    }
    with stub_modules(fakes):
        module = load_module_fresh(
            "database.mcp_oauth",
            os.path.join(str(_BACKEND), "database", "mcp_oauth.py"),
        )
        module.db = _DB()
        globals()["mcp_oauth"] = module
        yield module


@pytest.fixture(autouse=True)
def _fake_redis(monkeypatch):
    """Install the hermetic Redis stand-in for every test: the token cache and
    CIMD cache read ``redis_db.r`` dynamically, so the patched attribute covers
    both the fresh module's and the real cache modules' access."""
    import database.redis_db as redis_db

    fake = _FakeRedis()
    monkeypatch.setattr(redis_db, "r", fake)
    globals()["fake_redis"] = fake
    return fake


def test_first_party_chatgpt_narrow_scope_request_is_widened_to_read_floor():
    """ChatGPT's directory flow requests only `memories.read`; the hosted
    registry and the Connect-an-Agent screens expect the standard read set, so
    normalization widens first-party ChatGPT requests to the read floor (and
    re-consent can then upgrade legacy narrow grants via scope union)."""
    client = mcp_oauth.get_client('omi-chatgpt-prod')
    assert mcp_oauth.normalize_scopes('memories.read', client) == sorted(mcp_oauth.CHATGPT_READ_SCOPE_FLOOR)
    # Even a request that already names two floor scopes comes back complete.
    assert mcp_oauth.normalize_scopes('memories.read conversations.read', client) == sorted(
        mcp_oauth.CHATGPT_READ_SCOPE_FLOOR
    )
    # Write scopes are never implied by the floor: a narrow read-only request
    # widens to read scopes only, never adds memories.write on its own.
    assert 'memories.write' not in mcp_oauth.normalize_scopes('memories.read', client)
    # Third-party and public clients are untouched: what they ask for is what
    # they get.
    public = mcp_oauth.get_client('omi-mcp-public')
    assert mcp_oauth.normalize_scopes('memories.read', public) == ['memories.read']
    assert mcp_oauth.normalize_scopes(None, public) == sorted(
        item for item in public['allowed_scopes'] if item.endswith('.read')
    )
    third_party = {
        'id': 'https://cursor.com/oauth/mcp-client.json',
        'allowed_scopes': ['memories.read', 'conversations.read'],
    }
    assert mcp_oauth.normalize_scopes('memories.read', third_party) == ['memories.read']


def test_authorization_code_exchange_issues_scoped_tokens_and_rejects_reuse():
    client = mcp_oauth.get_client('omi-chatgpt-prod')
    assert client['token_endpoint_auth_method'] == 'none'
    assert mcp_oauth.verify_client_auth(client, None)
    assert not mcp_oauth.verify_client_auth(client, 'client-secret')
    assert mcp_oauth.validate_redirect_uri(client, 'https://chatgpt.com/connector_platform_oauth_redirect')

    scopes = mcp_oauth.normalize_scopes('memories.read conversations.read', client)
    verifier = 'a' * 64
    grant = mcp_oauth.create_or_update_grant('user-1', 'omi-chatgpt-prod', mcp_oauth.MCP_RESOURCE_URL, scopes)
    code = mcp_oauth.issue_authorization_code(
        'user-1',
        grant['id'],
        'omi-chatgpt-prod',
        'https://chatgpt.com/connector_platform_oauth_redirect',
        mcp_oauth.MCP_RESOURCE_URL,
        scopes,
        mcp_oauth.pkce_s256(verifier),
    )

    token_pair = mcp_oauth.exchange_authorization_code_for_tokens(
        code,
        'omi-chatgpt-prod',
        'https://chatgpt.com/connector_platform_oauth_redirect',
        mcp_oauth.MCP_RESOURCE_URL,
        verifier,
    )
    assert token_pair['access_token'].startswith('omi_oat_')
    assert (
        mcp_oauth.exchange_authorization_code_for_tokens(
            code,
            'omi-chatgpt-prod',
            'https://chatgpt.com/connector_platform_oauth_redirect',
            mcp_oauth.MCP_RESOURCE_URL,
            verifier,
        )
        is None
    )

    auth_context = mcp_oauth.validate_access_token(token_pair['access_token'], mcp_oauth.MCP_RESOURCE_URL)
    assert auth_context['uid'] == 'user-1'
    # First-party ChatGPT clients get the read-scope floor widened onto any
    # narrow explicit request, so a memories.read+conversations.read request
    # yields the whole floor (see test_first_party_chatgpt_narrow_scope_request_is_widened_to_read_floor).
    assert auth_context['scopes'] == sorted(mcp_oauth.CHATGPT_READ_SCOPE_FLOOR)


def test_consent_transaction_creates_grant_and_code_together():
    uid = 'atomic-consent-user'
    scopes = ['memories.read']

    grant, code = mcp_oauth.create_grant_and_authorization_code_if_allowed(
        uid,
        'omi-chatgpt-prod',
        'https://chatgpt.com/connector_platform_oauth_redirect',
        mcp_oauth.MCP_RESOURCE_URL,
        scopes,
        mcp_oauth.pkce_s256('c' * 64),
    )

    assert grant['uid'] == uid
    code_doc = mcp_oauth.db.collection('mcp_oauth_authorization_codes').document(mcp_oauth.hash_secret(code)).get()
    assert code_doc.to_dict()['grant_id'] == grant['id']

    memory_grant_doc = (
        mcp_oauth.db.collection(f'users/{uid}/memory_control').document('app_key_memory_grants').get().to_dict()
    )
    memory_grant = memory_grant_doc['grants']['mcp']['apps']['omi-chatgpt-prod']['keys'][grant['id']]
    assert memory_grant == {
        'enabled': True,
        'scopes': ['memories.read'],
        'default_read': True,
        'archive_read': False,
        'write': False,
    }

    authorization = authorize_memory_external_default_memory_read(
        build_mcp_default_memory_read_context(
            McpVerifiedAuth(
                uid=uid,
                app_id='omi-chatgpt-prod',
                key_id=grant['id'],
                scopes=tuple(scopes),
            )
        ),
        db_client=mcp_oauth.db,
    )
    assert authorization.allowed is True


def test_access_token_validation_backfills_memory_grant_for_existing_oauth_consent():
    uid = 'existing-oauth-user'
    scopes = ['memories.read', 'memories.write']
    grant = mcp_oauth.create_or_update_grant(uid, 'omi-chatgpt-prod', mcp_oauth.MCP_RESOURCE_URL, scopes)
    token_pair = mcp_oauth.issue_token_pair(grant, scopes=scopes)

    memory_grant_ref = mcp_oauth.db.collection(f'users/{uid}/memory_control').document('app_key_memory_grants')
    memory_grant_ref.set(
        {
            'grants': {
                'mcp': {
                    'apps': {
                        'other-client': {
                            'keys': {
                                'other-grant': {
                                    'enabled': False,
                                    'scopes': [],
                                    'default_read': False,
                                    'archive_read': False,
                                    'write': False,
                                }
                            }
                        }
                    }
                }
            }
        }
    )

    auth_context = mcp_oauth.validate_access_token(token_pair['access_token'], mcp_oauth.MCP_RESOURCE_URL)

    assert auth_context['grant_id'] == grant['id']
    memory_grants = memory_grant_ref.get().to_dict()['grants']['mcp']['apps']
    repaired = memory_grants['omi-chatgpt-prod']['keys'][grant['id']]
    assert repaired == {
        'enabled': True,
        'scopes': ['memories.read', 'memories.write'],
        'default_read': True,
        'archive_read': False,
        'write': True,
    }
    assert memory_grants['other-client']['keys']['other-grant']['enabled'] is False


@pytest.mark.parametrize(
    ('stored_entry', 'expected_reason'),
    [
        (
            {
                'enabled': False,
                'scopes': ['memories.read'],
                'default_read': True,
                'archive_read': False,
                'write': False,
            },
            'app_key_scope_grant_disabled',
        ),
        (
            {
                'enabled': True,
                'scopes': [],
                'default_read': False,
                'archive_read': False,
                'write': False,
            },
            'missing_persisted_scope_memories.read',
        ),
        ({'enabled': 'invalid'}, 'malformed_app_key_scope_grant'),
    ],
    ids=['disabled', 'narrowed', 'malformed'],
)
def test_access_token_backfill_never_overwrites_existing_memory_control_state(stored_entry, expected_reason):
    uid = f"controlled-oauth-{expected_reason}"
    grant = mcp_oauth.create_or_update_grant(uid, 'omi-chatgpt-prod', mcp_oauth.MCP_RESOURCE_URL, ['memories.read'])
    token_pair = mcp_oauth.issue_token_pair(grant, scopes=['memories.read'])
    memory_grant_ref = mcp_oauth.db.collection(f'users/{uid}/memory_control').document('app_key_memory_grants')
    state = memory_grant_ref.get().to_dict()
    state['grants']['mcp']['apps']['omi-chatgpt-prod']['keys'][grant['id']] = stored_entry
    memory_grant_ref.set(state)

    auth_context = mcp_oauth.validate_access_token(token_pair['access_token'], mcp_oauth.MCP_RESOURCE_URL)

    assert auth_context is not None
    persisted = memory_grant_ref.get().to_dict()
    assert persisted['grants']['mcp']['apps']['omi-chatgpt-prod']['keys'][grant['id']] == stored_entry
    authorization = authorize_memory_external_default_memory_read(
        build_mcp_default_memory_read_context(
            McpVerifiedAuth(
                uid=uid,
                app_id='omi-chatgpt-prod',
                key_id=grant['id'],
                scopes=('memories.read',),
            )
        ),
        db_client=mcp_oauth.db,
    )
    assert authorization.allowed is False
    assert authorization.reason == expected_reason


def test_access_token_backfill_does_not_repair_a_malformed_memory_control_parent():
    uid = 'malformed-memory-control-parent'
    grant = mcp_oauth.create_or_update_grant(uid, 'omi-chatgpt-prod', mcp_oauth.MCP_RESOURCE_URL, ['memories.read'])
    token_pair = mcp_oauth.issue_token_pair(grant, scopes=['memories.read'])
    memory_grant_ref = mcp_oauth.db.collection(f'users/{uid}/memory_control').document('app_key_memory_grants')
    memory_grant_ref.set({'grants': 'malformed'})

    assert mcp_oauth.validate_access_token(token_pair['access_token'], mcp_oauth.MCP_RESOURCE_URL) is not None
    assert memory_grant_ref.get().to_dict() == {'grants': 'malformed'}


def test_reconsent_does_not_reenable_a_disabled_memory_control_grant():
    uid = 'disabled-oauth-reconsent-user'
    scopes = ['memories.read']
    grant, _ = mcp_oauth.create_grant_and_authorization_code_if_allowed(
        uid,
        'omi-chatgpt-prod',
        'https://chatgpt.com/connector_platform_oauth_redirect',
        mcp_oauth.MCP_RESOURCE_URL,
        scopes,
        mcp_oauth.pkce_s256('r' * 64),
    )
    memory_grant_ref = mcp_oauth.db.collection(f'users/{uid}/memory_control').document('app_key_memory_grants')
    state = memory_grant_ref.get().to_dict()
    stored_grant = state['grants']['mcp']['apps']['omi-chatgpt-prod']['keys'][grant['id']]
    stored_grant['enabled'] = False
    memory_grant_ref.set(state)

    renewed_grant, _ = mcp_oauth.create_grant_and_authorization_code_if_allowed(
        uid,
        'omi-chatgpt-prod',
        'https://chatgpt.com/connector_platform_oauth_redirect',
        mcp_oauth.MCP_RESOURCE_URL,
        scopes,
        mcp_oauth.pkce_s256('s' * 64),
    )

    assert renewed_grant['id'] == grant['id']
    persisted = memory_grant_ref.get().to_dict()['grants']['mcp']['apps']['omi-chatgpt-prod']['keys'][grant['id']]
    assert persisted['enabled'] is False


def test_reconsent_widens_an_enabled_read_grant_when_write_is_requested():
    uid = 'oauth-reconsent-write-upgrade'
    client_id = 'omi-chatgpt-prod'
    redirect_uri = 'https://chatgpt.com/connector_platform_oauth_redirect'
    grant, _ = mcp_oauth.create_grant_and_authorization_code_if_allowed(
        uid,
        client_id,
        redirect_uri,
        mcp_oauth.MCP_RESOURCE_URL,
        ['memories.read'],
        mcp_oauth.pkce_s256('r' * 64),
    )
    memory_grant_ref = mcp_oauth.db.collection(f'users/{uid}/memory_control').document('app_key_memory_grants')
    stored = memory_grant_ref.get().to_dict()['grants']['mcp']['apps'][client_id]['keys'][grant['id']]
    assert stored['write'] is False
    assert stored['enabled'] is True

    renewed, _ = mcp_oauth.create_grant_and_authorization_code_if_allowed(
        uid,
        client_id,
        redirect_uri,
        mcp_oauth.MCP_RESOURCE_URL,
        ['memories.read', 'memories.write'],
        mcp_oauth.pkce_s256('w' * 64),
    )

    assert renewed['id'] == grant['id']
    persisted = memory_grant_ref.get().to_dict()['grants']['mcp']['apps'][client_id]['keys'][grant['id']]
    assert persisted['enabled'] is True
    assert persisted['archive_read'] is False
    assert persisted['default_read'] is True
    assert persisted['write'] is True
    assert set(persisted['scopes']) == {'memories.read', 'memories.write'}
    authorization = authorize_memory_external_default_memory_write(
        build_mcp_default_memory_write_context(
            McpVerifiedAuth(
                uid=uid,
                app_id=client_id,
                key_id=grant['id'],
                scopes=('memories.read', 'memories.write'),
            )
        ),
        db_client=mcp_oauth.db,
    )
    assert authorization.allowed is True


def test_reconsent_does_not_widen_a_disabled_grant_when_write_is_requested():
    uid = 'oauth-reconsent-disabled-no-write'
    client_id = 'omi-chatgpt-prod'
    redirect_uri = 'https://chatgpt.com/connector_platform_oauth_redirect'
    grant, _ = mcp_oauth.create_grant_and_authorization_code_if_allowed(
        uid,
        client_id,
        redirect_uri,
        mcp_oauth.MCP_RESOURCE_URL,
        ['memories.read'],
        mcp_oauth.pkce_s256('d' * 64),
    )
    memory_grant_ref = mcp_oauth.db.collection(f'users/{uid}/memory_control').document('app_key_memory_grants')
    state = memory_grant_ref.get().to_dict()
    state['grants']['mcp']['apps'][client_id]['keys'][grant['id']]['enabled'] = False
    memory_grant_ref.set(state)

    mcp_oauth.create_grant_and_authorization_code_if_allowed(
        uid,
        client_id,
        redirect_uri,
        mcp_oauth.MCP_RESOURCE_URL,
        ['memories.read', 'memories.write'],
        mcp_oauth.pkce_s256('e' * 64),
    )

    persisted = memory_grant_ref.get().to_dict()['grants']['mcp']['apps'][client_id]['keys'][grant['id']]
    assert persisted['enabled'] is False
    assert persisted['write'] is False


_MISSING = object()


@pytest.mark.parametrize(
    ('record', 'field', 'value'),
    [
        ('token', 'uid', _MISSING),
        ('token', 'uid', ''),
        ('token', 'client_id', _MISSING),
        ('token', 'client_id', 7),
        ('token', 'grant_id', _MISSING),
        ('token', 'grant_id', ''),
        ('token', 'resource', _MISSING),
        ('token', 'resource', 'https://attacker.example/mcp'),
        ('token', 'scopes', _MISSING),
        ('token', 'scopes', 'memories.read'),
        ('token', 'scopes', []),
        ('token', 'scopes', ['memories.read', 'memories.read']),
        ('token', 'scopes', ['memories.archive.read']),
        ('token', 'expires_at', _MISSING),
        ('token', 'expires_at', 'expired'),
        ('token', 'revoked_at', 'revoked'),
        ('grant', '__document__', _MISSING),
        ('grant', 'uid', _MISSING),
        ('grant', 'uid', 'other-user'),
        ('grant', 'client_id', _MISSING),
        ('grant', 'client_id', 'other-client'),
        ('grant', 'id', _MISSING),
        ('grant', 'id', 'other-grant'),
        ('grant', 'resource', _MISSING),
        ('grant', 'resource', 'https://other.example/mcp'),
        ('grant', 'scopes', _MISSING),
        ('grant', 'scopes', []),
        ('grant', 'scopes', ['conversations.read']),
        ('grant', 'status', 'revoked'),
        ('grant', 'revoked_at', 'revoked'),
        ('grant', 'expires_at', 'expired'),
    ],
)
def test_access_token_validation_rejects_malformed_or_mismatched_token_grant_pairs(record, field, value):
    uid = f'strict-token-{record}-{field}-{abs(hash(repr(value)))}'
    grant = mcp_oauth.create_or_update_grant(uid, 'omi-chatgpt-prod', mcp_oauth.MCP_RESOURCE_URL, ['memories.read'])
    token_pair = mcp_oauth.issue_token_pair(grant, scopes=['memories.read'])
    token_ref = mcp_oauth.db.collection('mcp_oauth_access_tokens').document(
        mcp_oauth.hash_secret(token_pair['access_token'])
    )
    grant_ref = mcp_oauth.db.collection('mcp_oauth_grants').document(grant['id'])
    target_ref = token_ref if record == 'token' else grant_ref

    if field == '__document__':
        target_ref.delete()
    else:
        target = target_ref.get().to_dict()
        if value is _MISSING:
            target.pop(field, None)
        elif value == 'expired':
            target[field] = mcp_oauth._now() - timedelta(seconds=1)
        elif value == 'revoked':
            target[field] = mcp_oauth._now()
        else:
            target[field] = value
        target_ref.set(target)

    assert mcp_oauth.validate_access_token(token_pair['access_token'], mcp_oauth.MCP_RESOURCE_URL) is None
    token_ref.delete()
    grant_ref.delete()
    mcp_oauth.db.collection(f'users/{uid}/memory_control').document('app_key_memory_grants').delete()


def test_oauth_memory_grant_never_carries_archive_capability():
    uid = 'oauth-no-archive-user'
    scopes = ['memories.read', 'memories.write']
    grant = mcp_oauth.create_or_update_grant(uid, 'omi-chatgpt-prod', mcp_oauth.MCP_RESOURCE_URL, scopes)
    token_pair = mcp_oauth.issue_token_pair(grant, scopes=scopes)

    auth_context = mcp_oauth.validate_access_token(token_pair['access_token'], mcp_oauth.MCP_RESOURCE_URL)
    persisted = (
        mcp_oauth.db.collection(f'users/{uid}/memory_control')
        .document('app_key_memory_grants')
        .get()
        .to_dict()['grants']['mcp']['apps']['omi-chatgpt-prod']['keys'][grant['id']]
    )

    assert auth_context is not None
    assert auth_context['scopes'] == scopes
    assert persisted['archive_read'] is False
    authorization = authorize_memory_external_default_memory_read(
        build_mcp_default_memory_read_context(
            McpVerifiedAuth(
                uid=uid,
                app_id='omi-chatgpt-prod',
                key_id=grant['id'],
                scopes=tuple(auth_context['scopes']),
            )
        ),
        db_client=mcp_oauth.db,
    )
    assert authorization.allowed is True
    assert authorization.policy.archive_capability is False


def test_consent_transaction_rejects_deletion_marker_without_oauth_writes():
    uid = 'deleting-consent-user'
    mcp_oauth.db.collection('account_deletions').document(uid).set({'wipe_status': 'pending'})

    with pytest.raises(mcp_oauth.AccountDeletionAccessBlocked):
        mcp_oauth.create_grant_and_authorization_code_if_allowed(
            uid,
            'omi-chatgpt-prod',
            'https://chatgpt.com/connector_platform_oauth_redirect',
            mcp_oauth.MCP_RESOURCE_URL,
            ['memories.read'],
            mcp_oauth.pkce_s256('d' * 64),
        )

    assert all(doc['uid'] != uid for doc in mcp_oauth.db.collection('mcp_oauth_grants')._docs.values())
    assert all(doc['uid'] != uid for doc in mcp_oauth.db.collection('mcp_oauth_authorization_codes')._docs.values())


def test_public_client_uses_pkce_without_shared_secret():
    client = mcp_oauth.get_client('omi-mcp-public')
    assert client['token_endpoint_auth_method'] == 'none'
    assert mcp_oauth.verify_client_auth(client, None)
    assert not mcp_oauth.verify_client_auth(client, 'unexpected-secret')
    assert mcp_oauth.validate_redirect_uri(client, 'https://chatgpt.com/connector_platform_oauth_redirect')

    scopes = mcp_oauth.normalize_scopes('memories.read', client)
    verifier = 'b' * 64
    grant = mcp_oauth.create_or_update_grant('user-public', 'omi-mcp-public', mcp_oauth.MCP_RESOURCE_URL, scopes)
    code = mcp_oauth.issue_authorization_code(
        'user-public',
        grant['id'],
        'omi-mcp-public',
        'https://chatgpt.com/connector_platform_oauth_redirect',
        mcp_oauth.MCP_RESOURCE_URL,
        scopes,
        mcp_oauth.pkce_s256(verifier),
    )

    token_pair = mcp_oauth.exchange_authorization_code_for_tokens(
        code,
        'omi-mcp-public',
        'https://chatgpt.com/connector_platform_oauth_redirect',
        mcp_oauth.MCP_RESOURCE_URL,
        verifier,
    )
    assert token_pair['access_token'].startswith('omi_oat_')
    assert (
        mcp_oauth.validate_access_token(token_pair['access_token'], mcp_oauth.MCP_RESOURCE_URL)['uid'] == 'user-public'
    )


def test_dynamic_public_client_persists_exact_redirects_and_uses_pkce():
    redirect_uri = 'https://accounts.google.com/gemini-oauth-cb'

    registered = mcp_oauth.register_dynamic_public_client('Gemini Spark', [redirect_uri, redirect_uri])
    loaded = mcp_oauth.get_client(registered['id'])

    assert registered['id'].startswith('omi-dcr-')
    assert loaded['registration_mode'] == 'dynamic_public_pkce'
    assert loaded['allowed_redirect_uris'] == [redirect_uri]
    assert mcp_oauth.verify_client_auth(loaded, None)
    assert mcp_oauth.validate_redirect_uri(loaded, redirect_uri)
    assert not mcp_oauth.validate_redirect_uri(loaded, 'https://attacker.example/callback')


def test_dynamic_client_name_is_sanitized_and_suffixed_with_redirect_host():
    # Bidi override + zero-width chars must not survive, and a self-chosen
    # "ChatGPT" must not be stored as exactly the connector's name.
    registered = mcp_oauth.register_dynamic_public_client(
        '\u202eChat\u200bGPT\u202c', ['https://attacker.example/callback']
    )
    loaded = mcp_oauth.get_client(registered['id'])

    assert loaded['name'] == 'ChatGPT (attacker.example)'
    assert loaded['name'] != 'ChatGPT'
    assert not any(unicodedata.category(ch).startswith('C') for ch in loaded['name'])


def test_dynamic_client_name_of_only_control_characters_is_rejected():
    with pytest.raises(mcp_oauth.DynamicClientMetadataError):
        mcp_oauth.register_dynamic_public_client('\u202e\u200b', ['https://attacker.example/callback'])


@pytest.mark.parametrize(
    'redirect_uri',
    [
        'http://example.com/callback',
        'https://user:password@example.com/callback',
        'https://example.com/callback#fragment',
        'custom-scheme://callback',
    ],
)
def test_dynamic_public_client_rejects_unsafe_redirects(redirect_uri):
    with pytest.raises(ValueError, match='redirect_uri'):
        mcp_oauth.register_dynamic_public_client('Unsafe client', [redirect_uri])


def test_dynamic_public_client_allows_native_loopback_redirect():
    redirect_uri = 'http://127.0.0.1:49152/oauth/callback'
    registered = mcp_oauth.register_dynamic_public_client('Native client', [redirect_uri])

    assert mcp_oauth.validate_redirect_uri(registered, redirect_uri)


def test_dynamic_public_client_allows_localhost_redirect():
    redirect_uri = 'http://localhost:49152/oauth/callback'
    registered = mcp_oauth.register_dynamic_public_client('Local client', [redirect_uri])

    assert mcp_oauth.validate_redirect_uri(registered, redirect_uri)


class _Clock:
    """Controllable replacement for ``mcp_oauth._now``."""

    def __init__(self):
        from datetime import datetime, timezone

        self.now = datetime(2026, 11, 17, 5, 0, tzinfo=timezone.utc)

    def __call__(self):
        return self.now

    def advance(self, **delta):
        self.now = self.now + timedelta(**delta)


@pytest.fixture
def dcr_clock(monkeypatch):
    clock = _Clock()
    monkeypatch.setattr(mcp_oauth, '_now', clock)
    return clock


def _dynamic_client_docs():
    docs = mcp_oauth.db.collection('mcp_oauth_clients')._docs
    return {doc_id: data for doc_id, data in docs.items() if doc_id.startswith('omi-dcr-')}


def test_dynamic_registration_is_idempotent_for_identical_metadata(dcr_clock):
    before = set(_dynamic_client_docs())
    redirects = ['https://dedupe.example/cb', 'http://127.0.0.1:49152/cb']

    first = mcp_oauth.register_dynamic_public_client('Dedupe client', redirects, ['authorization_code'])
    dcr_clock.advance(hours=1)
    again = mcp_oauth.register_dynamic_public_client('Dedupe client', list(reversed(redirects)), None)

    assert first['reused'] is False
    assert again['reused'] is True
    assert again['id'] == first['id']
    assert again['created_at'] == first['created_at']
    assert set(_dynamic_client_docs()) - before == {first['id']}
    # Re-registration extends the unused-client window from the latest call.
    assert again['expires_at'] == dcr_clock.now + timedelta(hours=mcp_oauth.DYNAMIC_CLIENT_UNUSED_TTL_HOURS)
    assert mcp_oauth.get_client(first['id'])['expires_at'] == again['expires_at']


@pytest.mark.parametrize(
    'name, redirects, grant_types',
    [
        ('Other name', ['https://dedupe-variant.example/cb'], None),
        ('Variant client', ['https://dedupe-variant.example/other'], None),
        ('Variant client', ['https://dedupe-variant.example/cb'], ['authorization_code', 'refresh_token']),
    ],
)
def test_dynamic_registration_with_different_metadata_gets_new_client(dcr_clock, name, redirects, grant_types):
    base = mcp_oauth.register_dynamic_public_client('Variant client', ['https://dedupe-variant.example/cb'], None)

    variant = mcp_oauth.register_dynamic_public_client(name, redirects, grant_types)

    assert variant['reused'] is False
    assert variant['id'] != base['id']


def test_dynamic_registration_never_reuses_disabled_client(dcr_clock):
    first = mcp_oauth.register_dynamic_public_client('Disabled client', ['https://disabled.example/cb'])
    mcp_oauth.db.collection('mcp_oauth_clients').document(first['id']).update({'disabled_at': dcr_clock.now})

    again = mcp_oauth.register_dynamic_public_client('Disabled client', ['https://disabled.example/cb'])

    assert again['reused'] is False
    assert again['id'] != first['id']


def test_unused_dynamic_client_expires_and_is_not_revived(dcr_clock):
    first = mcp_oauth.register_dynamic_public_client('Expiring client', ['https://expiring.example/cb'])
    assert mcp_oauth.get_client(first['id']) is not None

    dcr_clock.advance(hours=mcp_oauth.DYNAMIC_CLIENT_UNUSED_TTL_HOURS, seconds=1)

    assert mcp_oauth.get_client(first['id']) is None
    again = mcp_oauth.register_dynamic_public_client('Expiring client', ['https://expiring.example/cb'])
    assert again['reused'] is False
    assert again['id'] != first['id']
    assert mcp_oauth.get_client(again['id']) is not None
    assert mcp_oauth.get_client(first['id']) is None


def test_dynamic_client_without_timestamps_fails_closed(dcr_clock):
    mcp_oauth.db.collection('mcp_oauth_clients').document('omi-dcr-legacy-no-dates').set(
        {
            'id': 'omi-dcr-legacy-no-dates',
            'registration_mode': 'dynamic_public_pkce',
            'allowed_redirect_uris': ['https://legacy.example/cb'],
            'token_endpoint_auth_method': 'none',
        }
    )

    assert mcp_oauth.get_client('omi-dcr-legacy-no-dates') is None


def test_operator_clients_never_expire(dcr_clock):
    mcp_oauth.db.collection('mcp_oauth_clients').document('operator-client').set(
        {'id': 'operator-client', 'registration_mode': 'firestore', 'token_endpoint_auth_method': 'none'}
    )
    dcr_clock.advance(days=10_000)

    assert mcp_oauth.get_client('operator-client') is not None


def test_used_dynamic_client_slides_expiry_with_throttled_writes(dcr_clock):
    client = mcp_oauth.register_dynamic_public_client('Used client', ['https://used.example/cb'])
    registrations = mcp_oauth.db.collection(mcp_oauth.DYNAMIC_CLIENT_REGISTRATIONS_COLLECTION)._docs
    dcr_clock.advance(hours=2)

    assert mcp_oauth.touch_dynamic_client(mcp_oauth.get_client(client['id'])) is True
    idle_expiry = dcr_clock.now + timedelta(days=mcp_oauth.DYNAMIC_CLIENT_IDLE_TTL_DAYS)
    loaded = mcp_oauth.get_client(client['id'])
    assert loaded['expires_at'] == idle_expiry
    assert loaded['last_used_at'] == dcr_clock.now
    assert registrations[client['registration_fingerprint']]['expires_at'] == idle_expiry

    dcr_clock.advance(hours=1)
    assert mcp_oauth.touch_dynamic_client(mcp_oauth.get_client(client['id'])) is False
    assert mcp_oauth.get_client(client['id'])['expires_at'] == idle_expiry

    # Well past the unused TTL but inside the idle TTL, the client still resolves.
    dcr_clock.advance(days=mcp_oauth.DYNAMIC_CLIENT_IDLE_TTL_DAYS - 1)
    assert mcp_oauth.get_client(client['id']) is not None
    dcr_clock.advance(days=2)
    assert mcp_oauth.get_client(client['id']) is None


def test_touch_ignores_operator_clients(dcr_clock):
    assert mcp_oauth.touch_dynamic_client(mcp_oauth.get_client('omi-claude-prod')) is False


def test_delete_user_oauth_credentials_removes_unconsumed_authorization_codes():
    grant = mcp_oauth.create_or_update_grant(
        'deleted-user', 'omi-chatgpt-prod', mcp_oauth.MCP_RESOURCE_URL, ['memories.read']
    )
    mcp_oauth.issue_authorization_code(
        'deleted-user',
        grant['id'],
        'omi-chatgpt-prod',
        'https://chatgpt.com/connector_platform_oauth_redirect',
        mcp_oauth.MCP_RESOURCE_URL,
        ['memories.read'],
        mcp_oauth.pkce_s256('d' * 64),
    )
    mcp_oauth.issue_authorization_code(
        'other-user',
        'other-grant',
        'omi-chatgpt-prod',
        'https://chatgpt.com/connector_platform_oauth_redirect',
        mcp_oauth.MCP_RESOURCE_URL,
        ['memories.read'],
        mcp_oauth.pkce_s256('e' * 64),
    )

    mcp_oauth.delete_user_oauth_credentials('deleted-user')

    codes = mcp_oauth.db.collection('mcp_oauth_authorization_codes')._docs
    assert all(code['uid'] != 'deleted-user' for code in codes.values())
    assert any(code['uid'] == 'other-user' for code in codes.values())


def test_chatgpt_prod_client_uses_public_pkce_exchange(monkeypatch):
    redirect_uri = 'https://chatgpt.com/connector/oauth/omi-review-smoke/callback'
    monkeypatch.setenv('MCP_OAUTH_CHATGPT_CLIENT_ID', 'omi-chatgpt-prod')
    monkeypatch.setenv('MCP_OAUTH_CHATGPT_CLIENT_SECRET', 'configured-but-not-sent-by-chatgpt')
    monkeypatch.setenv('MCP_OAUTH_CHATGPT_REDIRECT_URIS', 'https://chatgpt.com/connector_platform_oauth_redirect')
    monkeypatch.delenv('MCP_OAUTH_CHATGPT_TOKEN_AUTH_METHOD', raising=False)
    monkeypatch.setattr(mcp_oauth, 'DEFAULT_CLIENT_ID', 'omi-chatgpt-prod')

    client = mcp_oauth.get_client('omi-chatgpt-prod')
    assert client['token_endpoint_auth_method'] == 'none'
    assert mcp_oauth.verify_client_auth(client, None)
    assert not mcp_oauth.verify_client_auth(client, 'unexpected-secret')
    assert mcp_oauth.validate_redirect_uri(client, redirect_uri)

    scopes = mcp_oauth.normalize_scopes(
        (
            'memories.read memories.write conversations.read action_items.read action_items.write '
            'goals.read chat.read screen_activity.read people.read'
        ),
        client,
    )
    verifier = 'c' * 64
    grant = mcp_oauth.create_or_update_grant('chatgpt-reviewer', 'omi-chatgpt-prod', mcp_oauth.MCP_RESOURCE_URL, scopes)
    code = mcp_oauth.issue_authorization_code(
        'chatgpt-reviewer',
        grant['id'],
        'omi-chatgpt-prod',
        redirect_uri,
        mcp_oauth.MCP_RESOURCE_URL,
        scopes,
        mcp_oauth.pkce_s256(verifier),
    )

    token_pair = mcp_oauth.exchange_authorization_code_for_tokens(
        code, 'omi-chatgpt-prod', redirect_uri, mcp_oauth.MCP_RESOURCE_URL, verifier
    )
    assert token_pair['access_token'].startswith('omi_oat_')
    assert token_pair['scope'] == ' '.join(scopes)


def test_chatgpt_dev_client_uses_public_pkce_exchange(monkeypatch):
    redirect_uri = 'https://chatgpt.com/connector/oauth/dev-test'
    monkeypatch.setenv('MCP_OAUTH_CHATGPT_CLIENT_ID', 'omi')
    monkeypatch.setenv('MCP_OAUTH_CHATGPT_CLIENT_SECRET', 'legacy-dev-secret')
    monkeypatch.setenv('MCP_OAUTH_CHATGPT_REDIRECT_URIS', redirect_uri)
    monkeypatch.delenv('MCP_OAUTH_PUBLIC_REDIRECT_URIS', raising=False)
    monkeypatch.delenv('MCP_OAUTH_CHATGPT_TOKEN_AUTH_METHOD', raising=False)
    monkeypatch.setattr(mcp_oauth, 'DEFAULT_CLIENT_ID', 'omi')

    client = mcp_oauth.get_client('omi-chatgpt-dev')
    assert client is not None
    assert client['token_endpoint_auth_method'] == 'none'
    assert mcp_oauth.verify_client_auth(client, None)
    assert not mcp_oauth.verify_client_auth(client, 'unexpected-secret')
    assert mcp_oauth.validate_redirect_uri(client, redirect_uri)


def test_chatgpt_prod_client_is_registered_without_legacy_env_override():
    client = mcp_oauth.get_client('omi-chatgpt-prod')

    assert client['id'] == 'omi-chatgpt-prod'
    assert client['token_endpoint_auth_method'] == 'none'
    assert mcp_oauth.verify_client_auth(client, None)
    assert mcp_oauth.validate_redirect_uri(client, 'https://chatgpt.com/connector_platform_oauth_redirect')
    assert mcp_oauth.validate_redirect_uri(client, 'https://chatgpt.com/connector/oauth/omi-review-smoke/callback')


def test_chatgpt_prod_redirect_prefix_rejects_bypass_attempts(monkeypatch):
    monkeypatch.setenv('MCP_OAUTH_CHATGPT_CLIENT_ID', 'omi-chatgpt-prod')
    monkeypatch.setenv('MCP_OAUTH_CHATGPT_REDIRECT_URIS', 'https://chatgpt.com/connector_platform_oauth_redirect')
    monkeypatch.delenv('MCP_OAUTH_CHATGPT_TOKEN_AUTH_METHOD', raising=False)
    monkeypatch.setattr(mcp_oauth, 'DEFAULT_CLIENT_ID', 'omi-chatgpt-prod')

    client = mcp_oauth.get_client('omi-chatgpt-prod')
    assert mcp_oauth.validate_redirect_uri(client, 'https://chatgpt.com/connector/oauth/omi-review-smoke/callback')
    assert not mcp_oauth.validate_redirect_uri(
        client, 'https://chatgpt.com/connector/oauth/omi-review-smoke/callback?next=x'
    )
    assert not mcp_oauth.validate_redirect_uri(
        client, 'https://chatgpt.com/connector/oauth/omi-review-smoke/callback#token'
    )
    assert not mcp_oauth.validate_redirect_uri(client, 'http://chatgpt.com/connector/oauth/omi-review-smoke/callback')
    assert not mcp_oauth.validate_redirect_uri(
        client, 'https://chatgpt.com.evil.test/connector/oauth/omi-review-smoke/callback'
    )
    assert not mcp_oauth.validate_redirect_uri(client, 'https://chatgpt.com/connector/oauthish/omi-review-smoke')
    assert not mcp_oauth.validate_redirect_uri(client, 'https://chatgpt.com/connector/oauth/./callback')
    assert not mcp_oauth.validate_redirect_uri(client, 'https://chatgpt.com/connector/oauth/../callback')
    assert not mcp_oauth.validate_redirect_uri(client, 'https://chatgpt.com/connector/oauth/%2e%2e/callback')
    assert not mcp_oauth.validate_redirect_uri(client, 'https://chatgpt.com/connector/oauth/%2F/callback')


def test_chatgpt_prod_configured_client_keeps_dynamic_connector_callback_prefix():
    collection = mcp_oauth.db.collection('mcp_oauth_clients')
    original_docs = dict(collection._docs)
    try:
        collection.document('omi-chatgpt-prod').set(
            {
                'id': 'omi-chatgpt-prod',
                'name': 'ChatGPT',
                'allowed_redirect_uris': ['https://chatgpt.com/connector/oauth/OUbdUMlL15Ct'],
                'allowed_resources': [mcp_oauth.MCP_RESOURCE_URL],
                'allowed_scopes': mcp_oauth.SUPPORTED_SCOPES,
                'token_endpoint_auth_method': 'none',
                'client_secret_hash': '',
            }
        )

        client = mcp_oauth.get_client('omi-chatgpt-prod')

        assert mcp_oauth.validate_redirect_uri(client, 'https://chatgpt.com/connector/oauth/new-custom-app-id')
        assert mcp_oauth.validate_resource(client, mcp_oauth.MCP_RESOURCE_URL)
        assert mcp_oauth.validate_resource(client, mcp_oauth.BETA_MCP_RESOURCE_URL)
        assert not mcp_oauth.validate_resource(client, 'https://attacker.example/v1/mcp/sse')
        assert not mcp_oauth.validate_redirect_uri(client, 'https://chatgpt.com/connector/oauth/new-custom-app-id?x=1')
        assert not mcp_oauth.validate_redirect_uri(
            client, 'https://chatgpt.com.evil.test/connector/oauth/new-custom-app-id'
        )
    finally:
        collection._docs = original_docs


def test_claude_prod_client_is_registered_for_cloud_connector_callback():
    client = mcp_oauth.get_client('omi-claude-prod')

    assert client['id'] == 'omi-claude-prod'
    assert client['token_endpoint_auth_method'] == 'none'
    assert mcp_oauth.verify_client_auth(client, None)
    assert not mcp_oauth.verify_client_auth(client, 'unexpected-secret')
    assert mcp_oauth.validate_resource(client, mcp_oauth.BETA_MCP_RESOURCE_URL)
    assert mcp_oauth.validate_redirect_uri(client, 'https://claude.ai/api/mcp/auth_callback')
    assert not mcp_oauth.validate_redirect_uri(client, 'https://claude.ai/api/mcp/auth_callback?next=x')
    assert not mcp_oauth.validate_redirect_uri(client, 'https://example.com/api/mcp/auth_callback')


def test_muse_client_is_builtin_public_read_only_with_meta_callback():
    client = mcp_oauth.get_client('meta-muse')

    assert client['id'] == 'meta-muse'
    assert client['name'] == 'Muse (Meta)'
    assert client['token_endpoint_auth_method'] == 'none'
    assert mcp_oauth.verify_client_auth(client, None)
    assert not mcp_oauth.verify_client_auth(client, 'unexpected-secret')
    assert mcp_oauth.validate_resource(client, mcp_oauth.MCP_RESOURCE_URL)
    assert mcp_oauth.validate_redirect_uri(client, 'https://agent.meta.ai/api/hatch/oauth/callback')
    assert not mcp_oauth.validate_redirect_uri(client, 'https://agent.meta.ai/api/hatch/oauth/callback/x')
    assert not mcp_oauth.validate_redirect_uri(client, 'https://evil.example/api/hatch/oauth/callback')
    read = 'memories.read conversations.read action_items.read goals.read'
    assert mcp_oauth.normalize_scopes(read, client) == sorted(read.split())
    with pytest.raises(ValueError):
        mcp_oauth.normalize_scopes('memories.read memories.write', client)


def test_disabled_muse_document_falls_back_to_the_builtin_client():
    collection = mcp_oauth.db.collection('mcp_oauth_clients')
    original_docs = dict(collection._docs)
    try:
        collection.document('meta-muse').set(
            {
                'id': 'meta-muse',
                'name': 'Muse (manual)',
                'allowed_redirect_uris': ['https://agent.meta.ai/api/hatch/oauth/callback'],
                'token_endpoint_auth_method': 'none',
                'disabled_at': '2026-12-06T00:00:00Z',
            }
        )
        client = mcp_oauth.get_client('meta-muse')
        assert client['name'] == 'Muse (Meta)'
        assert not client.get('disabled_at')
        assert mcp_oauth.validate_redirect_uri(client, 'https://agent.meta.ai/api/hatch/oauth/callback')
    finally:
        collection._docs.clear()
        collection._docs.update(original_docs)


@pytest.mark.parametrize(
    ('registered', 'requested', 'allowed'),
    [
        ('http://localhost/callback', 'http://localhost:56911/callback', True),
        ('http://127.0.0.1/callback', 'http://127.0.0.1:62577/callback', True),
        ('http://[::1]/callback', 'http://[::1]:5000/callback', True),
        ('http://localhost:8080/callback', 'http://localhost:9090/callback', True),
        ('http://localhost/callback', 'http://localhost:56911/other', False),
        ('http://localhost/callback', 'http://localhost:56911/callback?next=x', False),
        ('http://localhost/callback', 'http://127.0.0.1:56911/callback', False),
        ('http://localhost/callback', 'https://localhost:56911/callback', False),
        ('http://localhost/callback', 'http://user@localhost:56911/callback', False),
        ('https://app.example.com/callback', 'https://app.example.com:8443/callback', False),
        ('http://app.example.com/callback', 'http://app.example.com:8080/callback', False),
    ],
)
def test_loopback_redirect_ignores_port_only(registered, requested, allowed):
    """RFC 8252 section 7.3: native apps listen on a random loopback port."""
    client = {'allowed_redirect_uris': [registered], 'allowed_redirect_uri_prefixes': []}
    assert mcp_oauth.validate_redirect_uri(client, requested) is allowed


def test_chatgpt_token_auth_method_env_can_force_confidential_client(monkeypatch):
    monkeypatch.setenv('MCP_OAUTH_CHATGPT_CLIENT_ID', 'omi-chatgpt-prod')
    monkeypatch.setenv('MCP_OAUTH_CHATGPT_CLIENT_SECRET', 'client-secret')
    monkeypatch.setenv('MCP_OAUTH_CHATGPT_TOKEN_AUTH_METHOD', 'client_secret_post')
    monkeypatch.setattr(mcp_oauth, 'DEFAULT_CLIENT_ID', 'omi-chatgpt-prod')

    client = mcp_oauth.get_client('omi-chatgpt-prod')
    assert client['token_endpoint_auth_method'] == 'client_secret_post'
    assert mcp_oauth.verify_client_auth(client, 'client-secret')
    assert not mcp_oauth.verify_client_auth(client, None)


def test_public_client_rejects_unregistered_redirect_uri():
    client = mcp_oauth.get_client('omi-mcp-public')
    assert not mcp_oauth.validate_redirect_uri(client, 'https://example.com/oauth/callback')


def test_public_client_refresh_token_rotates_without_shared_secret():
    client = mcp_oauth.get_client('omi-mcp-public')
    assert mcp_oauth.verify_client_auth(client, None)

    scopes = ['memories.read']
    grant = mcp_oauth.create_or_update_grant(
        'user-public-refresh', 'omi-mcp-public', mcp_oauth.MCP_RESOURCE_URL, scopes
    )
    first_pair = mcp_oauth.issue_token_pair(grant, scopes=scopes)

    second_pair = mcp_oauth.rotate_refresh_token(
        first_pair['refresh_token'], 'omi-mcp-public', mcp_oauth.MCP_RESOURCE_URL
    )
    assert second_pair['refresh_token'] != first_pair['refresh_token']
    assert (
        mcp_oauth.rotate_refresh_token(first_pair['refresh_token'], 'other-client', mcp_oauth.MCP_RESOURCE_URL) is None
    )


def test_generic_env_client_registry_supports_additional_connectors(monkeypatch):
    monkeypatch.setenv(
        'MCP_OAUTH_CLIENTS_JSON',
        json.dumps(
            [
                {
                    'client_id': 'claude-test',
                    'client_type': 'public',
                    'redirect_uris': ['https://claude.ai/api/mcp/auth_callback'],
                    'scopes': ['memories.read'],
                }
            ]
        ),
    )

    client = mcp_oauth.get_client('claude-test')
    assert client['token_endpoint_auth_method'] == 'none'
    assert client['allowed_scopes'] == ['memories.read']
    assert mcp_oauth.validate_redirect_uri(client, 'https://claude.ai/api/mcp/auth_callback')
    assert not mcp_oauth.validate_redirect_uri(client, 'https://chatgpt.com/connector_platform_oauth_redirect')


def test_generic_env_client_registry_supports_redirect_uri_prefixes(monkeypatch):
    monkeypatch.setenv(
        'MCP_OAUTH_CLIENTS_JSON',
        json.dumps(
            [
                {
                    'client_id': 'connector-prefix-test',
                    'client_type': 'public',
                    'redirect_uri_prefixes': ['https://chatgpt.com/connector/oauth/'],
                    'scopes': ['memories.read'],
                }
            ]
        ),
    )

    client = mcp_oauth.get_client('connector-prefix-test')
    assert mcp_oauth.validate_redirect_uri(client, 'https://chatgpt.com/connector/oauth/user-connector')
    assert not mcp_oauth.validate_redirect_uri(client, 'https://chatgpt.com/connector/oauth')
    assert not mcp_oauth.validate_redirect_uri(client, 'https://chatgpt.com/connector/oauth/')
    assert not mcp_oauth.validate_redirect_uri(client, 'https://chatgpt.com/connector/oauth/user-connector?code=1')
    assert not mcp_oauth.validate_redirect_uri(client, 'https://chatgpt.com/connector/oauth//user-connector')
    assert not mcp_oauth.validate_redirect_uri(client, 'https://chatgpt.com/connector/oauth/../evil')
    assert not mcp_oauth.validate_redirect_uri(client, 'https://chatgpt.com/connector/oauth/%2e%2e/evil')
    assert not mcp_oauth.validate_redirect_uri(client, 'https://chatgpt.com/connector/oauth/%2F/evil')
    assert not mcp_oauth.validate_redirect_uri(client, 'https://chatgpt.com/connector/oauthish/user-connector')


def test_generic_env_client_rejects_string_public_flag(monkeypatch):
    monkeypatch.setenv(
        'MCP_OAUTH_CLIENTS_JSON',
        json.dumps(
            [
                {
                    'client_id': 'misconfigured-public',
                    'public': 'false',
                    'redirect_uris': ['https://example.com/callback'],
                }
            ]
        ),
    )

    assert mcp_oauth.get_client('misconfigured-public') is None


def test_default_clients_can_request_all_supported_tool_scopes():
    requested_scopes = ' '.join(
        [
            'memories.read',
            'memories.write',
            'conversations.read',
            'action_items.read',
            'action_items.write',
            'goals.read',
            'chat.read',
            'screen_activity.read',
            'people.read',
            'people.rename',
            'people.cleanup',
        ]
    )

    assert mcp_oauth.normalize_scopes(requested_scopes, mcp_oauth.get_client('omi-chatgpt-prod')) == sorted(
        requested_scopes.split()
    )
    assert mcp_oauth.normalize_scopes(requested_scopes, mcp_oauth.get_client('omi-mcp-public')) == sorted(
        requested_scopes.split()
    )


def test_legacy_omi_client_id_is_not_registered_by_default():
    assert mcp_oauth.get_client('omi') is None


def test_refresh_token_rotates_and_old_refresh_reuse_revokes_grant():
    scopes = ['memories.read']
    grant = mcp_oauth.create_or_update_grant('user-2', 'omi-chatgpt-prod', mcp_oauth.MCP_RESOURCE_URL, scopes)
    first_pair = mcp_oauth.issue_token_pair(grant, scopes=scopes)

    second_pair = mcp_oauth.rotate_refresh_token(
        first_pair['refresh_token'], 'omi-chatgpt-prod', mcp_oauth.MCP_RESOURCE_URL
    )
    assert second_pair['refresh_token'] != first_pair['refresh_token']
    assert mcp_oauth.validate_access_token(second_pair['access_token'], mcp_oauth.MCP_RESOURCE_URL)['uid'] == 'user-2'

    mcp_oauth.db.collection('mcp_oauth_refresh_tokens').document(
        mcp_oauth.hash_secret(first_pair['refresh_token'])
    ).update({'used_at': mcp_oauth._now() - timedelta(minutes=10)})
    outcomes = []
    assert (
        mcp_oauth.rotate_refresh_token(
            first_pair['refresh_token'], 'omi-chatgpt-prod', mcp_oauth.MCP_RESOURCE_URL, on_outcome=outcomes.append
        )
        is None
    )
    assert outcomes == ['replay_revoked']
    revoked = mcp_oauth.db.collection('mcp_oauth_grants').document(grant['id']).get().to_dict()
    assert revoked['replay_detected'] is True
    assert revoked['status'] == 'revoked'
    assert mcp_oauth.validate_access_token(second_pair['access_token'], mcp_oauth.MCP_RESOURCE_URL) is None

    new_grant = mcp_oauth.create_or_update_grant('user-2', 'omi-chatgpt-prod', mcp_oauth.MCP_RESOURCE_URL, scopes)
    assert new_grant['id'] != grant['id']
    assert (
        mcp_oauth.rotate_refresh_token(second_pair['refresh_token'], 'omi-chatgpt-prod', mcp_oauth.MCP_RESOURCE_URL)
        is None
    )


def _install_rotation_commit_failures(monkeypatch, errors):
    """Exercise the real SDK decorator with atomic, read-before-write commits."""
    transactions = []
    sleeps = []

    class CommitTransaction:
        _read_only = False

        def __init__(self, max_attempts):
            self._max_attempts = max_attempts
            self._id = None
            self.writes = []

        def _clean_up(self):
            self._id = None

        def _begin(self, retry_id=None):
            assert retry_id is None  # Every attempt starts a new transaction.
            self._id = str(len(transactions)).encode()

        def set(self, ref, data, merge=False):
            self.writes.append(lambda: ref.set(data, merge=merge))

        def update(self, ref, data):
            self.writes.append(lambda: ref.update(data))

        def _commit(self):
            if errors:
                raise errors.pop(0)
            for write in self.writes:
                write()

        def _rollback(self):
            self.writes.clear()

    original_get = _DocReference.get

    def strict_get(ref, transaction=None, **kwargs):
        if transaction is not None:
            assert not transaction.writes, 'Firestore forbids reads after writes'
        return original_get(ref, transaction=transaction, **kwargs)

    def fresh_transaction(*, max_attempts=1):
        assert max_attempts == 1
        transaction = CommitTransaction(max_attempts)
        transactions.append(transaction)
        return transaction

    monkeypatch.setattr(_DocReference, 'get', strict_get)
    monkeypatch.setattr(mcp_oauth.db, 'transaction', fresh_transaction)
    monkeypatch.setattr(mcp_oauth, '_typed_transactional', transactional)
    monkeypatch.setattr(mcp_oauth.time, 'sleep', sleeps.append)
    return transactions, sleeps


_TRANSIENT_ROTATION_ERRORS = [
    InvalidArgument('The referenced transaction has expired or is no longer valid.'),
    Aborted('contention'),
    ServiceUnavailable('unavailable'),
    DeadlineExceeded('deadline'),
]


@pytest.mark.parametrize('error', _TRANSIENT_ROTATION_ERRORS, ids=lambda error: type(error).__name__)
def test_refresh_rotation_retries_failed_commit_with_fresh_transaction(monkeypatch, error):
    grant = mcp_oauth.create_or_update_grant(
        'retry-user', 'omi-chatgpt-prod', mcp_oauth.MCP_RESOURCE_URL, ['memories.read']
    )
    first = mcp_oauth.issue_token_pair(grant, scopes=['memories.read'])
    transactions, sleeps = _install_rotation_commit_failures(monkeypatch, [error])
    outcomes = []

    rotated = mcp_oauth.rotate_refresh_token(
        first['refresh_token'], 'omi-chatgpt-prod', None, on_outcome=outcomes.append
    )

    assert len(transactions) == 2
    assert transactions[0] is not transactions[1]
    assert sleeps == [0.1]
    assert outcomes == ['rotated']
    assert mcp_oauth.validate_access_token(rotated['access_token'])['grant_id'] == grant['id']


@pytest.mark.parametrize('error', _TRANSIENT_ROTATION_ERRORS, ids=lambda error: type(error).__name__)
def test_refresh_rotation_transient_exhaustion_raises_unavailable(monkeypatch, error):
    grant = mcp_oauth.create_or_update_grant(
        'exhaust-user', 'omi-chatgpt-prod', mcp_oauth.MCP_RESOURCE_URL, ['memories.read']
    )
    first = mcp_oauth.issue_token_pair(grant, scopes=['memories.read'])
    transactions, sleeps = _install_rotation_commit_failures(monkeypatch, [error] * 3)
    outcomes = []

    with pytest.raises(mcp_oauth.RefreshRotationUnavailable):
        mcp_oauth.rotate_refresh_token(first['refresh_token'], 'omi-chatgpt-prod', None, on_outcome=outcomes.append)

    assert len(transactions) == 3
    assert len({id(transaction) for transaction in transactions}) == 3
    assert sleeps == [0.1, 0.3]
    assert outcomes == []
    old = mcp_oauth.db.collection('mcp_oauth_refresh_tokens').document(mcp_oauth.hash_secret(first['refresh_token']))
    assert old.get().to_dict()['used_at'] is None
    assert mcp_oauth.get_active_grant(grant['id']) is not None


@pytest.mark.parametrize('error', [InvalidArgument('invalid document'), ValueError('invalid transaction input')])
def test_refresh_rotation_does_not_retry_permanent_errors(monkeypatch, error):
    grant = mcp_oauth.create_or_update_grant(
        'permanent-user', 'omi-chatgpt-prod', mcp_oauth.MCP_RESOURCE_URL, ['memories.read']
    )
    first = mcp_oauth.issue_token_pair(grant, scopes=['memories.read'])
    transactions, sleeps = _install_rotation_commit_failures(monkeypatch, [error])
    with pytest.raises(type(error)):
        mcp_oauth.rotate_refresh_token(first['refresh_token'], 'omi-chatgpt-prod', None)
    assert len(transactions) == 1
    assert sleeps == []


def test_refresh_replay_grace_reissues_valid_pair_without_extending_window(caplog):
    # Claude's client has no implied scopes, so an explicit narrower refresh scope is honoured.
    scopes = ['memories.read', 'conversations.read']
    grant = mcp_oauth.create_or_update_grant('grace-user', 'omi-claude-prod', mcp_oauth.MCP_RESOURCE_URL, scopes)
    first = mcp_oauth.issue_token_pair(grant, scopes=scopes)
    rotated = mcp_oauth.rotate_refresh_token(first['refresh_token'], 'omi-claude-prod', None)
    old = mcp_oauth.db.collection('mcp_oauth_refresh_tokens').document(mcp_oauth.hash_secret(first['refresh_token']))
    original_used_at = old.get().to_dict()['used_at']
    outcomes = []

    reissued = mcp_oauth.rotate_refresh_token(
        first['refresh_token'], 'omi-claude-prod', None, 'memories.read', on_outcome=outcomes.append
    )

    assert outcomes == ['replay_grace_reissued']
    assert reissued['refresh_token'] not in (first['refresh_token'], rotated['refresh_token'])
    assert reissued['access_token'] not in (first['access_token'], rotated['access_token'])
    assert reissued['scope'] == 'memories.read'
    assert old.get().to_dict()['replayed_at'] >= original_used_at
    assert old.get().to_dict()['used_at'] == original_used_at
    assert old.get().to_dict()['replaced_by'] == mcp_oauth.hash_secret(rotated['refresh_token'])
    assert mcp_oauth.get_active_grant(grant['id']) is not None
    assert mcp_oauth.validate_access_token(reissued['access_token'])['grant_id'] == grant['id']
    assert mcp_oauth.validate_access_token(rotated['access_token']) is not None
    assert 'replay grace reissue' in caplog.text
    assert first['refresh_token'] not in caplog.text
    assert 'grace-user' not in caplog.text
    assert mcp_oauth.rotate_refresh_token(reissued['refresh_token'], 'omi-claude-prod', None) is not None


def test_refresh_replay_without_used_at_revokes_grant():
    grant = mcp_oauth.create_or_update_grant(
        'missing-used-at', 'omi-chatgpt-prod', mcp_oauth.MCP_RESOURCE_URL, ['memories.read']
    )
    pair = mcp_oauth.issue_token_pair(grant, scopes=['memories.read'])
    mcp_oauth.db.collection('mcp_oauth_refresh_tokens').document(mcp_oauth.hash_secret(pair['refresh_token'])).update(
        {'replaced_by': 'issued-pair-hash'}
    )
    assert mcp_oauth.rotate_refresh_token(pair['refresh_token'], 'omi-chatgpt-prod', None) is None
    assert mcp_oauth.get_active_grant(grant['id']) is None


@pytest.mark.parametrize('age_seconds, expected_outcome', [(120, 'replay_grace_reissued'), (121, 'replay_revoked')])
def test_refresh_replay_grace_boundary(monkeypatch, age_seconds, expected_outcome):
    grant = mcp_oauth.create_or_update_grant(
        'boundary-user', 'omi-chatgpt-prod', mcp_oauth.MCP_RESOURCE_URL, ['memories.read']
    )
    pair = mcp_oauth.issue_token_pair(grant, scopes=['memories.read'])
    now = mcp_oauth._now()
    monkeypatch.setattr(mcp_oauth, '_now', lambda: now)
    monkeypatch.setattr(mcp_oauth, 'MCP_OAUTH_REPLAY_GRACE_SECONDS', 120)
    mcp_oauth.db.collection('mcp_oauth_refresh_tokens').document(mcp_oauth.hash_secret(pair['refresh_token'])).update(
        {'used_at': now - timedelta(seconds=age_seconds)}
    )
    outcomes = []
    result = mcp_oauth.rotate_refresh_token(pair['refresh_token'], 'omi-chatgpt-prod', None, on_outcome=outcomes.append)
    assert outcomes == [expected_outcome]
    assert (result is not None) == (expected_outcome == 'replay_grace_reissued')


def test_refresh_replay_grace_rejects_scope_escalation():
    grant = mcp_oauth.create_or_update_grant(
        'scope-grace', 'omi-chatgpt-prod', mcp_oauth.MCP_RESOURCE_URL, ['memories.read']
    )
    pair = mcp_oauth.issue_token_pair(grant, scopes=['memories.read'])
    mcp_oauth.rotate_refresh_token(pair['refresh_token'], 'omi-chatgpt-prod', None)
    outcomes = []
    assert (
        mcp_oauth.rotate_refresh_token(
            pair['refresh_token'], 'omi-chatgpt-prod', None, 'memories.write', on_outcome=outcomes.append
        )
        is None
    )
    assert outcomes == ['invalid']
    assert mcp_oauth.get_active_grant(grant['id']) is not None


def test_refresh_upgrades_legacy_narrow_chatgpt_grant_to_read_floor():
    # Grants approved before the ChatGPT read floor carry memories.read only.
    # Refresh upgrades the grant and the rotated token family server-side.
    grant = mcp_oauth.create_or_update_grant(
        'legacy-chatgpt', 'omi-chatgpt-prod', mcp_oauth.MCP_RESOURCE_URL, ['memories.read']
    )
    pair = mcp_oauth.issue_token_pair(grant, scopes=['memories.read'])
    rotated = mcp_oauth.rotate_refresh_token(pair['refresh_token'], 'omi-chatgpt-prod', mcp_oauth.MCP_RESOURCE_URL)
    floor = sorted(mcp_oauth.CHATGPT_READ_SCOPE_FLOOR)
    assert rotated['scope'].split(' ') == floor
    stored = mcp_oauth.db.collection('mcp_oauth_grants').document(grant['id']).get().to_dict()
    assert stored['scopes'] == floor
    assert stored['scopes_upgraded_at'] is not None
    identity = mcp_oauth.validate_access_token(rotated['access_token'], mcp_oauth.MCP_RESOURCE_URL)
    assert identity['scopes'] == floor
    again = mcp_oauth.rotate_refresh_token(rotated['refresh_token'], 'omi-chatgpt-prod', mcp_oauth.MCP_RESOURCE_URL)
    assert again['scope'].split(' ') == floor


def test_refresh_with_explicit_narrow_scope_still_carries_chatgpt_floor():
    grant = mcp_oauth.create_or_update_grant(
        'legacy-chatgpt-scope', 'omi-chatgpt-prod', mcp_oauth.MCP_RESOURCE_URL, ['memories.read']
    )
    pair = mcp_oauth.issue_token_pair(grant, scopes=['memories.read'])
    rotated = mcp_oauth.rotate_refresh_token(
        pair['refresh_token'], 'omi-chatgpt-prod', mcp_oauth.MCP_RESOURCE_URL, 'memories.read'
    )
    assert rotated['scope'].split(' ') == sorted(mcp_oauth.CHATGPT_READ_SCOPE_FLOOR)


def test_refresh_upgrade_keeps_existing_write_scopes_and_never_implies_writes():
    scopes = ['memories.read', 'memories.write']
    grant = mcp_oauth.create_or_update_grant('chatgpt-writer', 'omi-chatgpt-prod', mcp_oauth.MCP_RESOURCE_URL, scopes)
    pair = mcp_oauth.issue_token_pair(grant, scopes=scopes)
    rotated = mcp_oauth.rotate_refresh_token(pair['refresh_token'], 'omi-chatgpt-prod', mcp_oauth.MCP_RESOURCE_URL)
    issued = set(rotated['scope'].split(' '))
    assert issued == set(mcp_oauth.CHATGPT_READ_SCOPE_FLOOR) | {'memories.write'}
    assert not any(scope.endswith('.write') and scope != 'memories.write' for scope in issued)


def test_refresh_does_not_upgrade_non_chatgpt_grants():
    grant = mcp_oauth.create_or_update_grant(
        'claude-narrow', 'omi-claude-prod', mcp_oauth.MCP_RESOURCE_URL, ['memories.read']
    )
    pair = mcp_oauth.issue_token_pair(grant, scopes=['memories.read'])
    rotated = mcp_oauth.rotate_refresh_token(pair['refresh_token'], 'omi-claude-prod', mcp_oauth.MCP_RESOURCE_URL)
    assert rotated['scope'] == 'memories.read'
    stored = mcp_oauth.db.collection('mcp_oauth_grants').document(grant['id']).get().to_dict()
    assert stored['scopes'] == ['memories.read']
    assert 'scopes_upgraded_at' not in stored


def test_refresh_replay_grace_reissues_are_count_capped_then_revoke_grant():
    # The window bounds duration; the reissue cap bounds count. One replayed
    # token must never mint unbounded durable pairs (review finding).
    grant = mcp_oauth.create_or_update_grant(
        'grace-cap', 'omi-chatgpt-prod', mcp_oauth.MCP_RESOURCE_URL, ['memories.read']
    )
    pair = mcp_oauth.issue_token_pair(grant, scopes=['memories.read'])
    mcp_oauth.rotate_refresh_token(pair['refresh_token'], 'omi-chatgpt-prod', None)

    outcomes: list = []
    reissues = [
        mcp_oauth.rotate_refresh_token(pair['refresh_token'], 'omi-chatgpt-prod', None, on_outcome=outcomes.append)
        for _ in range(mcp_oauth.MCP_OAUTH_REPLAY_REISSUE_LIMIT)
    ]
    assert outcomes == ['replay_grace_reissued'] * mcp_oauth.MCP_OAUTH_REPLAY_REISSUE_LIMIT
    assert all(reissued is not None for reissued in reissues)
    # The issued pairs are distinct: each reissue is a real usable pair.
    assert len({reissued['refresh_token'] for reissued in reissues}) == mcp_oauth.MCP_OAUTH_REPLAY_REISSUE_LIMIT
    for reissued in reissues:
        assert mcp_oauth.validate_access_token(reissued['access_token']) is not None

    # One replay past the cap: same window, same source token → revoke.
    outcomes.clear()
    assert (
        mcp_oauth.rotate_refresh_token(pair['refresh_token'], 'omi-chatgpt-prod', None, on_outcome=outcomes.append)
        is None
    )
    assert outcomes == ['replay_revoked']
    assert mcp_oauth.get_active_grant(grant['id']) is None


def test_revoke_user_grant_invalidates_tokens():
    scopes = ['memories.read']
    grant = mcp_oauth.create_or_update_grant('user-3', 'omi-chatgpt-prod', mcp_oauth.MCP_RESOURCE_URL, scopes)
    token_pair = mcp_oauth.issue_token_pair(grant, scopes=scopes)

    assert len(mcp_oauth.list_user_grants('user-3')) == 1
    assert mcp_oauth.revoke_user_grant('other-user', grant['id']) is False
    assert mcp_oauth.revoke_user_grant('user-3', grant['id']) is True
    assert mcp_oauth.validate_access_token(token_pair['access_token'], mcp_oauth.MCP_RESOURCE_URL) is None


def test_pkce_rejects_malformed_values():
    assert not mcp_oauth.validate_pkce_challenge('short', 'S256')
    assert not mcp_oauth.validate_pkce_challenge('a' * 43, 'plain')
    try:
        mcp_oauth.pkce_s256('ümlaut')
    except ValueError:
        pass
    else:
        raise AssertionError('non-ASCII verifier should fail closed')


def test_authorization_code_exchange_with_omitted_resource_keeps_stored_audience():
    """RFC 8707 (https://datatracker.ietf.org/doc/html/rfc8707#section-2): the
    resource indicator is optional; when the token request omits it, the code's
    stored audience stays bound — while a wrong explicit value still fails."""
    client = mcp_oauth.get_client('omi-chatgpt-prod')
    scopes = mcp_oauth.normalize_scopes('memories.read', client)
    verifier = 'b' * 64
    grant = mcp_oauth.create_or_update_grant('user-omit', 'omi-chatgpt-prod', mcp_oauth.MCP_RESOURCE_URL, scopes)

    def issue_code():
        return mcp_oauth.issue_authorization_code(
            'user-omit',
            grant['id'],
            'omi-chatgpt-prod',
            'https://chatgpt.com/connector_platform_oauth_redirect',
            mcp_oauth.MCP_RESOURCE_URL,
            scopes,
            mcp_oauth.pkce_s256(verifier),
        )

    assert (
        mcp_oauth.exchange_authorization_code_for_tokens(
            issue_code(),
            'omi-chatgpt-prod',
            'https://chatgpt.com/connector_platform_oauth_redirect',
            'https://wrong.example/v1/mcp/sse',
            verifier,
        )
        is None
    )

    token_pair = mcp_oauth.exchange_authorization_code_for_tokens(
        issue_code(),
        'omi-chatgpt-prod',
        'https://chatgpt.com/connector_platform_oauth_redirect',
        None,
        verifier,
    )
    auth_context = mcp_oauth.validate_access_token(token_pair['access_token'], mcp_oauth.MCP_RESOURCE_URL)
    assert auth_context['uid'] == 'user-omit'


def test_refresh_rotation_with_omitted_resource_keeps_stored_audience():
    scopes = ['memories.read']
    grant = mcp_oauth.create_or_update_grant(
        'user-omit-refresh', 'omi-chatgpt-prod', mcp_oauth.MCP_RESOURCE_URL, scopes
    )
    token_pair = mcp_oauth.issue_token_pair(grant, scopes=scopes)

    assert (
        mcp_oauth.rotate_refresh_token(
            token_pair['refresh_token'], 'omi-chatgpt-prod', 'https://wrong.example/v1/mcp/sse'
        )
        is None
    )

    rotated = mcp_oauth.rotate_refresh_token(token_pair['refresh_token'], 'omi-chatgpt-prod', None)
    auth_context = mcp_oauth.validate_access_token(rotated['access_token'], mcp_oauth.MCP_RESOURCE_URL)
    assert auth_context['uid'] == 'user-omit-refresh'


def _seed_grant_doc(uid, client_id, resource, grant_id, *, revoked=False, scopes=None, days_ago=0):
    """Write a bare grant doc the way a historical migration left it."""
    now = mcp_oauth._now() - timedelta(days=days_ago)
    mcp_oauth.db.collection('mcp_oauth_grants').document(grant_id).set(
        {
            'id': grant_id,
            'uid': uid,
            'client_id': client_id,
            'resource': resource,
            'scopes': scopes or ['memories.read'],
            'created_at': now,
            'updated_at': now,
            'last_used_at': now,
            'revoked_at': now if revoked else None,
            'status': 'revoked' if revoked else 'active',
        }
    )
    return grant_id


def test_grant_document_id_hashes_legacy_resource_form():
    """Canonical and legacy resources produce the pre-existing legacy grant
    id; a different host stays a different grant."""
    uid = 'user-id-seed'
    expected = f"{uid}:omi-chatgpt-prod:{mcp_oauth.hash_secret(mcp_oauth.MCP_LEGACY_RESOURCE_URL)[:16]}"
    assert mcp_oauth._grant_document_id(uid, 'omi-chatgpt-prod', mcp_oauth.MCP_RESOURCE_URL) == expected
    assert mcp_oauth._grant_document_id(uid, 'omi-chatgpt-prod', mcp_oauth.MCP_LEGACY_RESOURCE_URL) == expected
    assert mcp_oauth._grant_document_id(uid, 'omi-chatgpt-prod', 'https://other.example/v1/mcp') != expected


def test_trailing_slash_resource_reuses_legacy_grant_id_and_cache_keys():
    """One trailing slash joins the existing grant id; cache keys stay put.

    Grant documents and the token-cache revocation/index keys hash
    ``legacy_mcp_resource_url(resource)``. ``/v1/mcp`` and ``/v1/mcp/sse`` do
    not end in ``/``, so that seed is still the literal legacy URL. Access-token
    cache keys hash the token, not the resource, so they do not move either.
    """
    uid = 'user-slash'
    client_id = 'omi-chatgpt-prod'
    canonical = 'https://api.omi.me/v1/mcp'
    legacy = 'https://api.omi.me/v1/mcp/sse'
    slashed = 'https://api.omi.me/v1/mcp/'
    assert mcp_oauth.legacy_mcp_resource_url(canonical) == legacy
    assert mcp_oauth.legacy_mcp_resource_url(legacy) == legacy
    assert mcp_oauth.legacy_mcp_resource_url(slashed) == legacy
    expected = f"{uid}:{client_id}:{mcp_oauth.hash_secret(legacy)[:16]}"
    canonical_id = mcp_oauth._grant_document_id(uid, client_id, canonical)
    legacy_id = mcp_oauth._grant_document_id(uid, client_id, legacy)
    slashed_id = mcp_oauth._grant_document_id(uid, client_id, slashed)
    assert canonical_id == expected
    assert legacy_id == expected
    assert slashed_id == expected
    cache = mcp_oauth.mcp_token_cache
    assert cache._revoked_grant_key(canonical_id) == f"mcp:oauth:revoked:{cache._sha256(expected)}"
    assert cache._revoked_grant_key(slashed_id) == cache._revoked_grant_key(canonical_id)
    assert cache._grant_tokens_key(slashed_id) == cache._grant_tokens_key(canonical_id)
    assert cache._grant_tokens_key(legacy_id) == f"mcp:oauth:grant_tokens:{cache._sha256(expected)}"
    beta = 'https://api.omiapi.com/v1/mcp'
    assert mcp_oauth._grant_document_id(uid, client_id, beta) != expected
    assert mcp_oauth._grant_document_id(uid, client_id, beta + '/') != expected
    assert mcp_oauth._grant_document_id(uid, client_id, beta + '/') == mcp_oauth._grant_document_id(
        uid, client_id, beta
    )
    assert mcp_oauth.validate_resource({'allowed_resources': [canonical]}, slashed)
    assert mcp_oauth.validate_resource({'allowed_resources': [legacy]}, slashed)
    assert mcp_oauth.validate_resource({'allowed_resources': [slashed]}, canonical)


def test_legacy_then_canonical_consent_converges_on_one_grant():
    """Real consent against the legacy path then the canonical path produces
    one grant; revoking it kills the token families both consents issued."""
    scopes = ['memories.read']
    redirect = 'https://chatgpt.com/connector_platform_oauth_redirect'
    legacy_grant, _ = mcp_oauth.create_grant_and_authorization_code_if_allowed(
        'user-dual',
        'omi-chatgpt-prod',
        redirect,
        mcp_oauth.MCP_LEGACY_RESOURCE_URL,
        scopes,
        mcp_oauth.pkce_s256('a' * 64),
    )
    canonical_grant, _ = mcp_oauth.create_grant_and_authorization_code_if_allowed(
        'user-dual',
        'omi-chatgpt-prod',
        redirect,
        mcp_oauth.MCP_RESOURCE_URL,
        scopes,
        mcp_oauth.pkce_s256('b' * 64),
    )
    assert canonical_grant['id'] == legacy_grant['id']
    assert [grant['id'] for grant in mcp_oauth.list_user_grants('user-dual')] == [legacy_grant['id']]

    legacy_tokens = mcp_oauth.issue_token_pair(legacy_grant, scopes=scopes)
    canonical_tokens = mcp_oauth.issue_token_pair(canonical_grant, scopes=scopes)
    assert mcp_oauth.revoke_user_grant('user-dual', canonical_grant['id']) is True
    for tokens in (legacy_tokens, canonical_tokens):
        assert mcp_oauth.validate_access_token(tokens['access_token'], mcp_oauth.MCP_RESOURCE_URL) is None
        assert (
            mcp_oauth.rotate_refresh_token(tokens['refresh_token'], 'omi-chatgpt-prod', mcp_oauth.MCP_RESOURCE_URL)
            is None
        )


def test_historical_parallel_grant_is_deduped_and_revoked_together():
    """A pre-fork parallel doc (hashed directly on the canonical resource)
    stays live behind the deduped listing, and revoking the visible grant
    revokes its token family too."""
    uid = 'user-fork'
    client_id = 'omi-chatgpt-prod'
    scopes = ['memories.read']
    fork_id = _seed_grant_doc(
        uid,
        client_id,
        mcp_oauth.MCP_RESOURCE_URL,
        f"{uid}:{client_id}:{mcp_oauth.hash_secret(mcp_oauth.MCP_RESOURCE_URL)[:16]}",
        days_ago=30,
    )
    live = mcp_oauth.create_or_update_grant(uid, client_id, mcp_oauth.MCP_LEGACY_RESOURCE_URL, scopes)
    assert live['id'] != fork_id

    fork_doc = mcp_oauth.db.collection('mcp_oauth_grants').document(fork_id).get().to_dict()
    fork_tokens = mcp_oauth.issue_token_pair(fork_doc, scopes=scopes)
    live_tokens = mcp_oauth.issue_token_pair(live, scopes=scopes)

    listed = mcp_oauth.list_user_grants(uid)
    assert [grant['id'] for grant in listed] == [live['id']]

    assert mcp_oauth.revoke_user_grant(uid, live['id']) is True
    fork_after = mcp_oauth.db.collection('mcp_oauth_grants').document(fork_id).get().to_dict()
    assert fork_after['status'] == 'revoked'
    assert mcp_oauth.validate_access_token(live_tokens['access_token'], mcp_oauth.MCP_RESOURCE_URL) is None
    assert mcp_oauth.validate_access_token(fork_tokens['access_token'], mcp_oauth.MCP_RESOURCE_URL) is None
    assert mcp_oauth.rotate_refresh_token(fork_tokens['refresh_token'], client_id, mcp_oauth.MCP_RESOURCE_URL) is None
    assert mcp_oauth.rotate_refresh_token(live_tokens['refresh_token'], client_id, mcp_oauth.MCP_RESOURCE_URL) is None


def test_deduped_listing_prefers_active_over_revoked_parallel():
    uid = 'user-pref'
    client_id = 'omi-chatgpt-prod'
    fork_id = _seed_grant_doc(
        uid,
        client_id,
        mcp_oauth.MCP_RESOURCE_URL,
        f"{uid}:{client_id}:{mcp_oauth.hash_secret(mcp_oauth.MCP_RESOURCE_URL)[:16]}",
        revoked=True,
    )
    active = mcp_oauth.create_or_update_grant(uid, client_id, mcp_oauth.MCP_LEGACY_RESOURCE_URL, ['memories.read'])
    mcp_oauth.db.collection('mcp_oauth_grants').document(fork_id).set(
        {'updated_at': mcp_oauth._now() + timedelta(days=1)}, merge=True
    )
    listed = mcp_oauth.list_user_grants(uid)
    assert [grant['id'] for grant in listed] == [active['id']]


def test_deduped_listing_resorts_after_active_replaces_revoked():
    """An older active grant replacing a revoked equivalent at the top must
    not leave the visible rows out of recency order."""
    uid = 'user-order'
    client_id = 'omi-chatgpt-prod'
    fork_id = _seed_grant_doc(
        uid,
        client_id,
        mcp_oauth.MCP_RESOURCE_URL,
        f"{uid}:{client_id}:{mcp_oauth.hash_secret(mcp_oauth.MCP_RESOURCE_URL)[:16]}",
        revoked=True,
    )
    active = mcp_oauth.create_or_update_grant(uid, client_id, mcp_oauth.MCP_LEGACY_RESOURCE_URL, ['memories.read'])
    between = mcp_oauth.create_or_update_grant(uid, 'omi-mcp-public', mcp_oauth.MCP_RESOURCE_URL, ['memories.read'])
    now = mcp_oauth._now()
    mcp_oauth.db.collection('mcp_oauth_grants').document(fork_id).set(
        {'updated_at': now + timedelta(days=3)}, merge=True
    )
    mcp_oauth.db.collection('mcp_oauth_grants').document(active['id']).set({'updated_at': now}, merge=True)
    mcp_oauth.db.collection('mcp_oauth_grants').document(between['id']).set(
        {'updated_at': now + timedelta(days=1)}, merge=True
    )
    listed = mcp_oauth.list_user_grants(uid)
    assert [grant['id'] for grant in listed] == [between['id'], active['id']]


def test_listed_chatgpt_grant_carries_the_read_floor_its_next_token_gets():
    # A grant stored before the floor widened is listed with the scopes refresh will
    # issue, so the app does not ask the person to reconnect for access they keep.
    uid = 'user-floor-listing'
    chatgpt = mcp_oauth.create_or_update_grant(uid, 'omi-chatgpt-prod', mcp_oauth.MCP_RESOURCE_URL, ['memories.read'])
    other = mcp_oauth.create_or_update_grant(uid, 'omi-mcp-public', mcp_oauth.MCP_RESOURCE_URL, ['memories.read'])
    listed = {grant['id']: grant for grant in mcp_oauth.list_user_grants(uid)}
    assert set(listed[chatgpt['id']]['scopes']) == mcp_oauth.CHATGPT_READ_SCOPE_FLOOR
    assert listed[other['id']]['scopes'] == ['memories.read']
    stored = mcp_oauth.db.collection('mcp_oauth_grants').document(chatgpt['id']).get().to_dict()
    assert stored['scopes'] == ['memories.read']

    assert mcp_oauth.revoke_user_grant(uid, chatgpt['id']) is True
    revoked = {grant['id']: grant for grant in mcp_oauth.list_user_grants(uid)}[chatgpt['id']]
    assert revoked['scopes'] == ['memories.read']


def test_revoke_user_grant_leaves_other_clients_and_hosts_untouched():
    uid = 'user-iso'
    scopes = ['memories.read']
    target = mcp_oauth.create_or_update_grant(uid, 'omi-chatgpt-prod', mcp_oauth.MCP_RESOURCE_URL, scopes)
    other_client = mcp_oauth.create_or_update_grant(uid, 'omi-mcp-public', mcp_oauth.MCP_RESOURCE_URL, scopes)
    other_host = mcp_oauth.create_or_update_grant(uid, 'omi-chatgpt-prod', 'https://other.example/v1/mcp', scopes)

    assert mcp_oauth.revoke_user_grant(uid, target['id']) is True

    survivors = {grant['id']: grant for grant in mcp_oauth.list_user_grants(uid)}
    assert survivors[other_client['id']]['status'] == 'active'
    assert survivors[other_host['id']]['status'] == 'active'


def test_registry_preserves_chatgpt_read_floor_exactly():
    from config.mcp_scopes import CONNECTOR_ACCESS_REGISTRY

    # David, 2026-12-14: the floor is the full default read surface, so live ChatGPT
    # grants pick up every read scope on their next refresh, with no reconnect.
    assert mcp_oauth.CHATGPT_READ_SCOPE_FLOOR == frozenset(
        {
            "memories.read",
            "conversations.read",
            "action_items.read",
            "goals.read",
            "chat.read",
            "screen_activity.read",
            "people.read",
        }
    )
    assert mcp_oauth.CHATGPT_READ_SCOPE_FLOOR == frozenset(CONNECTOR_ACCESS_REGISTRY["chatgpt"]["required_scopes"])
    assert mcp_oauth.PUBLIC_CHATGPT_CLIENT_IDS == set(CONNECTOR_ACCESS_REGISTRY["chatgpt"]["client_ids"])
