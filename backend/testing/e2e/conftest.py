"""
Pytest configuration and shared fixtures for hermetic e2e tests.

The harness imports the REAL FastAPI backend and uses fake or disabled
external-service boundaries for the v1 scenarios. Tests fail on non-local
network attempts so accidental real service calls are surfaced.
"""

import json
import os
import socket
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Generator

# ─── CRITICAL: Patch Google auth BEFORE any Firestore import ──────────
# database/_client.py calls firestore.Client() at MODULE level (line 14).
# If google.auth.default tries real credentials → DefaultCredentialsError.
# We intercept it here so the client constructor never hits the network.
import google.auth.credentials
import google.auth as _ga_mod

_original_ga_default = getattr(_ga_mod, 'default', None)


def _fake_google_auth_default(scopes=None, request=None, **kwargs):
    """Return anonymous credentials so Google clients can construct without ADC lookup."""
    return google.auth.credentials.AnonymousCredentials(), "test-e2e-project"


if _original_ga_default is not None:
    _ga_mod.default = _fake_google_auth_default

import dotenv
import pytest

# ─── Paths ──────────────────────────────────────────────────────────────

E2E_DIR = Path(__file__).parent
BACKEND_DIR = E2E_DIR.parent.parent
PROJECT_ROOT = BACKEND_DIR.parent

# Insert backend dir first so `from database import ...` resolves
backend_str = str(BACKEND_DIR)
if backend_str not in sys.path:
    sys.path.insert(0, backend_str)

# Also insert e2e dir for fakes package
e2e_str = str(E2E_DIR)
if e2e_str not in sys.path:
    sys.path.insert(0, e2e_str)


# ─── Environment variables (set BEFORE any omi imports) ────────────────


def _set_e2e_env():
    """Configure environment so the backend runs in hermetic test mode.

    Deliberately overwrite external-service credentials instead of using
    setdefault() so a developer's shell cannot leak real API keys into e2e runs.
    """
    os.environ["PYTHON_DOTENV_DISABLED"] = "1"
    os.environ["LOCAL_DEVELOPMENT"] = "true"
    os.environ["OMI_ENV_STAGE"] = "offline"
    # The fake vector index exercises the legacy Pinecone paths.
    os.environ.setdefault("OMI_PINECONE_ENABLED", "true")
    os.environ["ENCRYPTION_SECRET"] = "test-encryption-secret-for-e2e-testing-32chars!"
    os.environ["FIREBASE_PROJECT_ID"] = "test-e2e-project"
    os.environ["GOOGLE_CLOUD_PROJECT"] = "test-e2e-project"
    os.environ.pop("SERVICE_ACCOUNT_JSON", None)
    os.environ.pop("GOOGLE_APPLICATION_CREDENTIALS", None)
    os.environ.pop("FIREBASE_AUTH_CREDENTIALS_PATH", None)
    os.environ["REDIS_DB_HOST"] = "localhost"
    os.environ["REDIS_DB_PORT"] = "6379"
    os.environ["REDIS_DB_PASSWORD"] = ""
    os.environ["DEEPGRAM_API_KEY"] = "fake-deepgram-key"
    os.environ["OPENAI_API_KEY"] = "fake-openai-key"
    os.environ["ANTHROPIC_API_KEY"] = "fake-anthropic-key"
    os.environ["OPENROUTER_API_KEY"] = "fake-openrouter-key"
    os.environ["GOOGLE_API_KEY"] = "fake-google-key"
    # database/vector_db.py intentionally skips Pinecone only when this env var is absent.
    # An empty string still triggers Pinecone(api_key='') and fails at import time.
    os.environ.pop("PINECONE_API_KEY", None)
    os.environ["TYPESENSE_HOST"] = "localhost"
    os.environ["TYPESENSE_HOST_PORT"] = "8108"
    os.environ["TYPESENSE_API_KEY"] = "fake-typesense-key"
    # The hermetic harness runs no Typesense server: the write gate below
    # stops index upserts, and the runtime seam routing in
    # _create_backend_app keeps the ungated privacy deletes and lazy keyword
    # searches off the refused dummy port too. The projection is covered by
    # tests/unit/test_conversation_typesense_index.py.
    os.environ["TYPESENSE_CONVERSATION_INDEX_WRITES"] = "0"
    os.environ["BUCKET_SPEECH_PROFILES"] = "speech-profiles"
    os.environ["BUCKET_POSTPROCESSING"] = "postprocessing"
    os.environ["BUCKET_PRIVATE_CLOUD_SYNC"] = "omi-private-cloud-sync"
    os.environ["BUCKET_TEMPORAL_SYNC_LOCAL"] = "sync-temporal"
    os.environ["BUCKET_MEMORIES_RECORDINGS"] = "memories-recordings"
    os.environ["BUCKET_APP_THUMBNAILS"] = "app-thumbnails"
    os.environ["BUCKET_CHAT_FILES"] = "chat-files"
    os.environ["BUCKET_DESKTOP_UPDATES"] = "desktop-updates"
    os.environ["DEV_WEBHOOK_RETRY_DELAYS"] = "0,0,0"
    os.environ["SYNC_DISPATCH_MODE"] = "inline"
    # 113 in-process e2e tests hammer MemoryService through the real admission
    # path; the process-wide RetryAllowance (8 tokens, 1/s refill) sheds
    # legitimate bursts as 503 "Memory read admission exhausted". Raise the
    # burst and reset the shared allowance for the harness, mirroring the
    # cursor-suite isolation.
    import utils.memory.read_resilience as _rr

    os.environ["OMI_MEMORY_READ_RETRY_BURST"] = "64"
    _rr._retry_allowance = _rr.RetryAllowance()
    os.environ["AUDIO_MERGE_DISPATCH_MODE"] = "inline"
    # Disable Stripe validation so startup doesn't fail.
    os.environ["STRIPE_SECRET_KEY"] = ""
    os.environ["ADMIN_KEY"] = ""
    for proxy_var in (
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "ALL_PROXY",
        "NO_PROXY",
        "http_proxy",
        "https_proxy",
        "all_proxy",
        "no_proxy",
    ):
        os.environ.pop(proxy_var, None)


def _disabled_load_dotenv(*args, **kwargs):
    """Prevent backend/main.py from rehydrating real local secrets from .env."""
    return False


_set_e2e_env()
dotenv.load_dotenv = _disabled_load_dotenv


# ─── Network guard ──────────────────────────────────────────────────────

_ALLOWED_NETWORK_HOSTS = {"127.0.0.1", "::1", "localhost", "0.0.0.0"}
_original_socket_connect = socket.socket.connect
_original_socket_connect_ex = socket.socket.connect_ex
_original_socket_sendto = socket.socket.sendto
_original_create_connection = socket.create_connection
_original_getaddrinfo = socket.getaddrinfo


def _host_from_address(address):
    if isinstance(address, tuple) and address:
        return address[0]
    return None


def _assert_local_address(address):
    host = _host_from_address(address)
    if host is None or host in _ALLOWED_NETWORK_HOSTS:
        return
    raise AssertionError(f"Hermetic e2e blocked outbound network connection to {host!r}")


def _guarded_socket_connect(self, address):
    _assert_local_address(address)
    return _original_socket_connect(self, address)


def _guarded_socket_connect_ex(self, address):
    _assert_local_address(address)
    return _original_socket_connect_ex(self, address)


def _guarded_socket_sendto(self, data, *args):
    if len(args) == 1:
        address = args[0]
    elif len(args) == 2:
        address = args[1]
    else:
        raise TypeError("sendto expected address or flags,address")
    _assert_local_address(address)
    return _original_socket_sendto(self, data, *args)


def _guarded_create_connection(address, timeout=None, source_address=None, *args, **kwargs):
    _assert_local_address(address)
    return _original_create_connection(address, timeout=timeout, source_address=source_address, *args, **kwargs)


def _guarded_getaddrinfo(host, port, *args, **kwargs):
    if host is not None and host not in _ALLOWED_NETWORK_HOSTS:
        # RFC 6761 reserves the ".test" TLD so it can never resolve on the real
        # DNS, which makes it the natural fixture domain for hermetic suites.
        # Newer config-time validators (SSRF guards resolving webhook targets)
        # need a successful public-class resolution, so answer reserved .test
        # names with a deterministic public address instead of tripping the
        # guard: nothing leaves the process because real connects stay guarded
        # below. A real DNS lookup must never happen, and a non-.test host
        # still fails exactly as before.
        hostname = host.decode("idna") if isinstance(host, bytes) else host
        if hostname.lower().endswith(".test") or hostname.lower() == "test":
            # Mirror the shape and public-class answer the SSRF unit tests use
            # (AF_INET, 8.8.8.8): deterministic on every runner, and the only
            # address class the config-time validator accepts.
            return [
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 0)),
            ]
        raise AssertionError(f"Hermetic e2e blocked DNS lookup for {host!r}")
    return _original_getaddrinfo(host, port, *args, **kwargs)


socket.socket.connect = _guarded_socket_connect
socket.socket.connect_ex = _guarded_socket_connect_ex
socket.socket.sendto = _guarded_socket_sendto
socket.create_connection = _guarded_create_connection
socket.getaddrinfo = _guarded_getaddrinfo


# ─── Fake service initialization ───────────────────────────────────────


@pytest.fixture(scope="session")
def fake_firestore():
    """Session-scoped MockFirestore — initialized once, shared across all tests."""
    from fakes.firestore import setup_fake_firestore, teardown_fake_firestore

    store = setup_fake_firestore()
    yield store
    teardown_fake_firestore()


@pytest.fixture(scope="session")
def fake_redis():
    """Session-scoped FakeRedis — initialized once."""
    from fakes.redis import setup_fake_redis, teardown_fake_redis

    r = setup_fake_redis()
    yield r
    teardown_fake_redis()


@pytest.fixture(scope="session")
def fake_storage():
    """Session-scoped temp-dir storage fake."""
    from fakes.storage import setup_fake_storage, teardown_fake_storage

    s = setup_fake_storage()
    yield s
    teardown_fake_storage()


# ─── Deterministic process teardown ─────────────────────────────────────

# Measured on a green suite (2026-10-27, run 40513231489 job 122220618067):
# the atexit chain itself completes in ~12ms, but pytest's own exit path
# (~1.7s) plus C-level interpreter teardown of the fully imported backend
# (~1.75s) both have to fit inside the wrapper's E2E_PYTEST_TIMEOUT budget
# after a 112.74s session, and the wrapper SIGTERMed green runs. Leaving the
# pub/sub manager and shared executors to atexit also ran their cleanup after
# pytest closed capture streams, producing `--- Logging error --- ...
# ValueError: I/O operation on closed file` noise. Stop that machinery
# explicitly at session end, while streams are open and with a hard budget,
# so a slow-teardown regression fails loudly here instead of silently eating
# the wrapper budget at process exit.
HERMETIC_SHUTDOWN_BUDGET_SECONDS = 5.0


def _teardown_hermetic_process_state() -> float:
    """Stop process-global background machinery the e2e session started.

    Must stay prompt and idempotent: the session fixture calls it at session
    end, and test_harness_guards.py replays it in a fresh interpreter to
    bound process exit. Returns elapsed seconds.
    """
    started = time.monotonic()

    # The Redis pub/sub manager is normally stopped by database.cache's
    # atexit hook — after pytest closed its capture streams. Stop it here and
    # clear the module state so the atexit hook becomes a no-op.
    import database.cache as cache_module

    manager = getattr(cache_module, "_pubsub_manager", None)
    if manager is not None:
        manager.stop()
    cache_module._pubsub_manager = None
    cache_module._initialized = False

    # Shared executors are likewise shut down by an atexit hook; cancel
    # queued work now instead of after the report is printed.
    import utils.executors as executors_module

    executors_module.shutdown_executors()

    # shutdown(wait=False) leaves idle workers parked on their work queue and
    # running workers mid-task. Both are non-daemon: threading._shutdown would
    # join them unboundedly at interpreter exit, silently eating the wrapper
    # budget after this teardown already passed. Deliver the None sentinels the
    # concurrent.futures atexit hook would push (executor._shutdown is already
    # set, so they stick), then bound the whole drain by the same budget below.
    pool_workers: set = set()
    for executor in executors_module._ALL_EXECUTORS:
        workers = getattr(executor, "_threads", None) or ()
        pool_workers.update(workers)
        work_queue = getattr(executor, "_work_queue", None)
        if work_queue is not None:
            for _ in workers:
                work_queue.put(None)

    # Every non-daemon thread that is not the main thread must be gone within
    # the budget: a leaked foreign thread stalls process exit the same way,
    # and a pool worker still alive past the budget means a task outlived the
    # session. Name whichever class is left.
    deadline = started + HERMETIC_SHUTDOWN_BUDGET_SECONDS
    strays: list = []
    lingering_workers: list = []
    while True:
        lingering_workers = [t for t in pool_workers if t.is_alive()]
        strays = [
            t
            for t in threading.enumerate()
            if t is not threading.main_thread() and not t.daemon and t.is_alive() and t not in pool_workers
        ]
        if (not strays and not lingering_workers) or time.monotonic() >= deadline:
            break
        time.sleep(0.05)
    elapsed = time.monotonic() - started
    if strays:
        names = ", ".join(sorted(t.name for t in strays))
        raise AssertionError(
            f"Hermetic e2e teardown left non-daemon thread(s) alive after {elapsed:.2f}s: {names}. "
            "They would stall process exit past the E2E_PYTEST_TIMEOUT wrapper budget."
        )
    if lingering_workers:
        names = ", ".join(sorted(t.name for t in lingering_workers))
        raise AssertionError(
            f"Shared executor worker(s) still alive after {elapsed:.2f}s: {names}. "
            "A task outlived the session and would stall process exit past the "
            "E2E_PYTEST_TIMEOUT wrapper budget."
        )
    if elapsed > HERMETIC_SHUTDOWN_BUDGET_SECONDS:
        raise AssertionError(
            f"Hermetic e2e teardown took {elapsed:.2f}s, over the {HERMETIC_SHUTDOWN_BUDGET_SECONDS:.1f}s budget."
        )
    return elapsed


@pytest.fixture(scope="session", autouse=True)
def _hermetic_process_shutdown():
    """Tear down process-global machinery deterministically at session end."""
    yield
    _teardown_hermetic_process_state()


# ─── Backend app factory (cached per-session) ───────────────────────────

_app_cache = None


def _install_hermetic_privacy_projection_fakes() -> None:
    """Confirm deletion at provider boundaries the hermetic stack does not run."""
    import database.vector_db as vector_db
    import utils.memory.atom_keyword_index as atom_keyword_index
    from fakes.vector_search import DeterministicEmbeddings, FakeVectorIndex

    if vector_db.index is None:
        embeddings = DeterministicEmbeddings()
        vector_db.embeddings = embeddings
        vector_db.index = FakeVectorIndex(embeddings)
        vector_db._pinecone_index_name = "hermetic-e2e-index"

    real_vector_delete = vector_db.delete_canonical_memory_vectors

    def delete_canonical_memory_vectors(uid: str, memory_id: str | None = None) -> bool:
        # Tests that install an in-memory Pinecone index still exercise its
        # real deletion path. With no index, the hermetic provider is absent,
        # so absence is already confirmed without weakening production code.
        if vector_db.index is None:
            return True
        return real_vector_delete(uid, memory_id)

    def delete_atom_keyword_doc(uid: str, memory_id: str, *, db_client=None) -> bool:
        del db_client
        return bool(uid and memory_id)

    def purge_user_atom_keyword_index(
        uid: str, *, db_client=None, force: bool = False, raise_on_failure: bool = False
    ) -> int:
        # Account deletion force-purges the user's keyword documents with
        # raise_on_failure=True. The hermetic stack runs no Typesense server,
        # so there is no index to purge and absence is already confirmed.
        del uid, db_client, force, raise_on_failure
        return 0

    vector_db.delete_canonical_memory_vectors = delete_canonical_memory_vectors
    atom_keyword_index.delete_atom_keyword_doc = delete_atom_keyword_doc
    atom_keyword_index.purge_user_atom_keyword_index = purge_user_atom_keyword_index


def _create_backend_app(fake_firestore_instance, fake_redis_instance, fake_storage_instance):
    """
    Create the real FastAPI app with patched dependencies.

    This is called once per session and cached. Returns the raw app object,
    not a TestClient (TestClient is created per-test for isolation).
    """
    global _app_cache
    if _app_cache is not None:
        return _app_cache

    from fakes.firestore import patch_google_firestore
    from fakes.redis import patch_redis_client
    from fakes.storage import patch_google_storage

    # Patch must happen before database/storage modules are imported
    patch_google_firestore()
    patch_redis_client()
    patch_google_storage()

    # Initialize Firebase Admin SDK with fake credentials
    import firebase_admin

    try:
        firebase_admin.get_app()
    except ValueError:
        try:
            firebase_admin.initialize_app(
                firebase_admin.credentials.Certificate(
                    {
                        "type": "service_account",
                        "project_id": "test-e2e-project",
                        "private_key_id": "fake",
                        "private_key": "fake",
                        "client_email": "fake@test-e2e-project.iam.gserviceaccount.com",
                        "client_id": "123",
                    }
                )
            )
        except Exception:
            pass  # May fail in test env; ok for LOCAL_DEVELOPMENT mode

    # Import the real FastAPI app (triggers all backend module imports)
    import main as backend_main

    # The hermetic stack runs no Typesense server, but the dummy env kept for
    # import-time client construction makes `typesense_configured()` true, so
    # every ungated index delete (conversation delete/finalize syncs) and lazy
    # keyword-search call attempted real HTTP against refused localhost:8108;
    # urllib3's retry ladder cost ~4s per attempt (~60s across the suite, the
    # bulk of the 112.74s CI session that outgrew the E2E_PYTEST_TIMEOUT
    # budget). Route the three runtime seams to instant hermetic behavior:
    # the two configured-guards take their designed `skipped_unconfigured`
    # branches, and the shared lazy client raises the same transient
    # `connection refused` the dead port produced, so fail-open keyword
    # search keeps its exact semantics. Typesense behavior itself is covered
    # by tests/unit/test_conversation_typesense_index.py.
    import utils.conversations.search as conversation_search
    import utils.conversations.typesense_index as conversation_index
    import utils.memory.atom_keyword_index as atom_keyword_index

    class _HermeticTypesenseClient:
        def __getattr__(self, name: str):
            raise ConnectionError(f"connection refused: hermetic e2e runs no Typesense server ({name})")

    conversation_search.client = _HermeticTypesenseClient()
    conversation_index.typesense_configured = lambda: False
    atom_keyword_index.typesense_configured = lambda: False

    _install_hermetic_privacy_projection_fakes()

    # Some backend modules bind ``db``/``r`` with ``from database._client import db``
    # or ``from database.redis_db import r`` at import time. If an import raced ahead
    # of the constructor monkeypatches above, relink those already-bound module
    # globals to the hermetic fakes so the e2e harness fails closed instead of
    # reaching Firestore/Redis on localhost or the public internet.
    import database._client as db_client
    import database.redis_db as redis_db

    old_db = db_client.db
    old_r = redis_db.r
    db_client.db = fake_firestore_instance
    redis_db.r = fake_redis_instance
    # Redis Script objects retain the client that registered them. Relinking
    # only redis_db.r leaves rate limits and other Lua-backed paths talking to
    # the developer's localhost Redis, which both violates hermeticity and leaks
    # counters across wrapper runs. Re-register every imported Lua script on
    # FakeRedis, including scripts owned by modules outside database.redis_db.
    for module in list(sys.modules.values()):
        if module is None:
            continue
        for attr_name, attr_value in list(vars(module).items()):
            try:
                script = vars(attr_value).get('script')
            except TypeError:
                continue
            if isinstance(script, str):
                setattr(module, attr_name, fake_redis_instance.register_script(script))
    for module in list(sys.modules.values()):
        if module is None:
            continue
        for attr_name, attr_value in list(vars(module).items()):
            try:
                if attr_value is old_db:
                    setattr(module, attr_name, fake_firestore_instance)
                elif attr_value is old_r:
                    setattr(module, attr_name, fake_redis_instance)
            except Exception:
                continue

    _app_cache = backend_main.app
    return _app_cache


# ─── Backend TestClient — function scoped for test isolation ─────────────


@pytest.fixture()
def client(fake_firestore, fake_redis, fake_storage):
    """
    Build a FastAPI TestClient wrapping the REAL omi backend.

    This is the core fixture — it patches Firestore/Redis at the network
    boundary, sets env vars, then imports and wraps the actual app.
    All router logic, auth, encryption, middleware runs for real.
    """
    app = _create_backend_app(fake_firestore, fake_redis, fake_storage)

    from fastapi.testclient import TestClient
    import logging

    logging.disable(logging.CRITICAL)
    tc = TestClient(app)
    yield tc
    logging.disable(logging.NOTSET)


# ─── Auth helpers ───────────────────────────────────────────────────────

DEV_UID = "123"
DEV_AUTH_HEADERS = {"Authori" + "zation": "Bearer dev-token"}


def _clear_hermetic_vector_state():
    from fakes.firestore import clear_partition_routes
    from fakes.vector_search import DeterministicEmbeddings, FakeVectorIndex

    clear_partition_routes()
    vector_db = sys.modules.get('database.vector_db')
    if vector_db is not None and isinstance(vector_db.index, FakeVectorIndex):
        # A fresh provider also resets request/indexed LSNs and embedding text caches.
        embeddings = DeterministicEmbeddings()
        vector_db.embeddings = embeddings
        vector_db.index = FakeVectorIndex(embeddings)
        vector_db._pinecone_index_name = 'hermetic-e2e-index'


@pytest.fixture(autouse=True)
def isolate_e2e_state(fake_firestore, fake_redis, fake_storage):
    """Clear mutable fake service state before and after each test."""
    from fakes.firestore import clear_user_data
    from fakes.storage import clear_fake_storage

    def clear_state():
        clear_user_data(DEV_UID)
        _clear_hermetic_vector_state()
        fake_redis.flushall()
        clear_fake_storage()
        # Memory reads share a process-wide admission burst. Independent E2E
        # cases must not spend each other's tokens; retain the real per-case
        # admission policy and refill/in-flight limits unchanged.
        from utils.memory import read_resilience

        read_resilience._retry_allowance = read_resilience.RetryAllowance()
        # Listen admission is process-local; the fixed E2E uid must start with
        # a fresh burst for each isolated test, just like the fake stores.
        try:
            from utils.listen_reconnect_budget import listen_reconnect_budget

            with listen_reconnect_budget._lock:
                listen_reconnect_budget._buckets.clear()
        except Exception:
            pass
        try:
            import utils.http_client as http_client

            http_client._webhook_circuit_breakers.clear()
        except Exception:
            pass
        try:
            from utils.stt.streaming import (
                _parakeet_circuit,
                _deepgram_circuit,
                _modulate_circuit,
                _soniox_circuit,
            )

            for circuit in (
                _parakeet_circuit,
                _deepgram_circuit,
                _modulate_circuit,
                _soniox_circuit,
            ):
                circuit.record_success()
        except Exception:
            pass
        try:
            import database.webhook_health as webhook_health

            webhook_health.r = fake_redis
            webhook_health._dev_failure_script = None
            webhook_health._record_failure_script = None
            webhook_health._record_success_script = None
        except Exception:
            pass
        try:
            import database.redis_db as redis_db

            redis_db.r = fake_redis
        except Exception:
            pass

    clear_state()
    yield
    clear_state()


@pytest.fixture()
def auth_headers():
    """Return dev-token auth headers for each test."""
    return dict(DEV_AUTH_HEADERS)


# ─── Test data fixtures ────────────────────────────────────────────────


@pytest.fixture()
def test_uid():
    """Return the fixed dev-test UID."""
    return DEV_UID


@pytest.fixture()
def live_user(fake_firestore, test_uid):
    """Model the persisted account behind authenticated usage-producing requests.

    Dev-token authentication alone does not create a user root. Seed it only
    for tests that require a live account; missing-root tests stay explicit.
    """
    user = fake_firestore.collection("users").document(test_uid)
    user.set({"id": test_uid})
    return user


@pytest.fixture()
def conversation_fixture():
    """Load conversation fixture data from JSON."""
    fixture_path = E2E_DIR / "fixtures" / "conversations.json"
    with open(fixture_path) as f:
        return json.load(f)


@pytest.fixture()
def memory_fixture():
    """Load memory fixture data from JSON."""
    fixture_path = E2E_DIR / "fixtures" / "memories.json"
    with open(fixture_path) as f:
        return json.load(f)


@pytest.fixture()
def action_item_fixture():
    """Load action item fixture data from JSON."""
    fixture_path = E2E_DIR / "fixtures" / "action_items.json"
    with open(fixture_path) as f:
        return json.load(f)


# ─── Utility fixtures ──────────────────────────────────────────────────


@pytest.fixture()
def fresh_uid():
    """Generate a unique UID per test for isolation."""
    import uuid

    return str(uuid.uuid4())


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@pytest.fixture()
def sample_conversation_data(fresh_uid):
    """Return dict suitable for creating a conversation via API."""
    return {
        "id": f"conv-{fresh_uid[:8]}",
        "created_at": _now_iso(),
        "started_at": _now_iso(),
        "finished_at": _now_iso(),
        "source": "omi",
        "language": "en",
        "structured": {
            "title": "Test Conversation",
            "overview": "A test conversation created by e2e harness",
            "emoji": "🧠",
            "category": "other",
            "action_items": [],
            "events": [],
        },
        "transcript_segments": [
            {
                "id": "seg-test-1",
                "text": "Hello, this is test transcript segment one.",
                "speaker": "SPEAKER_00",
                "is_user": True,
                "start": 0.0,
                "end": 2.5,
            },
            {
                "id": "seg-test-2",
                "text": "And this is segment two from the other speaker.",
                "speaker": "SPEAKER_01",
                "is_user": False,
                "start": 2.6,
                "end": 5.0,
            },
        ],
        "discarded": False,
        "status": "completed",
        "is_locked": False,
    }


@pytest.fixture()
def sample_memory_data():
    """Return dict suitable for creating a memory via POST /v3/memories."""
    return {
        "content": "Test memory content from e2e harness",
        "category": "interesting",
        "visibility": "public",
        "tags": ["test", "e2e"],
    }


@pytest.fixture()
def sample_action_item_data():
    """Return dict suitable for creating an action item via POST /v1/action-items."""
    return {
        "description": "Complete the e2e harness setup",
        "completed": False,
    }
