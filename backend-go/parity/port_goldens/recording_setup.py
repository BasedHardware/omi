"""Set up the isolated Python process for a parity recording."""

from __future__ import annotations

import datetime as _dt
import hashlib
import os
import socket
import sys
import threading
import uuid as _uuid
from collections import Counter
from pathlib import Path
from unittest.mock import patch

from .providers import PROVIDER_BASE_URL_ENV, ProviderStub, redirect_http_apis, redirect_twilio_api

BACKEND_DIR = Path(__file__).resolve().parents[3] / 'backend'
E2E_DIR = BACKEND_DIR / 'testing' / 'e2e'

# The synthetic principal: `Authorization: Bearer <TEST_ADMIN_KEY><uid>` is the admin-key
# impersonation form utils/other/endpoints.py accepts. The value is the Go shell's test key
# (apitest.TestAdminKey in backend-go/internal/platform/apix/apitest), so one header works on
# both runtimes; backend-go/cmd/parityd has a test that the two stay equal.
TEST_ADMIN_KEY = 'apitest-admin-key-0123456789abcdef'
# Shared-secret variables a route compares a header against. Invented values, the same in
# every recording; a Go draft is wired with the same strings in its cmd/parityd/unit_<id>.go.
TEST_SECRETS = {
    'DESKTOP_PREVIEW_PUBLISH_KEY': 'apitest-preview-publish-key-0123456789abcdef',
    'BETA_PROMOTION_TOKEN': 'apitest-beta-promotion-token-0123456789abcdef',
}
PROJECT = '<project>'

_real_datetime = _dt.datetime


def parse_instant(text: str) -> _dt.datetime:
    return _real_datetime.fromisoformat(text.replace('Z', '+00:00')).astimezone(_dt.timezone.utc)


def freeze_clock(instant: _dt.datetime) -> None:
    """Freeze datetime before the app imports it."""
    epoch = instant.timestamp()

    class _Meta(type):
        # Only the stand-in answers for every datetime; its subclasses keep the ordinary check.
        def __instancecheck__(cls, obj):
            if cls.__dict__.get('_parity_frozen'):
                return isinstance(obj, _real_datetime)
            return type.__instancecheck__(cls, obj)

        def __subclasscheck__(cls, sub):
            if cls.__dict__.get('_parity_frozen'):
                return issubclass(sub, _real_datetime)
            return type.__subclasscheck__(cls, sub)

    class FrozenDatetime(_real_datetime, metaclass=_Meta):
        _parity_frozen = True

        @classmethod
        def now(cls, tz=None):
            return cls.fromtimestamp(epoch) if tz is None else cls.fromtimestamp(epoch, tz)

        @classmethod
        def utcnow(cls):
            return cls.fromtimestamp(epoch, _dt.timezone.utc).replace(tzinfo=None)

        @classmethod
        def today(cls):
            return cls.fromtimestamp(epoch)

    FrozenDatetime.__name__ = FrozenDatetime.__qualname__ = 'datetime'
    FrozenDatetime.__module__ = 'datetime'
    _dt.datetime = FrozenDatetime


def parity_id(seed: int, n: int) -> _uuid.UUID:
    """The n-th generated id of a case: both runtimes derive it the same way."""
    raw = bytearray(hashlib.sha256(f'parity-id:{seed}:{n}'.encode()).digest()[:16])
    raw[6] = (raw[6] & 0x0F) | 0x40
    raw[8] = (raw[8] & 0x3F) | 0x80
    return _uuid.UUID(bytes=bytes(raw))


def seed_ids(seed: int) -> None:
    """Replace `uuid.uuid4` and Firestore's automatic document id with a seeded sequence."""
    drawn = {'n': 0}

    def next_id() -> _uuid.UUID:
        drawn['n'] += 1
        return parity_id(seed, drawn['n'])

    _uuid.uuid4 = next_id
    import google.cloud.firestore_v1.base_collection as base_collection

    alphabet = '0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz'

    def auto_id() -> str:
        number = next_id().int
        return ''.join(alphabet[(number >> (6 * i)) % 62] for i in range(20))

    base_collection._auto_id = auto_id


class _Blocked:
    """Outbound attempts the network guard refused. Any entry fails the case."""

    def __init__(self) -> None:
        self.attempts: list[str] = []

    def wrap(self, name: str) -> None:
        guarded = (
            getattr(socket, name) if name in {'create_connection', 'getaddrinfo'} else getattr(socket.socket, name)
        )
        blocked = self

        def recording(*args, **kwargs):
            try:
                return guarded(*args, **kwargs)
            except AssertionError as error:
                blocked.attempts.append(str(error))
                raise

        if name in {'create_connection', 'getaddrinfo'}:
            setattr(socket, name, recording)
        else:
            setattr(socket.socket, name, recording)


class _Cost:
    """The state object testing/firestore_operation_meter.py counts into."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.counts: Counter[str] = Counter()
        self.cost_measured = False

    def add_firestore_operations(self, **counts: int) -> None:
        with self._lock:
            self.counts.update(counts)

    def total(self) -> int:
        with self._lock:
            return sum(self.counts.values())

    def summary(self) -> dict[str, int]:
        c = self.counts
        return {
            # Billed-equivalent reads, the measure backend-go's docstore accounting uses: one per
            # looked-up document (found or missing), one per query result, one for a query that
            # returns nothing, plus the rows a query offset skips.
            'firestore_reads': c['document_reads'] + c['query_documents'] + c['empty_queries'] + c['offset_reads'],
            'firestore_writes': c['writes'],
            'firestore_deletes': c['deletes'],
        }


def _count_query_shape(cost: _Cost) -> None:
    """Add what the shared meter does not count: empty queries and offset rows."""
    from google.cloud.firestore_v1.services.firestore.client import FirestoreClient
    from testing import firestore_operation_meter as meter

    inner = FirestoreClient.run_query

    def run_query(self, *args, **kwargs):
        stream = inner(self, *args, **kwargs)
        if meter._active_state() is None:
            return stream
        request = kwargs.get('request', args[0] if args else None)
        query = getattr(request, 'structured_query', None)
        if query is None and isinstance(request, dict):
            query = request.get('structured_query')
        offset = int(getattr(query, 'offset', 0) or (query.get('offset', 0) if isinstance(query, dict) else 0) or 0)
        if offset:
            cost.add_firestore_operations(offset_reads=offset)

        def counted():
            documents = 0
            for item in stream:
                if meter.query_document_name(item):
                    documents += 1
                yield item
            if documents == 0 and offset == 0:
                cost.add_firestore_operations(empty_queries=1)

        return counted()

    FirestoreClient.run_query = run_query


def _hermetic_app(project: str, stub: ProviderStub, blocked: _Blocked, unit: str, env: dict | None = None):
    """Import the real app the way the hermetic e2e harness does, minus its Firestore fake."""
    for path in (str(BACKEND_DIR), str(E2E_DIR)):
        if path not in sys.path:
            sys.path.insert(0, path)
    os.chdir(BACKEND_DIR)
    for name in PROVIDER_BASE_URL_ENV:
        os.environ[name] = stub.url

    import conftest as hermetic  # sets the e2e environment and installs the socket guard on import

    if socket.socket.connect is not hermetic._guarded_socket_connect:
        raise RuntimeError('the hermetic network guard is not active')
    for name in ('connect', 'connect_ex', 'sendto', 'create_connection', 'getaddrinfo'):
        blocked.wrap(name)

    os.environ.update(
        FIREBASE_PROJECT_ID=project,
        GOOGLE_CLOUD_PROJECT=project,
        ADMIN_KEY=TEST_ADMIN_KEY,
        MEMORY_ENABLED='on',  # testing/e2e/run.sh: the intake fence fails closed when unset
        **TEST_SECRETS,
    )
    os.environ.pop('GITHUB_TOKEN', None)
    redirect_http_apis(stub.url)
    if unit == 'phone-calls':
        os.environ.update(
            TWILIO_ACCOUNT_SID='ACtest00000000000000000000000000',
            TWILIO_AUTH_TOKEN='test-auth-token-0000000000000000',
            TWILIO_API_KEY_SID='SKtest00000000000000000000000000',
            TWILIO_API_KEY_SECRET='test-api-key-secret-000000000000',
            TWILIO_TWIML_APP_SID='APtest00000000000000000000000000',
            BASE_API_URL='https://api.example.test',
        )
        redirect_twilio_api(stub.url)
    if unit == 'apps-catalog':
        for name in ('MARKETPLACE_APP_REVIEWERS', 'ANDROID_BILLING', 'OMI_PLUGIN_TRANSPORT_JSON'):
            os.environ.pop(name, None)
        os.environ['BUCKET_APP_THUMBNAILS'] = 'app-thumbnails'
    # given.env: per-case variables, applied last and before the app is imported. An empty
    # string removes the variable, so a case can unset what the e2e environment sets.
    for name, value in (env or {}).items():
        if not isinstance(value, str):
            raise ValueError(f'given.env[{name!r}] must be a string')
        if value:
            os.environ[name] = project if name == "OMI_FLAGS_FIRESTORE_PROJECT" and value == PROJECT else value
        else:
            os.environ.pop(name, None)

    local_index = unit == 'convwrite' and (env or {}).get('TYPESENSE_HOST') == '127.0.0.1'
    if local_index:
        os.environ.update(
            TYPESENSE_HOST_PORT=stub.url.rsplit(':', 1)[-1],
            TYPESENSE_PROTOCOL='http',
            TYPESENSE_API_KEY='local-parity',
        )
    if unit == 'x-account' and env and 'X_OAUTH_SCOPES' in env:
        # The X connector distinguishes an explicit empty scope from an unset one.
        os.environ['X_OAUTH_SCOPES'] = env['X_OAUTH_SCOPES']

    import google.auth
    import google.auth.credentials

    google.auth.default = lambda scopes=None, request=None, **kwargs: (
        google.auth.credentials.AnonymousCredentials(),
        project,
    )

    import fakes.firestore as fake_firestore_module
    from fakes.redis import setup_fake_redis
    from fakes.storage import setup_fake_storage

    fake_firestore_module.patch_google_firestore = lambda: None  # the real SDK, on the emulator
    fake_redis = setup_fake_redis()
    setup_fake_storage()

    import database._client as db_client

    if local_index:
        from utils.conversations import typesense_index

        configured = typesense_index.typesense_configured
    app = hermetic._create_backend_app(db_client.db, fake_redis, None)
    if unit.startswith('synchttp-audio-'):
        from google.auth.credentials import AnonymousCredentials, Signing
        from google.cloud.storage import _signing
        from google.cloud import tasks_v2
        from google.cloud.storage.client import Client
        from utils import cloud_tasks
        from utils.other import storage

        cloud_tasks._tasks_client = tasks_v2.CloudTasksClient(
            transport='rest', credentials=AnonymousCredentials(), client_options={'api_endpoint': stub.url}
        )

        class PlaybackSigner(AnonymousCredentials, Signing):
            signer_email = 'audio@example.test'
            signer = None

            def sign_bytes(self, message):
                stub.calls.append(
                    dict(
                        lane='audio.sign',
                        method='POST',
                        path='/v1/projects/-/serviceAccounts/audio@example.test:signBlob',
                        body_sha256=hashlib.sha256(message).hexdigest(),
                    )
                )
                return b'test'

        _signing._NOW = lambda tz: _dt.datetime.now(tz)
        storage.storage_client = Client(project=project, credentials=PlaybackSigner())
        # Sign for the ordinary URL host while routing the actual reads to loopback.
        storage.iam_signing_kwargs = lambda client: {"api_access_endpoint": "https://storage.googleapis.com"}
        storage.storage_client._connection.API_BASE_URL = stub.url
    if unit in {'synchttp-capture-receipts', 'synchttp-capture-upload'}:
        from google.cloud.storage.client import Client
        from utils.other import storage

        storage.storage_client = Client.create_anonymous_client()
        storage.storage_client._connection.API_BASE_URL = stub.url
    if unit == 'convwrite' and (env or {}).get('FIREBASE_AUTH_EMULATOR_HOST') == '127.0.0.1':
        from firebase_admin import _http_client, _user_mgt

        from database import auth

        manager = _user_mgt.UserManager(_http_client.JsonHttpClient(), 'demo-owner', url_override=stub.url + '/v1')
        auth._firebase_get_user = lambda uid: _user_mgt.UserRecord(manager.get_user(uid=uid))
    if local_index:
        # Restore the product client after e2e setup, pointed only at the loopback stub.
        from utils.conversations import search

        typesense_index.typesense_configured = configured
        search.client = search._get_typesense_client()
    # The harness relinks `redis_db.r` but not the bounded client that deadline-bound
    # requests use (`request_deadline_redis_client`), which would keep its own fake: a
    # write through it would be invisible to the case. Both name one store in production.
    import database.redis_db as redis_db

    bounded = redis_db._REQUEST_DEADLINE_REDIS_CLIENT
    for module in list(sys.modules.values()):
        for name, value in list(vars(module).items()) if module is not None else ():
            if value is bounded:
                setattr(module, name, fake_redis)
    if db_client.db.project != project:
        raise RuntimeError(f'the app opened Firestore project {db_client.db.project!r}, not {project!r}')
    return app, fake_redis


def patch_chat_requests(stack, unit: str, given: dict) -> None:
    if unit == 'chat-data' and given.get('refuse_read'):
        from google.api_core.exceptions import PermissionDenied
        from google.cloud.firestore_v1 import DocumentReference

        get = DocumentReference.get

        def guarded_get(ref, *args, **kwargs):
            if ref.path.endswith(given['refuse_read']):
                raise PermissionDenied('synthetic read refusal')
            return get(ref, *args, **kwargs)

        stack.enter_context(patch.object(DocumentReference, 'get', guarded_get))
    if unit == 'messaging-proofs':
        from database import messaging

        stack.enter_context(patch.object(messaging.secrets, 'token_bytes', lambda n: bytes(range(n))))
