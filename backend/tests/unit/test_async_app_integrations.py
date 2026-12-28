"""Tests for async app integration fan-out (issue #6369 Phase 1).

Verifies that trigger_realtime_audio_bytes and trigger_realtime_integrations
use asyncio.gather + httpx instead of Thread+join + requests.
"""

import inspect
import logging
import os
import sys
import types
from collections import Counter
from unittest.mock import MagicMock, AsyncMock, patch

import pytest

os.environ.setdefault(
    "ENCRYPTION_SECRET",
    "omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv",
)

_BACKEND_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))

_database_stubs = [
    "database",
    "database._client",
    "database.account_deletion_marker",
    "database.conversation_markers",
    "database.mem_db",
    "database.redis_db",
    "database.memories",
    "database.conversations",
    "database.notifications",
    "database.users",
    "database.trends",
    "database.action_items",
    "database.folders",
    "database.calendar_meetings",
    "database.vector_db",
    "database.apps",
    "database.llm_usage",
    "database.chat",
    "database.pushd_app_integration_claims",
    "database.goals",
    "database.webhook_health",
]
_utils_stubs = [
    "utils.apps",
    "utils.notifications",
    "utils.conversations",
    "utils.conversations.factory",
    "utils.conversations.outgoing",
    "utils.conversations.render",
    "utils.conversations.search",
    "utils.llm",
    "utils.llm.clients",
    "utils.llm.proactive_notification",
    "utils.llm.temporal",
    "utils.llm.usage_tracker",
    "utils.llms",
    "utils.llms.memory",
    "utils.log_sanitizer",
    "utils.http_client",
    "utils.subscription",
    "utils.executors",
]
_RESTORED_MODULES = tuple(_database_stubs + _utils_stubs + ["utils.app_integrations"])
# The real "utils" parent package is intentionally left out: restoring child
# stubs below also removes any attributes _install_module attached to it.
# "database" is restored because this test temporarily replaces that parent.
_MISSING = object()
_saved_modules = {name: sys.modules.get(name, _MISSING) for name in _RESTORED_MODULES}
_BACKEND_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))


def _ensure_package(name, path):
    module = sys.modules.get(name)
    if not isinstance(module, types.ModuleType) or not hasattr(module, '__path__'):
        module = types.ModuleType(name)
        sys.modules[name] = module
    module.__path__ = [path]
    if '.' in name:
        parent_name, attr = name.rsplit('.', 1)
        parent = sys.modules.get(parent_name)
        if parent is not None:
            setattr(parent, attr, module)
    return module


def _install_module(name, module):
    sys.modules[name] = module
    if '.' in name:
        parent_name, attr = name.rsplit('.', 1)
        parent = sys.modules.get(parent_name)
        if parent is not None:
            setattr(parent, attr, module)


def _restore_stub_modules():
    for name in sorted(_RESTORED_MODULES, key=lambda module_name: module_name.count('.'), reverse=True):
        current = sys.modules.get(name)
        original = _saved_modules[name]
        if original is _MISSING:
            sys.modules.pop(name, None)
            if '.' in name:
                parent_name, attr = name.rsplit('.', 1)
                parent = sys.modules.get(parent_name)
                if parent is not None and getattr(parent, attr, _MISSING) is current:
                    delattr(parent, attr)
        else:
            sys.modules[name] = original
            if '.' in name:
                parent_name, attr = name.rsplit('.', 1)
                parent = sys.modules.get(parent_name)
                if parent is not None:
                    setattr(parent, attr, original)


_ensure_package("utils", os.path.join(_BACKEND_DIR, "utils"))

# Stub database modules
_db_pkg = types.ModuleType("database")
_db_pkg.__path__ = [os.path.join(_BACKEND_DIR, "database")]
_install_module("database", _db_pkg)
_install_module("database._client", MagicMock())
_deletion_marker_stub = types.ModuleType("database.account_deletion_marker")
_deletion_marker_stub.account_deletion_blocks_user_work = lambda _uid: False
_install_module("database.account_deletion_marker", _deletion_marker_stub)
_card_marker_stub = types.ModuleType("database.conversation_markers")
_card_marker_stub.ConversationMarkersUnavailable = type('ConversationMarkersUnavailable', (RuntimeError,), {})
_install_module("database.conversation_markers", _card_marker_stub)

for submod in [
    "redis_db",
    "memories",
    "conversations",
    "notifications",
    "users",
    "tasks",
    "trends",
    "action_items",
    "folders",
    "calendar_meetings",
    "vector_db",
    "apps",
    "llm_usage",
    "chat",
    "pushd_app_integration_claims",
    "goals",
    "webhook_health",
]:
    mod = types.ModuleType(f"database.{submod}")
    _install_module(f"database.{submod}", mod)

_install_module("database.mem_db", types.ModuleType("database.mem_db"))
sys.modules["database.mem_db"].get_proactive_noti_sent_at = MagicMock(return_value=None)
sys.modules["database.mem_db"].set_proactive_noti_sent_at = MagicMock()
sys.modules["database.redis_db"].get_generic_cache = MagicMock(return_value=None)
sys.modules["database.redis_db"].set_generic_cache = MagicMock()
sys.modules["database.redis_db"].delete_app_cache_by_id = MagicMock()
sys.modules["database.redis_db"].is_app_delivery_settled = MagicMock(return_value=False)
sys.modules["database.redis_db"].mark_app_delivery_settled = MagicMock()
sys.modules["database.redis_db"].r = MagicMock()
sys.modules["database.redis_db"].get_proactive_noti_sent_at = MagicMock(return_value=None)
sys.modules["database.redis_db"].set_proactive_noti_sent_at = MagicMock()
sys.modules["database.redis_db"].get_proactive_noti_sent_at_ttl = MagicMock(return_value=0)
sys.modules["database.redis_db"].incr_daily_notification_count = MagicMock()
sys.modules["database.redis_db"].get_daily_notification_count = MagicMock(return_value=0)
sys.modules["database.redis_db"].publish_proactive_message = MagicMock()
sys.modules["database.vector_db"].query_vectors_by_metadata = MagicMock(return_value=[])
sys.modules["database.apps"].record_app_usage = MagicMock()
sys.modules["database.apps"].get_app_by_id_db = MagicMock(return_value=None)
sys.modules["database.llm_usage"].record_llm_usage = MagicMock()
sys.modules["database.chat"].add_app_message = MagicMock(return_value={"id": "msg-1"})
sys.modules["database.chat"].get_app_messages = MagicMock(return_value=[])
sys.modules["database.pushd_app_integration_claims"].guarded_incr = MagicMock()
sys.modules["database.pushd_app_integration_claims"].guarded_set = MagicMock()
sys.modules["database.pushd_app_integration_claims"].publish_proactive_message = MagicMock()
sys.modules["database.notifications"].get_token_only = MagicMock(return_value=None)
sys.modules["database.notifications"].get_mentor_notification_frequency = MagicMock(return_value=0)
sys.modules["database.conversations"].get_conversations_by_id = MagicMock(return_value=[])
sys.modules["database.goals"].get_user_goals = MagicMock(return_value=[])
sys.modules["database.users"].get_user_language_preference = MagicMock(return_value="en")
sys.modules["database.webhook_health"].record_app_webhook_failure = MagicMock(return_value=0)
sys.modules["database.webhook_health"].record_app_webhook_success = MagicMock()
sys.modules["database.webhook_health"].is_app_webhook_disabled = MagicMock(return_value=False)
sys.modules["database.webhook_health"].disable_app_in_firestore = MagicMock()
sys.modules["database.webhook_health"].record_dev_webhook_failure = MagicMock(return_value=False)
sys.modules["database.webhook_health"].record_dev_webhook_success = MagicMock()
sys.modules["database.webhook_health"]._DEV_FAILURE_THRESHOLD = 100
# Graduated-response action codes; mirror database.webhook_health. utils.app_integrations
# imports these by name, so the stub has to carry them or the module fails to import.
sys.modules["database.webhook_health"].ACTION_NONE = 0
sys.modules["database.webhook_health"].ACTION_WARN_DAY1 = 1
sys.modules["database.webhook_health"].ACTION_WARN_DAY2 = 2
sys.modules["database.webhook_health"].ACTION_DISABLE = 3
sys.modules["database.webhook_health"].ACTION_REDIRECT_NOT_FOLLOWED = 4

_utils_pkg = sys.modules.get("utils")
if _utils_pkg is None:
    _utils_pkg = types.ModuleType("utils")
    sys.modules["utils"] = _utils_pkg
_utils_pkg.__path__ = [os.path.join(_BACKEND_DIR, "utils")]

for name in _utils_stubs:
    # Always install a fresh module instead of mutating an already-imported
    # production module and leaking mocked executor attributes to later tests.
    module = types.ModuleType(name)
    _install_module(name, module)

sys.modules["utils.conversations"].__path__ = [os.path.join(_BACKEND_DIR, "utils", "conversations")]
# The real utils.llm package is imported as a package (utils.llm.temporal).
# A ModuleType stub without __path__ makes that import fail collection.
sys.modules["utils.llm"].__path__ = [os.path.join(_BACKEND_DIR, "utils", "llm")]

sys.modules["utils.apps"].get_available_apps = MagicMock(return_value=[])
sys.modules["utils.notifications"].send_notification = MagicMock()
sys.modules["utils.notifications"].send_notification_async = AsyncMock()
sys.modules["utils.conversations.factory"].deserialize_conversations = MagicMock(return_value=[])
sys.modules["utils.conversations.outgoing"].as_sent = lambda uid, conversation, **_: conversation
sys.modules["utils.conversations.search"].keyword_search_conversation_ids = MagicMock(return_value=[])
sys.modules["utils.conversations.render"].conversations_to_string = MagicMock(return_value="")
sys.modules["utils.conversations.render"].conversation_to_dict = MagicMock(return_value={})


def _stub_redact_conversation_for_integration(conv):
    redacted = dict(conv)
    redacted.pop('geolocation', None)
    return redacted


sys.modules["utils.conversations.render"].redact_conversation_for_integration = (
    _stub_redact_conversation_for_integration
)
sys.modules["utils.conversations.render"].populate_speaker_names = MagicMock()
sys.modules["utils.conversations.render"].populate_folder_names = MagicMock()
sys.modules["utils.conversations.render"].serialize_datetimes = MagicMock(side_effect=lambda value: value)
sys.modules["utils.llm.clients"].generate_embedding = MagicMock(return_value=[0] * 3072)
sys.modules["utils.llm.clients"].get_llm = MagicMock()
sys.modules["utils.log_sanitizer"].sanitize = MagicMock(side_effect=lambda x: x)
sys.modules["utils.log_sanitizer"].sanitize_pii = MagicMock(side_effect=lambda x: x)

# Stub proactive_notification named imports
_proactive_mod = sys.modules["utils.llm.proactive_notification"]
_proactive_mod.MAX_DAILY_NOTIFICATIONS = 10

# Stub the current-date helper imported by utils.app_integrations. Keeping it
# inside this harness avoids pulling the real timezone/database path into this
# otherwise hermetic unit test.
sys.modules["utils.llm.temporal"].current_date_for_uid = MagicMock(return_value="2026-01-01")

# Stub usage tracker
_usage_mod = sys.modules["utils.llm.usage_tracker"]
from contextlib import contextmanager as _cm


@_cm
def _noop_track(uid, feature):
    yield


_usage_mod.track_usage = _noop_track
_usage_mod.get_current_context = MagicMock(return_value=None)
_usage_mod.Features = MagicMock()
_usage_mod.Features.REALTIME_INTEGRATIONS = "realtime_integrations"
_usage_mod.Features.APP_INTEGRATIONS = "app_integrations"
_usage_mod.Features.NOTIFICATIONS = "notifications"

# Stub llms.memory
sys.modules["utils.llms.memory"].get_prompt_memories = MagicMock(return_value=[])

# Stub http_client — only set mock attributes on stub modules (not the real module)
import asyncio as _asyncio

_http_mod = sys.modules.get("utils.http_client")
if _http_mod is not None and not hasattr(_http_mod, '__file__'):
    # Stub module — safe to add mock attributes for import resolution
    _http_mod.get_webhook_client = MagicMock()
    _http_mod.get_pinned_delivery_client = MagicMock()
    _http_mod.get_maps_client = MagicMock()
    _http_mod.get_maps_semaphore = MagicMock(return_value=_asyncio.Semaphore(8))
    _mock_cb = MagicMock()
    _mock_cb.allow_request = MagicMock(return_value=True)
    _mock_cb.record_success = MagicMock()
    _mock_cb.record_failure = MagicMock()
    _http_mod.get_webhook_circuit_breaker = MagicMock(return_value=_mock_cb)
    _http_mod.get_webhook_semaphore = MagicMock(return_value=_asyncio.Semaphore(64))
    _http_mod.latest_wins_start = MagicMock(return_value=1)
    _http_mod.latest_wins_check = MagicMock(return_value=True)
    _http_mod.safe_request_target = MagicMock(side_effect=lambda url: (url, {'headers': {}, 'extensions': {}}))

    class _UnsafeWebhookURLError(Exception):
        pass

    _http_mod.UnsafeWebhookURLError = _UnsafeWebhookURLError

# Stub executors — must use real ThreadPoolExecutor because asyncio's
# run_in_executor calls executor.submit() and wraps the returned Future.
from concurrent.futures import ThreadPoolExecutor as _TPE

_executors_mod = sys.modules["utils.executors"]
_executors_mod.critical_executor = _TPE(max_workers=2, thread_name_prefix="test-critical")
_executors_mod.db_executor = _TPE(max_workers=2, thread_name_prefix="test-db")
_executors_mod.postprocess_executor = _TPE(max_workers=2, thread_name_prefix="test-postprocess")
_executors_mod.storage_executor = _TPE(max_workers=2, thread_name_prefix="test-storage")


async def _run_blocking(_executor, func, *args, **kwargs):
    return func(*args, **kwargs)


_executors_mod.run_blocking = _run_blocking

import importlib

app_integrations = importlib.import_module("utils.app_integrations")
_restore_stub_modules()

from utils import metrics


def _delivery_counts():
    return Counter(
        {
            (sample.labels['app'], sample.labels['outcome']): sample.value
            for family in metrics.OMI_APP_DELIVERY_ATTEMPTS_TOTAL.collect()
            for sample in family.samples
            if sample.name == 'omi_app_delivery_attempts_total'
        }
    )


def _make_app(app_id: str, webhook_url: str, triggers_realtime=False, triggers_audio=False, uid=None):
    """Create a mock App that triggers the right integration type."""
    app = MagicMock()
    app.id = app_id
    app.name = f"App {app_id}"
    app.uid = uid
    app.enabled = True
    app.external_integration = MagicMock()
    app.external_integration.webhook_url = webhook_url
    app.triggers_realtime.return_value = triggers_realtime
    app.triggers_realtime_audio_bytes.return_value = triggers_audio
    app.has_capability = MagicMock(return_value=False)
    return app


class TestDurableExternalIntegrationFanout:
    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        'result, last, durable, expected',
        [
            (204, False, True, 'delivered'),
            (401, False, True, 'rejected_auth'),
            (403, True, True, 'rejected_auth'),
            (400, False, True, 'rejected_other'),
            (408, False, True, 'retry'),
            (425, False, True, 'retry'),
            (429, False, True, 'retry'),
            (503, False, True, 'retry'),
            (503, True, True, 'dropped'),
            (503, False, False, 'dropped'),
            ('circuit', False, True, 'retry'),
            ('circuit', True, True, 'dropped'),
            ('transport', False, True, 'retry'),
            ('transport', True, True, 'dropped'),
            ('timeout', False, True, 'retry'),
            ('timeout', True, True, 'dropped'),
            ('refused', False, True, 'refused'),
        ],
    )
    async def test_counts_one_outcome_per_delivery_attempt(self, monkeypatch, result, last, durable, expected):
        app = _make_app('omi-google-drive-integration', 'https://app.test/hook')
        conv = types.SimpleNamespace(id='c', discarded=False, is_locked=False, source=None)
        cb = MagicMock()
        cb.allow_request.return_value = result != 'circuit'
        client = AsyncMock()
        if result == 'transport':
            client.post.side_effect = app_integrations.httpx.ConnectError('unavailable')
        elif result == 'timeout':
            client.post.side_effect = app_integrations.httpx.ReadTimeout('timeout')
        else:
            client.post.return_value = MagicMock(status_code=result, text='')
        for name, value in {
            'get_available_apps': [app],
            'get_webhook_client': client,
            'get_webhook_circuit_breaker': cb,
            'conversation_to_dict': {},
            'as_sent': None if result == 'refused' else conv,
        }.items():
            monkeypatch.setattr(app_integrations, name, MagicMock(return_value=value))

        before = _delivery_counts()
        delivery = app_integrations.trigger_external_integrations(
            'uid-1', conv, idempotency_key='fanout-1', require_delivery=durable, last_delivery_attempt=last
        )
        if expected == 'retry':
            with pytest.raises(app_integrations.ExternalIntegrationFanoutError):
                await delivery
        else:
            assert await delivery == []
        assert client.post.await_count == (0 if result in ('circuit', 'refused') else 1)
        assert _delivery_counts() - before == {('google_drive', expected): 1}

    @pytest.mark.asyncio
    async def test_counter_failure_does_not_interrupt_delivery(self, monkeypatch):
        app = _make_app('developer-app', 'https://app.test/hook')
        conv = types.SimpleNamespace(id='c', discarded=False, is_locked=False, source=None)
        client = AsyncMock()
        client.post.return_value = MagicMock(status_code=200)
        monkeypatch.setattr(app_integrations, 'get_available_apps', MagicMock(return_value=[app]))
        monkeypatch.setattr(app_integrations, 'get_webhook_client', MagicMock(return_value=client))
        monkeypatch.setattr(app_integrations, 'conversation_to_dict', MagicMock(return_value={}))
        with patch.object(metrics.OMI_APP_DELIVERY_ATTEMPTS_TOTAL, 'labels', side_effect=RuntimeError) as labels:
            assert await app_integrations.trigger_external_integrations('uid-1', conv, require_delivery=True) == []
        labels.assert_called_once_with(app='other', outcome='delivered')
        client.post.assert_awaited_once()

    @pytest.mark.asyncio
    @pytest.mark.parametrize('durable', [False, True])
    async def test_internal_check_failure_releases_probe_and_only_retries_durable(self, monkeypatch, durable):
        monkeypatch.setattr(app_integrations, 'READ_AGAIN_SECONDS', 0)
        app = _make_app('app-1', 'https://app.test/hook')
        app.triggers_on_conversation_creation.return_value = True
        conv = types.SimpleNamespace(id='c', discarded=False, is_locked=False, source=None, client_platform='ios')
        cb = MagicMock()
        client = AsyncMock()
        for name, value in {
            'get_available_apps': [app],
            'get_webhook_client': client,
            'get_webhook_circuit_breaker': cb,
            'conversation_to_dict': {},
        }.items():
            monkeypatch.setattr(app_integrations, name, MagicMock(return_value=value))
        monkeypatch.setattr(
            app_integrations, 'as_sent', MagicMock(side_effect=app_integrations.ConversationMarkersUnavailable())
        )
        result = app_integrations.trigger_external_integrations('uid-1', conv, require_delivery=durable)
        if durable:
            with pytest.raises(RuntimeError, match='visibility_unavailable'):
                await result
        else:
            assert await result == []
        assert cb.release_unused_probe.call_count == (1 if durable else 3)  # Nobody else asks again.
        cb.record_failure.assert_not_called()
        client.post.assert_not_called()

    @pytest.mark.asyncio
    async def test_a_conversation_that_went_after_its_delivery_was_claimed_is_never_sent(self, monkeypatch):
        app = _make_app('app-1', 'https://app.test/hook')
        app.triggers_on_conversation_creation.return_value = True
        conv = types.SimpleNamespace(id='c', discarded=False, is_locked=False, source=None, client_platform='ios')
        client = AsyncMock()
        for name, value in {
            'get_available_apps': [app],
            'get_webhook_client': client,
            'get_webhook_circuit_breaker': MagicMock(),
            'conversation_to_dict': {},
            'as_sent': None,
        }.items():
            monkeypatch.setattr(app_integrations, name, MagicMock(return_value=value))
        assert await app_integrations.trigger_external_integrations('uid-1', conv, require_delivery=True) == []
        client.post.assert_not_called()

    """The #9687 fanout boundary retries failures with a stable HTTP key."""

    @pytest.mark.asyncio
    async def test_finalization_delivery_sends_the_durable_idempotency_key(self):
        app = _make_app('app-1', 'https://app.test/hook')
        app.triggers_on_conversation_creation.return_value = True
        conversation = types.SimpleNamespace(
            id='conversation-1', discarded=False, is_locked=False, source=None, client_platform='ios'
        )
        response = MagicMock(status_code=200)
        response.json.return_value = {}
        client = AsyncMock()
        client.post = AsyncMock(return_value=response)
        attempt = MagicMock()

        with patch.object(app_integrations, 'get_available_apps', return_value=[app]), patch.object(
            app_integrations, 'get_webhook_client', return_value=client
        ), patch.object(app_integrations, 'conversation_to_dict', return_value={}), patch.object(
            app_integrations, 'ClientJourneyAttempt', return_value=attempt
        ) as journey_factory:
            await app_integrations.trigger_external_integrations(
                'uid-1', conversation, idempotency_key='fanout-1', require_delivery=True
            )

        assert client.post.call_args.kwargs['headers'] == {'X-Omi-Idempotency-Key': 'fanout-1'}
        journey_factory.assert_called_once_with('app_webhook_delivery', 'mobile_ios')
        attempt.succeed.assert_called_once_with()
        attempt.fail.assert_not_called()

    @pytest.mark.asyncio
    async def test_creation_webhook_payload_strips_geolocation(self):
        app = _make_app('app-1', 'https://app.test/hook')
        app.triggers_on_conversation_creation.return_value = True
        conversation = types.SimpleNamespace(id='conversation-1', discarded=False, is_locked=False, source=None)
        response = MagicMock(status_code=200)
        response.json.return_value = {}
        client = AsyncMock()
        client.post = AsyncMock(return_value=response)

        with patch.object(app_integrations, 'get_available_apps', return_value=[app]), patch.object(
            app_integrations, 'get_webhook_client', return_value=client
        ), patch.object(
            app_integrations,
            'conversation_to_dict',
            return_value={'id': 'conversation-1', 'geolocation': {'latitude': 1.0, 'longitude': 2.0}},
        ):
            await app_integrations.trigger_external_integrations('uid-1', conversation)

        payload = client.post.call_args.kwargs['json']
        assert 'geolocation' not in payload

    @pytest.mark.asyncio
    async def test_finalization_delivery_failure_remains_retryable(self):
        app = _make_app('app-1', 'https://app.test/hook')
        app.triggers_on_conversation_creation.return_value = True
        conversation = types.SimpleNamespace(
            id='conversation-1', discarded=False, is_locked=False, source=None, client_platform='ios'
        )
        response = MagicMock(status_code=503, text='unavailable')
        client = AsyncMock()
        client.post = AsyncMock(return_value=response)
        attempt = MagicMock()

        with patch.object(app_integrations, 'get_available_apps', return_value=[app]), patch.object(
            app_integrations, 'get_webhook_client', return_value=client
        ), patch.object(app_integrations, 'conversation_to_dict', return_value={}), patch.object(
            app_integrations, 'ClientJourneyAttempt', return_value=attempt
        ), pytest.raises(
            app_integrations.ExternalIntegrationFanoutError
        ):
            await app_integrations.trigger_external_integrations(
                'uid-1', conversation, idempotency_key='fanout-1', require_delivery=True
            )

        attempt.fail.assert_called_once_with('upstream_rejected')
        attempt.succeed.assert_not_called()

    @pytest.mark.asyncio
    async def test_finalization_transport_error_remains_retryable(self):
        app = _make_app('app-1', 'https://app.test/hook')
        app.triggers_on_conversation_creation.return_value = True
        conversation = types.SimpleNamespace(
            id='conversation-1', discarded=False, is_locked=False, source=None, client_platform='ios'
        )
        client = AsyncMock()
        client.post = AsyncMock(side_effect=app_integrations.httpx.ConnectError('connection refused'))
        attempt = MagicMock()

        with patch.object(app_integrations, 'get_available_apps', return_value=[app]), patch.object(
            app_integrations, 'get_webhook_client', return_value=client
        ), patch.object(app_integrations, 'conversation_to_dict', return_value={}), patch.object(
            app_integrations, 'ClientJourneyAttempt', return_value=attempt
        ), pytest.raises(
            app_integrations.ExternalIntegrationFanoutError
        ):
            await app_integrations.trigger_external_integrations(
                'uid-1', conversation, idempotency_key='fanout-1', require_delivery=True
            )

        attempt.fail.assert_called_once_with('provider_error')
        client.post.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_invalid_plugin_transport_config_is_not_retryable_delivery_failure(self, monkeypatch):
        # Invalid transport config is a local setup error: the app is skipped, never retried.
        monkeypatch.setenv('OMI_PLUGIN_TRANSPORT_JSON', '{')
        app = _make_app('app-1', 'https://app.test/hook')
        app.triggers_on_conversation_creation.return_value = True
        conversation = types.SimpleNamespace(id='conversation-1', discarded=False, is_locked=False, source=None)
        client = AsyncMock()
        circuit_breaker = MagicMock()
        circuit_breaker.allow_request.return_value = True

        with patch.object(app_integrations, 'get_available_apps', return_value=[app]), patch.object(
            app_integrations, 'get_webhook_client', return_value=client
        ), patch.object(app_integrations, 'conversation_to_dict', return_value={}), patch.object(
            app_integrations, 'get_webhook_circuit_breaker', return_value=circuit_breaker
        ), patch.object(
            app_integrations, 'record_app_webhook_failure'
        ) as record_failure:
            await app_integrations.trigger_external_integrations(
                'uid-1', conversation, idempotency_key='fanout-1', require_delivery=True
            )

        client.post.assert_not_awaited()
        circuit_breaker.record_failure.assert_not_called()
        record_failure.assert_not_called()

    @pytest.mark.asyncio
    @pytest.mark.parametrize('status_code', [400, 401, 404])
    async def test_permanent_delivery_rejection_does_not_fail_finalization(self, status_code):
        """A user's broken app (expired token, deleted target) must not strand the conversation."""
        app = _make_app('app-1', 'https://app.test/hook')
        app.triggers_on_conversation_creation.return_value = True
        conversation = types.SimpleNamespace(id='conversation-1', discarded=False, is_locked=False, source=None)
        response = MagicMock(status_code=status_code, text='rejected')
        client = AsyncMock()
        client.post = AsyncMock(return_value=response)

        with patch.object(app_integrations, 'get_available_apps', return_value=[app]), patch.object(
            app_integrations, 'get_webhook_client', return_value=client
        ), patch.object(app_integrations, 'conversation_to_dict', return_value={}):
            messages = await app_integrations.trigger_external_integrations(
                'uid-1', conversation, idempotency_key='fanout-1', require_delivery=True
            )

        assert messages == []
        assert client.post.await_count == 1

    @pytest.mark.asyncio
    async def test_retryable_delivery_failure_is_dropped_on_the_last_attempt(self):
        """A webhook stuck on 5xx must not dead-letter the user's conversation.

        Webhook health only auto-disables an endpoint after 72h, and the
        terminal attempt dead-letters the job whatever this delivery does, so
        keeping it retryable only costs the conversation its fanout.
        """
        app = _make_app('app-1', 'https://app.test/hook')
        app.triggers_on_conversation_creation.return_value = True
        conversation = types.SimpleNamespace(id='conversation-1', discarded=False, is_locked=False, source=None)
        response = MagicMock(status_code=530, text='origin unreachable')
        client = AsyncMock()
        client.post = AsyncMock(return_value=response)

        with patch.object(app_integrations, 'get_available_apps', return_value=[app]), patch.object(
            app_integrations, 'get_webhook_client', return_value=client
        ), patch.object(app_integrations, 'conversation_to_dict', return_value={}), patch.object(
            app_integrations, 'record_fallback'
        ) as fallback:
            messages = await app_integrations.trigger_external_integrations(
                'uid-1',
                conversation,
                idempotency_key='fanout-1',
                require_delivery=True,
                last_delivery_attempt=True,
            )

        assert messages == []
        assert fallback.call_args.kwargs == {
            'component': 'webhook',
            'from_mode': 'durable_delivery',
            'to_mode': 'dropped',
            'reason': 'provider_5xx',
            'outcome': 'exhausted',
        }


class TestRetryReachesOnlyUnansweredApps:
    @pytest.mark.asyncio
    async def test_an_app_that_answered_is_not_called_again_for_another_apps_retry(self):
        """One failing app retries the whole fanout; the others must not save the conversation twice."""
        apps = [_make_app(name, f'https://{name}.test/hook') for name in ('saved', 'refused', 'down')]
        for app in apps:
            app.triggers_on_conversation_creation.return_value = True
        conversation = types.SimpleNamespace(id='c1', discarded=False, is_locked=False, source=None)
        status = {'saved': 200, 'refused': 400, 'down': 503}
        calls = []

        async def post(url, **_kwargs):
            name = next(name for name in status if name in url)
            calls.append(name)
            response = MagicMock(status_code=status[name], text='')
            response.json.return_value = {'message': 'Saved your notes'} if name == 'saved' else {}
            return response

        settled = set()
        redis_db = app_integrations.redis_db
        with patch.object(app_integrations, 'get_available_apps', return_value=apps), patch.object(
            app_integrations, 'get_webhook_client', return_value=types.SimpleNamespace(post=post)
        ), patch.object(app_integrations, 'conversation_to_dict', return_value={}), patch.object(
            app_integrations, 'add_app_message', return_value='message'
        ) as add_message, patch.object(
            app_integrations, 'safe_request_target', side_effect=lambda url: (url, {'headers': {}, 'extensions': {}})
        ), patch.object(
            redis_db, 'mark_app_delivery_settled', side_effect=lambda *key: settled.add(key)
        ), patch.object(
            redis_db, 'is_app_delivery_settled', side_effect=lambda *key: key in settled
        ):

            async def deliver(key):
                return await app_integrations.trigger_external_integrations(
                    'uid-1', conversation, idempotency_key=key, require_delivery=True
                )

            before = _delivery_counts()
            with pytest.raises(app_integrations.ExternalIntegrationFanoutError):
                await deliver('fanout-1')
            assert sorted(calls) == ['down', 'refused', 'saved']
            add_message.assert_called_once()

            calls.clear()
            status['down'] = 200
            await deliver('fanout-1')
            assert calls == ['down']
            add_message.assert_called_once()
            assert _delivery_counts() - before == {
                ('other', 'delivered'): 2,
                ('other', 'rejected_other'): 1,
                ('other', 'retry'): 1,
            }

            calls.clear()
            await deliver('fanout-2')
            assert sorted(calls) == ['down', 'refused', 'saved']

            # Its words could not be stored: the app is not settled, and the retry stores them.
            calls.clear()
            add_message.reset_mock()
            before = _delivery_counts()
            add_message.side_effect = [ConnectionError('sample'), 'message']
            with pytest.raises(RuntimeError):
                await deliver('fanout-3')
            assert await deliver('fanout-3') == ['message']
            assert _delivery_counts() - before == {
                ('other', 'delivered'): 2,
                ('other', 'rejected_other'): 1,
                ('other', 'unsettled'): 1,
            }
            assert calls.count('saved') == 2
            assert calls.count('refused') == calls.count('down') == 1
            assert [call.kwargs['delivery_key'] for call in add_message.call_args_list] == ['fanout-3', 'fanout-3']


class TestSSRFConfigRejection:
    """A developer-configured webhook URL that resolves to a non-public
    (private/loopback/link-local/metadata) address is a *configuration*
    error, not a delivery failure. It must be rejected silently per-app
    without recording a webhook failure, tripping the circuit breaker, or
    — on the durable path — raising ExternalIntegrationFanoutError (which
    would retry the whole batch and punish a misconfigured app's
    neighbours)."""

    @pytest.mark.asyncio
    async def test_durable_fanout_private_url_is_config_error_not_delivery_failure(self):
        app = _make_app('app-1', 'https://internal.test/hook')
        app.triggers_on_conversation_creation.return_value = True
        conversation = types.SimpleNamespace(id='conversation-1', discarded=False, is_locked=False, source=None)
        client = AsyncMock()
        cb = MagicMock()
        cb.allow_request.return_value = True

        with patch.object(app_integrations, 'get_available_apps', return_value=[app]), patch.object(
            app_integrations, 'get_webhook_client', return_value=client
        ), patch.object(
            app_integrations, 'safe_request_target', side_effect=app_integrations.UnsafeWebhookURLError('private')
        ), patch.object(
            app_integrations, 'get_webhook_circuit_breaker', return_value=cb
        ), patch.object(
            app_integrations, 'record_app_webhook_failure'
        ) as record_failure:
            # Must not raise ExternalIntegrationFanoutError even with require_delivery.
            result = await app_integrations.trigger_external_integrations(
                'uid-1', conversation, idempotency_key='fanout-1', require_delivery=True
            )

        assert result == []  # no app message produced
        client.post.assert_not_called()  # never reached the network
        cb.record_failure.assert_not_called()  # circuit breaker untouched
        cb.allow_request.assert_not_called()  # rejected before the breaker was even consulted
        record_failure.assert_not_called()  # no webhook-health failure recorded

    @pytest.mark.asyncio
    async def test_realtime_audio_private_url_does_not_trip_breaker(self):
        app = _make_app('a1', 'https://internal.test/hook', triggers_audio=True)
        client = AsyncMock()
        cb = MagicMock()
        cb.allow_request.return_value = True

        with patch.object(app_integrations, 'get_available_apps', return_value=[app]), patch.object(
            app_integrations, 'get_webhook_client', return_value=client
        ), patch.object(
            app_integrations, 'safe_request_target', side_effect=app_integrations.UnsafeWebhookURLError('private')
        ), patch.object(
            app_integrations, 'get_webhook_circuit_breaker', return_value=cb
        ), patch.object(
            app_integrations, 'record_app_webhook_failure'
        ) as record_failure:
            result = await app_integrations.trigger_realtime_audio_bytes('uid-1', 8000, bytearray(b'\x00' * 10))

        assert result == {}
        client.post.assert_not_called()
        cb.record_failure.assert_not_called()
        cb.allow_request.assert_not_called()
        record_failure.assert_not_called()


class TestAsyncTriggerRealtimeAudioBytes:
    """Test async audio bytes fan-out."""

    @pytest.mark.asyncio
    async def test_no_apps_returns_empty(self):
        """No enabled audio apps → skip HTTP."""
        with patch.object(app_integrations, "get_available_apps", return_value=[]):
            result = await app_integrations.trigger_realtime_audio_bytes("uid-1", 8000, bytearray(b'\x00' * 100))
        assert result == {}

    @pytest.mark.asyncio
    async def test_multiple_apps_called_concurrently(self):
        """All matching apps are called via httpx, not Thread+join."""
        app1 = _make_app("a1", "https://app1.test/hook", triggers_audio=True)
        app2 = _make_app("a2", "https://app2.test/hook", triggers_audio=True)

        mock_response = MagicMock()
        mock_response.status_code = 200

        mock_client = AsyncMock()
        mock_client.post = AsyncMock(return_value=mock_response)

        with patch.object(app_integrations, "get_available_apps", return_value=[app1, app2]), patch.object(
            app_integrations, "get_webhook_client", return_value=mock_client
        ):
            await app_integrations.trigger_realtime_audio_bytes("uid-1", 8000, bytearray(b'\x00' * 10))

        assert mock_client.post.call_count == 2

    @pytest.mark.asyncio
    async def test_success_status_is_debug_and_http_error_stays_warning(self, caplog):
        app = _make_app("a1", "https://app1.test/hook", triggers_audio=True)
        ok = MagicMock()
        ok.status_code = 200
        failed = MagicMock()
        failed.status_code = 502
        mock_client = AsyncMock()
        mock_client.post = AsyncMock(side_effect=[ok, failed])

        with caplog.at_level(logging.DEBUG, logger="utils.app_integrations"):
            with patch.object(app_integrations, "get_available_apps", return_value=[app]), patch.object(
                app_integrations, "get_webhook_client", return_value=mock_client
            ):
                await app_integrations.trigger_realtime_audio_bytes("uid-1", 8000, bytearray(b'\x00' * 10))
                await app_integrations.trigger_realtime_audio_bytes("uid-1", 8000, bytearray(b'\x00' * 10))

        status_records = [record for record in caplog.records if "status:" in record.getMessage()]
        assert any(
            record.levelno == logging.DEBUG and "status: 200" in record.getMessage() for record in status_records
        )
        assert any(
            record.levelno == logging.WARNING and "status: 502" in record.getMessage() for record in status_records
        )
        assert not any(record.levelno == logging.INFO for record in status_records)

    @pytest.mark.asyncio
    async def test_audio_url_with_existing_query_string_uses_ampersand(self):
        """A webhook_url that already carries a query string must not get a second '?'."""
        app = _make_app("a1", "https://example.com/hook?token=abc", triggers_audio=True)

        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_client = AsyncMock()
        mock_client.post = AsyncMock(return_value=mock_response)

        with patch.object(app_integrations, "get_available_apps", return_value=[app]), patch.object(
            app_integrations, "get_webhook_client", return_value=mock_client
        ):
            await app_integrations.trigger_realtime_audio_bytes("uid-1", 16000, bytearray(b'\x00' * 10))

        assert mock_client.post.call_count == 1
        called_url = mock_client.post.call_args[0][0]
        # Exactly one '?' (the original delimiter); sample_rate is joined with '&'.
        assert called_url == "https://example.com/hook?token=abc&sample_rate=16000&uid=uid-1"
        assert called_url.count("?") == 1

    @pytest.mark.asyncio
    async def test_audio_url_without_query_string_uses_question_mark(self):
        """A webhook_url with no query string still gets a leading '?'."""
        app = _make_app("a1", "https://example.com/hook", triggers_audio=True)

        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_client = AsyncMock()
        mock_client.post = AsyncMock(return_value=mock_response)

        with patch.object(app_integrations, "get_available_apps", return_value=[app]), patch.object(
            app_integrations, "get_webhook_client", return_value=mock_client
        ):
            await app_integrations.trigger_realtime_audio_bytes("uid-1", 16000, bytearray(b'\x00' * 10))

        called_url = mock_client.post.call_args[0][0]
        assert called_url == "https://example.com/hook?sample_rate=16000&uid=uid-1"

    @pytest.mark.asyncio
    async def test_one_failure_doesnt_cancel_others(self):
        """One app timeout should not prevent other apps from receiving audio."""
        import httpx

        app1 = _make_app("a1", "https://app1.test/hook", triggers_audio=True)
        app2 = _make_app("a2", "https://app2.test/hook", triggers_audio=True)

        mock_response = MagicMock()
        mock_response.status_code = 200

        call_count = 0

        async def _side_effect(*args, **kwargs):
            nonlocal call_count
            call_count += 1
            if "app1" in str(args):
                raise httpx.TimeoutException("timeout")
            return mock_response

        mock_client = AsyncMock()
        mock_client.post = AsyncMock(side_effect=_side_effect)

        with patch.object(app_integrations, "get_available_apps", return_value=[app1, app2]), patch.object(
            app_integrations, "get_webhook_client", return_value=mock_client
        ):
            # Should not raise
            await app_integrations.trigger_realtime_audio_bytes("uid-1", 8000, bytearray(b'\x00'))

        assert call_count == 2

    @pytest.mark.asyncio
    async def test_no_threading_used(self):
        """Verify realtime audio fan-out stays async (no threading import/use)."""
        # Static tripwire on the real fan-out implementation (not the thin wrapper).
        code = app_integrations._async_trigger_realtime_audio_bytes.__code__
        assert "threading" not in code.co_names
        assert "Thread" not in code.co_names
        assert "gather_safe" in code.co_names

        app1 = _make_app("a1", "https://app1.test/hook", triggers_audio=True)

        mock_response = MagicMock()
        mock_response.status_code = 200

        mock_client = AsyncMock()
        mock_client.post = AsyncMock(return_value=mock_response)

        with patch.object(app_integrations, "get_available_apps", return_value=[app1]), patch.object(
            app_integrations, "get_webhook_client", return_value=mock_client
        ):
            await app_integrations.trigger_realtime_audio_bytes("uid-1", 8000, bytearray(b'\x00'))
            mock_client.post.assert_awaited()


class TestAudioBytesChunkedFanOut:
    """Test >8 apps are sent in chunked batches."""

    @pytest.mark.asyncio
    async def test_12_apps_sent_in_two_chunks(self):
        """12 apps should be sent in chunks of 8 + 4."""
        apps = []
        for i in range(12):
            app = MagicMock()
            app.id = f"app-{i}"
            app.triggers_realtime_audio_bytes.return_value = True
            app.enabled = True
            app.external_integration.webhook_url = f"https://app{i}.test/audio"
            apps.append(app)

        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_client = AsyncMock()
        mock_client.post = AsyncMock(return_value=mock_response)

        with patch.object(app_integrations, "get_available_apps", return_value=apps), patch.object(
            app_integrations, "get_webhook_client", return_value=mock_client
        ):
            await app_integrations.trigger_realtime_audio_bytes("uid-1", 8000, bytearray(b'\x00' * 100))

        # All 12 apps should have received the audio
        assert mock_client.post.call_count == 12


class TestAsyncTriggerRealtimeIntegrations:
    """Test async realtime integration fan-out."""

    @pytest.mark.asyncio
    async def test_no_apps_returns_empty(self):
        """No apps and no mentor → empty result."""
        with patch.object(app_integrations, "get_available_apps", return_value=[]):
            result = await app_integrations.trigger_realtime_integrations("uid-1", [{"text": "hi"}], "conv-1")
        assert result == {}

    @pytest.mark.asyncio
    async def test_multiple_apps_called_concurrently(self):
        """All matching apps called via httpx gather, not Thread+join."""
        app1 = _make_app("a1", "https://app1.test/hook", triggers_realtime=True)
        app2 = _make_app("a2", "https://app2.test/hook", triggers_realtime=True)

        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {}
        mock_response.text = ""

        mock_client = AsyncMock()
        mock_client.post = AsyncMock(return_value=mock_response)

        with patch.object(app_integrations, "get_available_apps", return_value=[app1, app2]), patch.object(
            app_integrations, "get_webhook_client", return_value=mock_client
        ):
            await app_integrations.trigger_realtime_integrations("uid-1", [{"text": "hi"}], "conv-1")

        assert mock_client.post.call_count == 2

    @pytest.mark.asyncio
    async def test_app_response_message_triggers_notification(self):
        """App returning a message > 5 chars triggers notification."""
        app1 = _make_app("a1", "https://app1.test/hook", triggers_realtime=True)

        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {"message": "Important info here"}
        mock_response.text = ""

        mock_client = AsyncMock()
        mock_client.post = AsyncMock(return_value=mock_response)

        with patch.object(app_integrations, "get_available_apps", return_value=[app1]), patch.object(
            app_integrations, "get_webhook_client", return_value=mock_client
        ), patch.object(
            app_integrations, "send_app_notification_async", new_callable=AsyncMock
        ) as mock_notify, patch.object(
            app_integrations, "add_app_message", return_value={"id": "msg-1"}
        ):
            result = await app_integrations.trigger_realtime_integrations("uid-1", [{"text": "hi"}], "conv-1")

        mock_notify.assert_awaited_once_with("uid-1", "App a1", "a1", "Important info here")
        assert result == [{"id": "msg-1"}]

    @pytest.mark.asyncio
    async def test_url_query_param_handling(self):
        """URL with existing query params uses & separator."""
        app1 = _make_app("a1", "https://app1.test/hook?key=val", triggers_realtime=True)

        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {}
        mock_response.text = ""

        mock_client = AsyncMock()
        mock_client.post = AsyncMock(return_value=mock_response)

        with patch.object(app_integrations, "get_available_apps", return_value=[app1]), patch.object(
            app_integrations, "get_webhook_client", return_value=mock_client
        ):
            await app_integrations.trigger_realtime_integrations("uid-1", [{"text": "hi"}], None)

        call_url = mock_client.post.call_args[0][0]
        assert "&uid=uid-1" in call_url
