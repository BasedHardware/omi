"""One case, in one fresh process, against the real FastAPI app.

`run_case` is the whole recording of a case: freeze the clock, seed id generation, set up the
hermetic environment the e2e harness uses (testing/e2e/conftest.py) but with the real Firestore
SDK on the emulator, seed `given`, send `when`, wait for background work, and read back what
changed. Every case gets its own process so no in-process cache, lock or circuit breaker
carries from one case to the next; that is what makes a recording independent of case order.
"""

from __future__ import annotations

import base64
import datetime as _dt
import hashlib
import json
import os
import re
import socket
import sys
import threading
import time
import uuid as _uuid
import zlib
from collections import Counter
from contextlib import ExitStack, contextmanager, nullcontext
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch
from urllib.parse import urlsplit

from .providers import PROVIDER_BASE_URL_ENV, ProviderStub, redirect_github_api, redirect_twilio_api
from .snapshot import SERVER_TIME, Emulator, changed_documents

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
DEFAULT_CLOCK = '2026-01-02T03:04:05Z'
PROJECT = '<project>'
QUIESCE_SECONDS = 20.0
TRANSPORT_HEADERS = {
    'content-length', 'content-encoding', 'vary', 'date', 'server', 'connection', 'transfer-encoding', 'keep-alive',
}  # fmt: skip
EPOCH_NANOS = re.compile(r'(?<!\d)\d{19}(?!\d)')
ISO_TIME = re.compile(r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:\d{2})$')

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
    redirect_github_api(stub.url)
    if unit == 'chat-share':
        os.environ['FIREBASE_AUTH_EMULATOR_HOST'] = stub.url.removeprefix('http://')
    if unit == 'chat-smith':
        os.environ.update(LANGSMITH_ENDPOINT=stub.url, LANGCHAIN_ENDPOINT=stub.url, LANGSMITH_API_KEY='local-test')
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
            os.environ[name] = value
        else:
            os.environ.pop(name, None)

    local_index = unit == 'convwrite' and (env or {}).get('TYPESENSE_HOST') == '127.0.0.1'
    if local_index:
        os.environ.update(
            TYPESENSE_HOST_PORT=stub.url.rsplit(':', 1)[-1],
            TYPESENSE_PROTOCOL='http',
            TYPESENSE_API_KEY='local-parity',
        )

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
    if unit == 'convwrite' and (env or {}).get('FIRESTORE_PROJECT') == 'demo-reminders':
        from types import SimpleNamespace

        from firebase_admin import messaging

        from .snapshot import compact

        def send_each(messages):
            results = []
            for message in messages:
                body = compact({'message': messaging._MessagingService.encode_message(message)})
                status, _ = stub.answer('POST', '/v1/projects/demo-reminders/messages:send', body, ())
                error = SimpleNamespace(code='UNREGISTERED') if status == 404 else None
                results.append(SimpleNamespace(success=status == 200, exception=error))
            return SimpleNamespace(responses=results)

        messaging.send_each = send_each
    if unit == 'convwrite' and (env or {}).get('SYNC_TASKS_PROJECT') == 'demo-admit':
        from google.cloud import tasks_v2
        from google.protobuf.json_format import MessageToDict
        from utils import cloud_tasks

        class LocalTasks:
            queue_path = staticmethod(tasks_v2.CloudTasksClient.queue_path)
            task_path = staticmethod(tasks_v2.CloudTasksClient.task_path)

            def create_task(self, parent, task):
                from .snapshot import compact

                status, _ = stub.answer('POST', '/v2/' + parent + '/tasks', compact({'task': MessageToDict(tasks_v2.Task.pb(task))}), ())
                if status >= 400:
                    raise RuntimeError('local dispatch failure')

        cloud_tasks._tasks_client = LocalTasks()
    if unit == 'convwrite' and (env or {}).get('FIREBASE_AUTH_EMULATOR_HOST') == '127.0.0.1':
        from firebase_admin import _http_client, _user_mgt

        from database import auth

        manager = _user_mgt.UserManager(_http_client.JsonHttpClient(), 'demo-owner', url_override=stub.url + '/v1')
        auth._firebase_get_user = lambda uid: _user_mgt.UserRecord(manager.get_user(uid=uid))
    if local_index:
        from utils.conversations import search

        typesense_index.typesense_configured = configured
        search.client = search._get_typesense_client()
    if unit.startswith('synchttp-audio-'):
        from google.auth.credentials import AnonymousCredentials
        from google.cloud import tasks_v2
        from google.cloud.storage.client import Client
        from utils import cloud_tasks
        from utils.other import storage

        cloud_tasks._tasks_client = tasks_v2.CloudTasksClient(
            transport='rest', credentials=AnonymousCredentials(), client_options={'api_endpoint': stub.url}
        )
        from google.auth.credentials import Signing
        from google.cloud.storage import _signing

        class PlaybackSigner(AnonymousCredentials, Signing):
            signer_email = 'audio@example.test'
            signer = None

            def sign_bytes(self, message):
                stub.calls.append(dict(lane='audio.sign', method='POST', path='/v1/projects/-/serviceAccounts/audio@example.test:signBlob', body_sha256=hashlib.sha256(message).hexdigest()))
                return b'test'

        _signing._NOW = lambda tz: _dt.datetime.now(tz)
        storage.storage_client = Client(project=project, credentials=PlaybackSigner())
        # Sign for the ordinary URL host while routing the actual reads to loopback.
        storage.iam_signing_kwargs = lambda client: {"api_access_endpoint": "https://storage.googleapis.com"}
        storage.storage_client._connection.API_BASE_URL = stub.url
    if unit == 'synchttp-held-audio':
        from google.cloud.storage.client import Client
        from utils.batch_pipeline import artifact_policy

        reader = Client.create_anonymous_client()
        reader._connection.API_BASE_URL = stub.url
        artifact_policy.create_storage_client = lambda: reader
    if unit == 'device-diagnostics':
        from types import SimpleNamespace
        from utils.other import device_diagnostics_storage

        device_diagnostics_storage.secrets = SimpleNamespace(token_hex=lambda n: 'ab' * n)
    if unit in {'synchttp-capture-receipts', 'synchttp-capture-upload', 'device-diagnostics', 'device-diagnostics-read'}:
        from google.cloud.storage.client import Client
        from utils.other import storage

        storage.storage_client = Client.create_anonymous_client()
        storage.storage_client._connection.API_BASE_URL = stub.url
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


def given_documents(given: dict) -> dict:
    """given.firestore, or given.firestore_packed: the same documents as gzip (mtime 0) of their
    compact JSON, base64, for a case whose seed is too large to keep as indented JSON."""
    packed = given.get('firestore_packed')
    if packed is None:
        return given.get('firestore') or {}
    if given.get('firestore') or packed.get('encoding') != 'gzip+base64':
        raise ValueError('given.firestore_packed: gzip+base64 only, and not beside given.firestore')
    import base64
    import gzip

    return json.loads(gzip.decompress(base64.b64decode(packed['data'])))


def _seed_side_stores(given: dict, fake_redis) -> None:
    for key, value in (given.get('redis') or {}).items():
        if not isinstance(value, str):
            raise ValueError(f'given.redis[{key!r}] must be a string value')
        fake_redis.set(key, value)
    for key, members in (given.get('redis_sets') or {}).items():
        if not isinstance(members, list) or any(not isinstance(member, str) for member in members):
            raise ValueError(f'given.redis_sets[{key!r}] must be a list of strings')
        if members:
            fake_redis.sadd(key, *members)
    for key, scores in (given.get('redis_zsets') or {}).items():
        if scores:
            fake_redis.zadd(key, scores)
    if given.get('objects'):
        from fakes.storage import FakeStorageClient

        for name, body in given['objects'].items():
            bucket, _, blob = name.partition('/')
            FakeStorageClient().bucket(bucket).blob(blob).upload_from_string(body.get('text', ''))


# Emitters: each adds one field to `then`. An emitter is one function, registered with
# `@emitter('<field>')`. It is called after `given` is seeded and before the request, with the
# case's `Run`; it may install wrappers then, and returns a `finish()` that is called after
# quiesce while the frozen clock still holds. `finish()` returns the field's value, or None to
# leave the field out (so a case that has nothing to say keeps its old bytes).
Run = SimpleNamespace  # case, project, app, fake_redis, emulator
EMITTERS: dict[str, Any] = {}


def emitter(field: str):
    def register(start):
        if field in EMITTERS:
            raise ValueError(f'emitter {field!r} is registered twice')
        EMITTERS[field] = start
        return start

    return register


def _redis_state(fake_redis) -> dict[str, Any]:
    """Every key with its value and remaining TTL in whole seconds (-1: none). Strings are
    text; sets are sorted lists; hashes are objects; lists and sorted sets keep their order."""
    out: dict[str, Any] = {}
    for raw in fake_redis.keys('*'):
        key = raw.decode('utf-8')
        kind = fake_redis.type(raw).decode('utf-8')
        if kind == 'string':
            payload = fake_redis.get(raw)
            if key == 'cache:public_approved_apps:v3:zlib' and payload.startswith(b'omi-zlib-json:1:'):
                value: Any = {'$zlib_json': json.loads(zlib.decompress(payload.removeprefix(b'omi-zlib-json:1:')))}
            else:
                value = payload.decode('utf-8')
        elif kind == 'set':
            value = sorted(member.decode('utf-8') for member in fake_redis.smembers(raw))
        elif kind == 'hash':
            value = {k.decode('utf-8'): v.decode('utf-8') for k, v in fake_redis.hgetall(raw).items()}
        elif kind == 'list':
            value = [item.decode('utf-8') for item in fake_redis.lrange(raw, 0, -1)]
        elif kind == 'zset':
            value = [[m.decode('utf-8'), s] for m, s in fake_redis.zrange(raw, 0, -1, withscores=True)]
        else:
            value = {'$type': kind}
        out[key] = {'type': kind, 'value': value, 'ttl': int(fake_redis.ttl(raw))}
    return out


def redis_changes(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    """Keys the request wrote (value, type or a reset TTL) or deleted (null). A TTL that only
    ran down while the request ran is not a write."""
    out: dict[str, Any] = {}
    for key, entry in after.items():
        old = before.get(key)
        if (
            old is None
            or old['type'] != entry['type']
            or old['value'] != entry['value']
            or entry['ttl'] > old['ttl'] >= 0
        ):
            out[key] = entry
    for key in before:
        if key not in after:
            out[key] = None
    return out


@emitter('chat_events')
def _chat_events(run: Run):
    def finish():
        if run.case['unit'] != 'chat-save':
            return None
        from utils.metrics import OMI_PRODUCT_EVENT_TOTAL

        return [
            sample.labels
            for metric in OMI_PRODUCT_EVENT_TOTAL.collect()
            for sample in metric.samples
            if sample.name == 'omi_product_event_total' and sample.labels['event'] == 'chat_message_sent'
            for _ in range(int(sample.value))
        ]

    return finish


@emitter('redis_changed')
def _redis_changed(run: Run):
    """Every Redis key the request wrote or deleted. A key or value naming the run's own
    emulator project carries `<project>` instead, which a Go replay substitutes the same way."""
    before = _redis_state(run.fake_redis)

    def finish():
        written = redis_changes(before, _redis_state(run.fake_redis))
        return json.loads(json.dumps(written).replace(run.project, PROJECT)) if written else None

    return finish


@emitter('memory_events')
def _memory_events(run: Run):
    """The import endpoint counts every submitted item, including duplicates."""

    def finish():
        if run.case['unit'] != 'memory-imports':
            return None
        from utils.metrics import OMI_PRODUCT_EVENT_TOTAL, OMI_PRODUCT_EVENT_USER_DAILY_OVER_TOTAL

        events = {}
        for counter in (OMI_PRODUCT_EVENT_TOTAL, OMI_PRODUCT_EVENT_USER_DAILY_OVER_TOTAL):
            for family in counter.collect():
                for sample in family.samples:
                    if sample.name.endswith('_total') and sample.labels.get('event') == 'memory_created':
                        labels = ','.join(f'{k}={v}' for k, v in sorted(sample.labels.items()))
                        events[sample.name + ':' + labels] = int(sample.value)
        return events

    return finish


@emitter('redis_after')
def _redis_after(run: Run):
    """The values of `given.redis_observe`, null for an absent key."""
    keys = run.case['given'].get('redis_observe') or []

    def finish():
        if not keys:
            return None
        values = {key: run.fake_redis.get(key) for key in keys}
        return {key: value.decode('utf-8') if value is not None else None for key, value in values.items()}

    return finish


@emitter('taps')
def _taps(run: Run):
    """The conversations read stack's component boundaries (conv_taps.py); other units: none."""
    from .conv_taps import start

    return start(run)


def _quiesce(cost: _Cost, baseline: set) -> bool:
    """Wait until no executor has work, no new thread is alive and the Firestore counters are still."""
    import utils.executors as executors

    deadline = time.monotonic() + QUIESCE_SECONDS
    stable, last = 0, -1
    while time.monotonic() < deadline:
        busy = False
        for executor in executors._ALL_EXECUTORS:
            queue = getattr(executor, '_work_queue', None)
            workers = getattr(executor, '_threads', None) or ()
            idle = getattr(getattr(executor, '_idle_semaphore', None), '_value', len(workers))
            if (queue is not None and queue.qsize() > 0) or idle < len(workers):
                busy = True
        pooled = {t for executor in executors._ALL_EXECUTORS for t in (getattr(executor, '_threads', None) or ())}
        strays = [
            t for t in threading.enumerate() if not t.daemon and t.is_alive() and t not in baseline and t not in pooled
        ]
        now = cost.total()
        stable = stable + 1 if not busy and not strays and now == last else 0
        last = now
        if stable >= 3:
            return True
        time.sleep(0.05)
    return False


def _mask_server_time(value: Any, window: tuple[float, float], hits: list[str], pointer: str = '') -> Any:
    """Replace every instant that lies inside the real execution window with one sentinel.

    The clock is frozen, so a stored or returned instant near the real time can only come
    from the store's server timestamp or from `time.time()`. Each hit is reported; the case
    must name the rule that excuses it.
    """
    low, high = window[0] - 2.0, window[1] + 2.0

    def inside(seconds: float) -> bool:
        return low <= seconds <= high

    if isinstance(value, dict):
        if set(value) == {'timestampValue'} and isinstance(value['timestampValue'], str):
            if inside(parse_instant(value['timestampValue']).timestamp()):
                hits.append(pointer)
                return {'timestampValue': SERVER_TIME}
            return value
        return {k: _mask_server_time(v, window, hits, f'{pointer}/{_escape(k)}') for k, v in value.items()}
    if isinstance(value, list):
        return [_mask_server_time(v, window, hits, f'{pointer}/{i}') for i, v in enumerate(value)]
    if isinstance(value, str) and ISO_TIME.match(value):
        try:
            instant = parse_instant(value)
        except ValueError:
            # A validation error can echo a timestamp with an invalid hour.
            return value
        if inside(instant.timestamp()):
            hits.append(pointer)
            return SERVER_TIME
    if isinstance(value, str) and EPOCH_NANOS.search(value):
        # A Redis value can embed `time.time_ns()`, which the frozen clock does not cover.
        def masked(match: re.Match) -> str:
            if not inside(int(match.group(0)) / 1e9):
                return match.group(0)
            hits.append(pointer)
            return SERVER_TIME

        return EPOCH_NANOS.sub(masked, value)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if inside(float(value)) or inside(float(value) / 1000.0):
            hits.append(pointer)
            return SERVER_TIME
    return value


def _escape(key: str) -> str:
    return key.replace('~', '~0').replace('/', '~1')


def _response_headers(response) -> dict[str, str]:
    out: dict[str, str] = {}
    for name, value in response.headers.multi_items():
        name = name.lower()
        if name in TRANSPORT_HEADERS:
            continue
        out[name] = f'{out[name]}, {value}' if name in out else value
    return out


def _response_body(response) -> Any:
    if not response.content:
        return None
    if 'json' in response.headers.get('content-type', ''):
        return response.json()
    if response.headers.get('content-type') in ('audio/wav', 'audio/mpeg', 'application/octet-stream'):
        return {'$base64': base64.b64encode(response.content).decode()}
    return {'$text': response.text}


def _request_args(when: dict) -> dict:
    request: dict[str, Any] = {
        'params': [tuple(pair) for pair in when.get('query') or []],
        'headers': [tuple(pair) for pair in when.get('headers') or []],
    }
    bodies = [field for field in ('text', 'body', 'json') if when.get(field) is not None]
    if len(bodies) > 1:
        raise ValueError('when.text, when.body and when.json are mutually exclusive')
    if bodies:
        field = bodies[0]
        if field == 'json':
            request['json'] = when[field]
        else:
            request['content'] = when[field].encode('utf-8')
    return request


@contextmanager
def _redis_outage(fake_redis):
    pool = fake_redis.connection_pool
    connection = pool.get_connection('PING')
    server = connection._server
    pool.release(connection)
    connected = server.connected
    server.connected = False
    try:
        yield
    finally:
        server.connected = connected


@contextmanager
def _request_clock(instant: _dt.datetime):
    from grpc import _channel, _common, _utilities

    # gRPC compares Python's absolute deadlines with the native wall clock.
    real_time = SimpleNamespace(**vars(time))
    with ExitStack() as stack:
        for module in (_channel, _common, _utilities):
            stack.enter_context(patch.object(module, 'time', real_time))
        stack.enter_context(patch.object(time, 'time', instant.timestamp))
        yield


def _csat_clock(module, instant: _dt.datetime):
    return patch.object(module, 'time', SimpleNamespace(time=instant.timestamp))


def run_case(case: dict, project: str, emulator_host: str) -> dict:
    """Record one case. Returns {'then': ..., 'errors': [...]}; errors means not admitted."""
    given, when = case['given'], case['when']
    unit = case['unit']
    request = _request_args(when)
    if unit == "synchttp-audio-file":
        request["follow_redirects"] = False
    clock = parse_instant(given.get('clock') or DEFAULT_CLOCK)
    if abs(clock.timestamp() - time.time()) < 86400:
        return {
            'then': None,
            'errors': ['given.clock is within a day of the real time; pick a fixed past or future instant'],
        }
    freeze_clock(clock)
    seed_ids(int(given.get('id_seed') or 1))

    emulator = Emulator(emulator_host, project)
    stub = ProviderStub(given.get('providers') or [])
    blocked, cost = _Blocked(), _Cost()
    try:
        from testing.firestore_operation_meter import install_firestore_meter, measure

        install_firestore_meter()
        _count_query_shape(cost)
        app, fake_redis = _hermetic_app(project, stub, blocked, unit, given.get('env'))
        if unit in {'synchttp-capture-upload', 'synchttp-capture-intake'}:
            from routers import sync

            prepare = sync.prepare_sync_uploads

            def observe(files, uid):
                for member in files:
                    pos = member.file.tell()
                    digest = hashlib.sha256(member.file.read()).hexdigest()
                    member.file.seek(pos)
                    stub.calls.append(dict(lane='sync.intake', method='POST', path=member.filename, body_sha256=digest))
                return prepare(files, uid)

            sync.prepare_sync_uploads = observe
        if unit.startswith('synchttp-audio-') and given.get('rule'):
            from utils import omi_flags

            key = 'free-history-30d'
            rule = omi_flags.FlagRule.from_doc(key, given['rule'])
            omi_flags.snapshot = lambda: omi_flags.Snapshot(version=1, rules={key: rule})
            omi_flags.snapshot_age_seconds = lambda: 0
        if unit == 'chunk-diagnostics':
            from google.auth.credentials import AnonymousCredentials
            from google.cloud import firestore_admin_v1

            from database import chunk_diagnostics
            from utils import omi_flags

            admin = firestore_admin_v1.FirestoreAdminClient(
                transport='rest', credentials=AnonymousCredentials(), client_options={'api_endpoint': stub.url}
            )
            chunk_diagnostics._schema_client = lambda: admin
            key = 'mobile-private-chunk-diagnostics'
            rule = omi_flags.FlagRule.from_doc(key, given['rule'])
            omi_flags.snapshot = lambda: omi_flags.Snapshot(version=1, rules={key: rule})

        # A seeded document's update time is a server timestamp too; under load seeding runs
        # seconds before the request, so the masked window starts here.
        seeded = time.time()
        emulator.clear()
        emulator.seed(given_documents(given))
        seeded_mutation = (
            unit == 'convwrite'
            and when['path'].endswith('/mutations')
            and isinstance(request.get('json'), dict)
            and request['json'].get('base_revision') == '<seed-revision>'
        )
        if seeded_mutation:
            from database._client import db

            path = next(p for p in given_documents(given) if '/conversations/' in p)
            revision = db.document(path).get().update_time
            request['json'] = dict(request['json'], base_revision=revision.isoformat())
        _seed_side_stores(given, fake_redis)
        before = emulator.dump()
        run = Run(case=case, project=project, app=app, fake_redis=fake_redis, emulator=emulator)
        finishers = {field: start(run) for field, start in EMITTERS.items()}

        import logging

        from fastapi.testclient import TestClient

        logging.disable(logging.CRITICAL)
        client = TestClient(app, raise_server_exceptions=False, follow_redirects=unit != 'voice-proxy')
        if unit == 'fair-use':
            for _ in range(given.get('prior_case_lookups', 0)):
                assert client.get('/v1/fair-use/case/missing/status').status_code == 404
        baseline = set(threading.enumerate())
        started = time.time()
        with ExitStack() as stack:
            stream = None
            if unit == 'agent-inbox' and 'wake' in given:
                from .inbox import wake_stream

                stream = stack.enter_context(wake_stream(given))
            if unit in ('app-notification', 'app-reviews'):
                from utils import notifications

                if unit == 'app-reviews':
                    from database import auth as directory

                    record = SimpleNamespace(
                        uid='uid-test-w1', email=None, email_verified=False, phone_number=None,
                        display_name='Test', photo_url=None, disabled=False
                    )
                    stack.enter_context(patch.object(directory, '_firebase_get_user', return_value=record))

                def local_send(messages):
                    replies = []
                    for message in messages:
                        payload = json.dumps({'message': json.loads(str(message))}).encode()
                        status, _ = stub.answer('POST', '/v1/projects/demo-parity/messages:send', payload)
                        replies.append(SimpleNamespace(success=status == 200))
                    return SimpleNamespace(responses=replies)

                stack.enter_context(patch.object(notifications, '_send_messages', local_send))
                stack.enter_context(patch('uuid.uuid4', return_value=parity_id(7, 0)))
            if unit == 'app-removal':
                from database.cache import get_pubsub_manager

                publisher = get_pubsub_manager().redis_client
                publish = publisher.publish
                invalidations = []

                def observe_publish(channel, payload):
                    invalidations.append({'channel': channel, 'payload': json.loads(payload)})
                    return publish(channel, payload)

                stack.enter_context(patch.object(publisher, 'publish', observe_publish))
            if unit == 'app-reauthorize':
                from utils import http_client

                async def local_metadata(url):
                    assert url.startswith('http://mcp.test/')
                    return [(url.replace('http://mcp.test', stub.url), {'headers': {}, 'extensions': {}})]

                stack.enter_context(patch.object(http_client, 'safe_request_targets_async', local_metadata))
                stack.enter_context(patch('secrets.token_urlsafe', lambda size: 'A' * ((size * 8 + 5) // 6)))
            if unit == 'integration-callback':
                from utils.integrations_registry import INTEGRATION_PROVIDERS

                oauth = INTEGRATION_PROVIDERS['google_calendar']['oauth']
                stack.enter_context(patch.dict(oauth, token_endpoint=stub.url + '/token'))
            if unit == 'integration-url':
                stack.enter_context(patch('secrets.token_urlsafe', return_value='A' * 43))
            if unit == 'app-keys' and when['method'] == 'POST':
                from routers import apps

                stack.enter_context(patch.object(apps, 'ULID', return_value='01KDYAK3830000000000000000'))
                stack.enter_context(patch('secrets.token_hex', lambda size: bytes(range(size)).hex()))
            if unit == 'app-thumbnails':
                from google.auth.credentials import AnonymousCredentials
                from google.cloud.storage.client import Client as StorageClient
                from routers import apps
                from utils.other import storage

                host = 'http://127.0.0.1:19199'
                stack.enter_context(patch.dict(os.environ, STORAGE_EMULATOR_HOST=host))
                gcs = StorageClient(project='demo-app-thumbnail', credentials=AnonymousCredentials())
                assert gcs._connection.API_BASE_URL == host
                bucket = gcs.bucket('demo-app-thumbnails')
                thumbnail = '01KDYAK383000000000000000' + '0123456789A'[given['id_seed']]
                blob = bucket.blob(thumbnail + '.jpg')
                if blob.exists():
                    blob.delete()
                stack.enter_context(patch.object(storage, 'storage_client', gcs))
                stack.enter_context(patch.object(storage, 'app_thumbnails_bucket', bucket.name))
                stack.enter_context(patch.object(apps, 'ULID', return_value=thumbnail))
                size = 10 * 1024 * 1024
                request['content'] = request['content'].replace(b'<exact>', b'x' * size).replace(b'<over>', b'x' * (size + 1))
            if unit == 'app-token':
                from routers import oauth

                def verify_fixture(token):
                    if token == 'invalid':
                        raise oauth.firebase_admin.auth.InvalidIdTokenError('test')
                    if token != 'verified':
                        raise ValueError('test')
                    return {'uid': 'uid-test-w1'}

                stack.enter_context(patch.object(oauth.firebase_admin.auth, 'verify_id_token', verify_fixture))
                if given.get('providers'):
                    def local_status(url):
                        assert url.startswith('http://setup.test/')
                        return url.replace('http://setup.test', stub.url), {'headers': {}, 'extensions': {}}

                    stack.enter_context(patch.object(oauth, 'safe_request_target', local_status))
            if unit == 'app-installs' and given.get('providers'):
                from routers import apps

                def local_setup(url):
                    assert url.startswith('http://setup.test/')
                    return [(url.replace('http://setup.test', stub.url), {'headers': {}, 'extensions': {}})]

                stack.enter_context(patch.object(apps, 'safe_request_targets', local_setup))
            if unit == 'auto-model':
                from routers import auto_model

                stack.enter_context(patch.object(auto_model, 'AA_URL', stub.url + urlsplit(auto_model.AA_URL).path))
            if unit == 'chat-smith':
                import langsmith.client

                stack.enter_context(patch.object(langsmith.client, 'uuid7', _uuid.uuid4))
            if unit in {'developer-keys', 'developer-write'}:
                from firebase_admin import auth

                def fixture_identity(token):
                    if token != 'fixture-uid-test-w1':
                        raise ValueError('unknown test token')
                    return {'uid': 'uid-test-w1'}

                stack.enter_context(patch.object(auth, 'verify_id_token', fixture_identity))
                if unit == 'developer-write':
                    import secrets

                    stack.enter_context(patch.object(secrets, 'token_hex', lambda size: 'ab' * size))
            if unit == 'messaging-proofs':
                from database import messaging

                stack.enter_context(patch.object(messaging.secrets, 'token_bytes', lambda n: bytes(range(n))))
            if unit == 'telemetry':
                from database import csat

                stack.enter_context(_csat_clock(csat, clock))
            if given.get('clock'):
                stack.enter_context(_request_clock(clock))
            stack.enter_context(measure(cost))
            # The outage covers the request and its background work; the emitters read the
            # fake afterwards, as they do for every other case.
            with _redis_outage(fake_redis) if given.get('redis_down') else nullcontext():
                response = client.request(when['method'], when['path'], **request)
                quiet = _quiesce(cost, baseline)
            # Emitters finish before the frozen `time.time` is released: fakeredis stamps each
            # expiry on that clock, so a key written with a TTL reads as expired on the real one.
            emitted = {field: finish() for field, finish in finishers.items()}
            if stream:
                emitted['redis_changed'] = {**(emitted['redis_changed'] or {}), **stream()}
        finished = time.time()
        after = emulator.dump()
        if seeded_mutation:
            from database.conversation_mutations import _fingerprint

            for path, document in after.items():
                if '/mutation_receipts/' in path:
                    digest = document['fields']['fingerprint']
                    if digest['stringValue'] != _fingerprint(revision, request['json']['operation']):
                        raise ValueError('wrong seeded mutation fingerprint')
                    digest['stringValue'] = '<seed-fingerprint>'
    finally:
        stub.close()

    if unit == 'chat-share':
        for call in stub.calls:
            call['path'] = call['path'].replace(project, PROJECT)
    errors: list[str] = []
    if not quiet:
        errors.append(f'background work did not finish within {QUIESCE_SECONDS:.0f}s: not deterministic')
    errors.extend(f'outbound network attempt: {attempt}' for attempt in blocked.attempts)
    errors.extend(f'provider call matched no given.providers row: {c["method"]} {c["path"]}' for c in stub.unmatched)

    hits: list[str] = []
    window = (min(seeded, started), finished)
    body = _response_body(response)
    if unit == 'app-pending' and response.status_code == 200:
        from database.apps import db

        for item in body:
            if 'review_version' in item:
                snapshot = db.collection('plugins_data').document(item['id']).get()
                if item['review_version'] != snapshot.update_time.rfc3339():
                    errors.append('expected the stored submission version')
                item['review_version'] = '<update_time>'
    then = {
        'status': response.status_code,
        'headers': _response_headers(response),
        'body': _mask_server_time(body, window, hits, '/body'),
        'firestore_after': _mask_server_time(changed_documents(before, after), window, hits, '/firestore_after'),
        'effects': json.loads(json.dumps(stub.calls).replace(project, PROJECT)) if unit == 'chunk-diagnostics' else stub.calls,
        'cost': {**cost.summary(), 'llm_calls': stub.llm_calls(), 'llm_prompt_bytes': stub.prompt_bytes},
    }
    if unit == 'entity-pages':
        reveal_offers(then['firestore_after'])
    if unit == 'app-thumbnails':
        then['thumbnail'] = None
        if blob.exists():
            blob.reload()
            then['thumbnail'] = {
                'sha256': hashlib.sha256(blob.download_as_bytes()).hexdigest(),
                'type': blob.content_type,
                'cache': blob.cache_control,
            }
            blob.delete()
    if unit == 'app-installs':
        from utils.product_metrics import OMI_PRODUCT_EVENT_TOTAL

        then['events'] = [
            {**sample.labels, 'count': int(sample.value)}
            for metric in OMI_PRODUCT_EVENT_TOTAL.collect()
            for sample in metric.samples
            if sample.name == 'omi_product_event_total' and sample.labels.get('event') == 'app_enabled'
        ]
    if unit == 'app-removal':
        then['invalidations'] = invalidations
    if unit == 'integration-callback':
        then['body'] = {'$html_sha256': hashlib.sha256(response.content).hexdigest()}
    if unit == 'app-oauth' and response.status_code == 200:
        token = response.cookies['omi_oauth_csrf']
        if not re.fullmatch(r'[A-Za-z0-9_-]{43}', token) or response.text.count(token) != 1:
            errors.append('unexpected OAuth form token')
        html = response.text.replace(token, '<csrf>').replace(project, '<project>')
        then['headers']['set-cookie'] = then['headers']['set-cookie'].replace(token, '<csrf>')
        then['body'] = {'$html_sha256': hashlib.sha256(html.encode()).hexdigest()}
    if unit == 'convwrite' and when['path'] == '/v1/home/feed/prepare':
        from .snapshot import compact
        from utils.encryption import decrypt

        for path, doc in then['firestore_after'].items():
            if '/conversations/' in path and doc and 'home_display' in doc['fields']:
                display = doc['fields']['home_display']
                display['stringValue'] = compact(json.loads(decrypt(display['stringValue'], path.split('/')[1]))).decode()
    for field, value in emitted.items():
        if value is not None:
            then[field] = _mask_server_time(value, window, hits, '/' + field)
    if hits and 'server-timestamp-in-window' not in (case.get('normalize') or []):
        errors.append(
            'a value follows the real clock, not given.clock, at ' + ', '.join(sorted(hits)[:5]) + '. If it is the '
            "store's server timestamp, add \"server-timestamp-in-window\" to the case's normalize list; "
            'otherwise the behaviour is not deterministic and cannot be a case'
        )
    return {'then': then, 'errors': errors}


def reveal_offers(documents):
    """Compare decrypted offer fields. The random envelope nonce differs on every write."""
    from utils.encryption import decrypt

    for path, doc in documents.items():
        if '/review_answers/' not in path or not doc:
            continue
        for name in ('item', 'source'):
            wrapper = doc['fields'][name]['mapValue']['fields']['review_encrypted_v1']
            raw = wrapper.pop('stringValue')
            wrapper['decoded'] = json.loads(decrypt(raw, path.split('/')[1]))
