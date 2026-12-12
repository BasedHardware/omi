"""Tests for the desktop Python backend CRUD migration (PR #6175).

Covers:
1. Pydantic request validation (boundary tests for all desktop models)
2. Wire-compatibility (notification settings field mapping, assistant settings
   deep-merge, message field expectations)
3. Score computation (weekly uses created_at, default_tab logic)
4. LLM usage (dual-write, cost-only sums desktop_chat bucket)
5. Batch limit (commit triggers at BATCH_LIMIT=500)
"""

import importlib.util
import os
import sys
import types
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

# Preload the real api_core retry chain before the google.auth stub below: the
# shared firestore no-retry policy (database.firestore_retry) imports it.
from google.api_core import retry as api_retry  # noqa: F401
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore

# Paths
BACKEND_DIR = Path(__file__).resolve().parent.parent.parent

os.environ.setdefault(
    "ENCRYPTION_SECRET",
    "omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv",
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _stub_module(name):
    mod = types.ModuleType(name)
    sys.modules[name] = mod
    return mod


def _stub_package(name):
    mod = types.ModuleType(name)
    mod.__path__ = []
    sys.modules[name] = mod
    return mod


def _remove_module_tree(prefix):
    for name in list(sys.modules):
        if name == prefix or name.startswith(prefix + "."):
            sys.modules.pop(name, None)


def _ensure_package_path(name, path):
    mod = sys.modules.get(name)
    if not isinstance(mod, types.ModuleType):
        mod = types.ModuleType(name)
        sys.modules[name] = mod
    mod.__path__ = [str(path)]
    return mod


# ---------------------------------------------------------------------------
# Stub heavy dependencies before any production imports
# ---------------------------------------------------------------------------
# The pure Dream policy depends on the shared registry, which is unavailable
# once this legacy fixture replaces the utils package with its narrow stub.
import config.dream_agent  # noqa: F401

for module_prefix in [
    "database",
    "models",
    "utils",
    "routers.chat_sessions",
    "routers.focus_sessions",
    "routers.advice",
    "routers.staged_tasks",
]:
    _remove_module_tree(module_prefix)

for mod_name in [
    "firebase_admin",
    "firebase_admin.firestore",
    "firebase_admin.auth",
    "firebase_admin.messaging",
    "firebase_admin.credentials",
    "google.cloud.firestore",
    "google.cloud.firestore_v1",
    "google.cloud.firestore_v1.base_query",
    "google.auth",
    "google.auth.transport",
    "google.auth.transport.requests",
    "google.cloud.storage",
    "opuslib",
    "sentry_sdk",
    "database.redis_db",
    "database.auth",
    "utils.chat",
    "utils.llm",
    "utils.llm.clients",
]:
    if mod_name not in sys.modules:
        _stub_module(mod_name)

sys.modules["utils.chat"].initial_message_util = MagicMock()
sys.modules["utils.llm.clients"].get_llm = MagicMock()
usage_tracker_stub = _stub_module("utils.llm.usage_tracker")


class _Features:
    CHAT = "chat"


usage_tracker_stub.Features = _Features
usage_tracker_stub.track_usage = MagicMock()

# Stub google.cloud.firestore sentinels
firestore_stub = sys.modules["google.cloud.firestore"]
firestore_stub.DELETE_FIELD = "__delete_field__"
firestore_stub.Increment = lambda x: f"__increment_{x}__"
firestore_stub.ArrayRemove = lambda values: ("__array_remove__", tuple(values))
firestore_stub.Query = MagicMock()
firestore_stub.Query.ASCENDING = "ASCENDING"
firestore_stub.Query.DESCENDING = "DESCENDING"
firestore_stub.Client = MagicMock

# Stub FieldFilter
field_filter_stub = sys.modules["google.cloud.firestore_v1.base_query"]
field_filter_stub.FieldFilter = MagicMock()
sys.modules["google.cloud.firestore_v1"].FieldFilter = field_filter_stub.FieldFilter
sys.modules["google.cloud.firestore_v1"].transactional = lambda f: f

redis_stub = sys.modules["database.redis_db"]
redis_stub.r = MagicMock()
redis_stub.create_bounded_redis_client = MagicMock(return_value=redis_stub.r)
redis_stub.delete_cached_user_geolocation = MagicMock()
setattr(redis_stub, 'try_acquire_client_device_write_lock', MagicMock(return_value=True))
redis_stub.try_acquire_user_platform_write_lock = MagicMock(return_value=True)

# Add backend dir to sys.path
sys.path.insert(0, str(BACKEND_DIR))

# Stub database package and _client
_ensure_package_path("database", BACKEND_DIR / "database")

client_stub = _stub_module("database._client")
mock_db = MagicMock()
client_stub.db = mock_db
client_stub.delete_collection_recursive = MagicMock()
client_stub.document_id_from_seed = MagicMock(return_value="seed-id")
client_stub.get_firestore_client = MagicMock(return_value=mock_db)
client_stub.run_transactional = MagicMock()
# database.screen_activity imports the data-plane seam's lazy proxy at its own
# import site (see database/_client.py's get_data_plane_firestore_client()).
client_stub.data_plane_db = mock_db
client_stub.get_data_plane_firestore_client = MagicMock(return_value=mock_db)

# Stub database.helpers (used by chat.py)
helpers_stub = _stub_module("database.helpers")
helpers_stub.set_data_protection_level = lambda **kw: (lambda f: f)
helpers_stub.prepare_for_write = lambda **kw: (lambda f: f)
helpers_stub.prepare_for_read = lambda **kw: (lambda f: f)

# Stub models and utils needed by database.users and database.chat
_ensure_package_path("models", BACKEND_DIR / "models")
models_users_stub = _stub_module("models.users")
models_users_stub.Subscription = MagicMock()
models_users_stub.PlanLimits = MagicMock()
models_users_stub.PlanType = MagicMock()
models_users_stub.SubscriptionStatus = MagicMock()
models_users_stub.LocationContextConsent = MagicMock()
models_users_stub.LocationContextConsentStatus = MagicMock()
models_users_stub.LOCATION_CONTEXT_DISCLOSED_PROVIDERS = ()
models_users_stub.LOCATION_CONTEXT_PURPOSE = "city_context"

# Resolve pure read-cache/lever helpers while retaining explicit heavy-dependency stubs.
_ensure_package_path("utils", BACKEND_DIR / "utils")
_ensure_package_path("utils.other", BACKEND_DIR / "utils" / "other")
_ensure_package_path("utils.observability", BACKEND_DIR / "utils" / "observability")
profile_authority_stub = _stub_module("database.speaker_profile_authority")
profile_authority_stub.person_teaching_authorized = MagicMock(return_value=False)
fallback_stub = _stub_module("utils.observability.fallback")
fallback_stub.record_fallback = MagicMock()
utils_sub_stub = _stub_module("utils.subscription")
utils_sub_stub.get_default_basic_subscription = MagicMock()
feedback_stub = _stub_module("utils.feedback")
feedback_stub.record_chat_message_feedback = MagicMock()
feedback_stub.record_conversation_summary_feedback = MagicMock()
feedback_stub.record_memory_feedback = MagicMock()
utils_enc_stub = _stub_module("utils.encryption")
utils_enc_stub.encrypt = MagicMock(return_value="encrypted")
utils_enc_stub.decrypt = MagicMock(return_value="decrypted")
endpoints_stub = _stub_module("utils.other.endpoints")
endpoints_stub.get_current_user_uid = MagicMock()
endpoints_stub.with_rate_limit = lambda dep, policy: dep
endpoints_stub.with_rate_limit_context = lambda dep, policy: dep
endpoints_stub.timeit = lambda f: f
list_budget_stub = _stub_module("utils.other.list_budget")
_list_budget_path = Path(__file__).resolve().parents[2] / "utils" / "other" / "list_budget.py"
_list_budget_spec = importlib.util.spec_from_file_location("_omi_real_list_budget", _list_budget_path)
_list_budget_real = importlib.util.module_from_spec(_list_budget_spec)
_list_budget_spec.loader.exec_module(_list_budget_real)


def _list_budget_getattr(name):
    # Delegate every symbol to the real module so tests collected after this
    # hermetic stubber still exercise the real budget seam.
    return getattr(_list_budget_real, name)


list_budget_stub.__getattr__ = _list_budget_getattr
portability_read_stub = _stub_module("utils.other.portability_read")
_portability_read_path = Path(__file__).resolve().parents[2] / "utils" / "other" / "portability_read.py"
_portability_read_spec = importlib.util.spec_from_file_location("_omi_real_portability_read", _portability_read_path)
_portability_read_real = importlib.util.module_from_spec(_portability_read_spec)
_portability_read_spec.loader.exec_module(_portability_read_real)
for _name in (
    "PortabilityReadContext",
    "PortabilityReadCancelled",
    "PortabilityReadVerificationError",
    "check_portability_read",
    "current_portability_read",
    "iter_portability_guarded",
    "portability_read_scope",
    "verified_encrypted_read",
):
    setattr(portability_read_stub, _name, getattr(_portability_read_real, _name))
task_intelligence_stub = _stub_package("utils.task_intelligence")
candidate_service_stub = _stub_module("utils.task_intelligence.candidate_service")
candidate_service_stub.create_candidate = MagicMock()
task_intelligence_stub.candidate_service = candidate_service_stub
staged_migration_stub = _stub_module("utils.task_intelligence.staged_migration")
staged_migration_stub.proposal_from_legacy_staged = MagicMock()
staged_migration_stub.migrate_staged_tasks = MagicMock()
request_validation_stub = _stub_module("utils.request_validation")
request_validation_stub.validate_calendar_date = lambda value, field_name='date': value
redis_stub = _stub_module("database.redis_db")
redis_stub.r = MagicMock()
redis_stub.create_bounded_redis_client = MagicMock(return_value=redis_stub.r)
redis_stub.delete_cached_user_geolocation = MagicMock()
setattr(redis_stub, 'try_acquire_client_device_write_lock', MagicMock(return_value=True))
redis_stub.try_acquire_user_platform_write_lock = MagicMock(return_value=True)

# ---------------------------------------------------------------------------
# Import domain-specific database modules
# ---------------------------------------------------------------------------
import database.users as users_db  # noqa: E402
import database.chat as chat_db  # noqa: E402
import database.action_items as action_items_db  # noqa: E402
import database.llm_usage as llm_usage_db  # noqa: E402
import database.staged_tasks as staged_tasks_db  # noqa: E402

# ---------------------------------------------------------------------------
# Import Pydantic models from lightweight router files
# ---------------------------------------------------------------------------
from pydantic import BaseModel, Field, ValidationError  # noqa: E402

# routers.chat_sessions imports utils.chat_rating_triage and utils.other.endpoints
# at module scope, so the real utils package must be resolvable before it loads.
_ensure_package_path("models", BACKEND_DIR / "models")
_ensure_package_path("utils", BACKEND_DIR / "utils")
_ensure_package_path("utils.other", BACKEND_DIR / "utils" / "other")

from routers.chat_sessions import SaveMessageRequest, RateMessageRequest  # noqa: E402
from routers.focus_sessions import CreateFocusSessionRequest  # noqa: E402
from routers.advice import CreateAdviceRequest  # noqa: E402
from routers.staged_tasks import BatchUpdateScoresRequest, BatchScoreEntry  # noqa: E402
import routers.staged_tasks as staged_router  # noqa: E402

# Cannot import routers.users directly — it pulls in database.conversations
# which has heavy deps. Mirror the models here and verify parity via AST test below.


class UpdateNotificationSettingsRequest(BaseModel):
    enabled: bool | None = None
    frequency: int | None = Field(None, ge=0, le=5)


class RecordLlmUsageBucketRequest(BaseModel):
    input_tokens: int = Field(0, ge=0)
    output_tokens: int = Field(0, ge=0)
    cache_read_tokens: int = Field(0, ge=0)
    cache_write_tokens: int = Field(0, ge=0)
    total_tokens: int = Field(0, ge=0)
    cost_usd: float | None = Field(None, ge=0.0)
    account: str = Field('omi', max_length=100)


# ===========================================================================
# 1. PYDANTIC REQUEST VALIDATION (boundary tests)
# ===========================================================================


class TestSaveMessageRequestValidation:
    def test_empty_text_fails(self):
        """SaveMessageRequest with empty text (min_length=1) should fail."""
        with pytest.raises(ValidationError) as exc_info:
            SaveMessageRequest(text='', sender='human')
        assert 'text' in str(exc_info.value)

    def test_invalid_sender_fails(self):
        """SaveMessageRequest with sender not 'human' or 'ai' should fail."""
        with pytest.raises(ValidationError) as exc_info:
            SaveMessageRequest(text='hello', sender='bot')
        assert 'sender' in str(exc_info.value)

    def test_valid_human_sender(self):
        """SaveMessageRequest with sender='human' should pass."""
        msg = SaveMessageRequest(text='hello', sender='human')
        assert msg.sender == 'human'

    def test_valid_ai_sender(self):
        """SaveMessageRequest with sender='ai' should pass."""
        msg = SaveMessageRequest(text='reply', sender='ai')
        assert msg.sender == 'ai'


class TestRateMessageRequestValidation:
    def test_rating_2_fails(self):
        """RateMessageRequest with rating=2 (out of range -1..1) should fail."""
        with pytest.raises(ValidationError) as exc_info:
            RateMessageRequest(rating=2)
        assert 'rating' in str(exc_info.value)

    def test_rating_minus_2_fails(self):
        """RateMessageRequest with rating=-2 should fail."""
        with pytest.raises(ValidationError) as exc_info:
            RateMessageRequest(rating=-2)
        assert 'rating' in str(exc_info.value)

    def test_rating_1_passes(self):
        r = RateMessageRequest(rating=1)
        assert r.rating == 1

    def test_rating_minus_1_passes(self):
        r = RateMessageRequest(rating=-1)
        assert r.rating == -1

    def test_rating_none_passes(self):
        r = RateMessageRequest(rating=None)
        assert r.rating is None


class TestUpdateNotificationSettingsValidation:
    def test_frequency_6_fails(self):
        """UpdateNotificationSettingsRequest with frequency=6 (max is 5) should fail."""
        with pytest.raises(ValidationError) as exc_info:
            UpdateNotificationSettingsRequest(frequency=6)
        assert 'frequency' in str(exc_info.value)

    def test_frequency_5_passes(self):
        r = UpdateNotificationSettingsRequest(frequency=5)
        assert r.frequency == 5

    def test_frequency_0_passes(self):
        r = UpdateNotificationSettingsRequest(frequency=0)
        assert r.frequency == 0


class TestRecordDesktopLlmUsageValidation:
    def test_negative_tokens_fails(self):
        """RecordLlmUsageBucketRequest with negative tokens should fail."""
        with pytest.raises(ValidationError) as exc_info:
            RecordLlmUsageBucketRequest(input_tokens=-1)
        assert 'input_tokens' in str(exc_info.value)

    def test_negative_output_tokens_fails(self):
        with pytest.raises(ValidationError) as exc_info:
            RecordLlmUsageBucketRequest(output_tokens=-5)
        assert 'output_tokens' in str(exc_info.value)

    def test_default_account_is_omi(self):
        """RecordLlmUsageBucketRequest default account is 'omi'."""
        r = RecordLlmUsageBucketRequest()
        assert r.account == 'omi'

    def test_cost_defaults_to_unmeasured(self):
        """Missing cost is distinct from a measured zero."""
        r = RecordLlmUsageBucketRequest()
        assert r.input_tokens == 0
        assert r.output_tokens == 0
        assert r.cache_read_tokens == 0
        assert r.total_tokens == 0
        assert r.cost_usd is None


class TestCreateFocusSessionValidation:
    def test_invalid_status_fails(self):
        """CreateFocusSessionRequest with status not focused/distracted should fail."""
        with pytest.raises(ValidationError) as exc_info:
            CreateFocusSessionRequest(status='idle', app_or_site='Chrome', description='browsing')
        assert 'status' in str(exc_info.value)

    def test_valid_focused(self):
        r = CreateFocusSessionRequest(status='focused', app_or_site='VSCode', description='coding')
        assert r.status == 'focused'

    def test_valid_distracted(self):
        r = CreateFocusSessionRequest(status='distracted', app_or_site='Twitter', description='scrolling')
        assert r.status == 'distracted'


class TestCreateAdviceValidation:
    def test_confidence_above_1_fails(self):
        """CreateAdviceRequest with confidence > 1.0 should fail."""
        with pytest.raises(ValidationError) as exc_info:
            CreateAdviceRequest(content='take a break', confidence=1.5)
        assert 'confidence' in str(exc_info.value)

    def test_confidence_below_0_fails(self):
        with pytest.raises(ValidationError) as exc_info:
            CreateAdviceRequest(content='take a break', confidence=-0.1)
        assert 'confidence' in str(exc_info.value)

    def test_confidence_1_passes(self):
        r = CreateAdviceRequest(content='take a break', confidence=1.0)
        assert r.confidence == 1.0

    def test_confidence_default_is_half(self):
        r = CreateAdviceRequest(content='take a break')
        assert r.confidence == 0.5


# ===========================================================================
# 2. WIRE-COMPATIBILITY TESTS (mock Firestore)
# ===========================================================================


class TestNotificationSettingsWireCompat:
    """Verify notification settings return Swift-compatible field names."""

    def _mock_user_doc(self, data, exists=True):
        """Create a mock user doc snapshot."""
        snap = MagicMock()
        snap.exists = exists
        snap.to_dict.return_value = data
        return snap

    def test_returns_enabled_and_frequency_keys(self):
        """get_notification_settings returns 'enabled'/'frequency' not 'notifications_enabled'."""
        snap = self._mock_user_doc({'notifications_enabled': False, 'notification_frequency': 2})
        mock_db.collection.return_value.document.return_value.get.return_value = snap
        result = users_db.get_notification_settings('test-uid')

        assert 'enabled' in result
        assert 'frequency' in result
        assert 'notifications_enabled' not in result
        assert 'notification_frequency' not in result
        assert result['enabled'] is False
        assert result['frequency'] == 2

    def test_defaults_frequency_to_off_when_unset(self):
        """Frequency defaults to 0 (Off) when the user doc has no notification_frequency."""
        snap = self._mock_user_doc({})
        mock_db.collection.return_value.document.return_value.get.return_value = snap
        result = users_db.get_notification_settings('test-uid')

        assert result['frequency'] == 0
        assert result['enabled'] is True

    def test_defaults_when_doc_missing(self):
        """Returns defaults when user doc doesn't exist."""
        snap = self._mock_user_doc({}, exists=False)
        mock_db.collection.return_value.document.return_value.get.return_value = snap
        result = users_db.get_notification_settings('test-uid')

        assert result == {'enabled': True, 'frequency': 0}


class TestAssistantSettingsWireCompat:
    """Verify assistant settings deep-merge and update_channel handling."""

    def _mock_user_doc(self, data, exists=True):
        snap = MagicMock()
        snap.exists = exists
        snap.to_dict.return_value = data
        return snap

    def test_get_includes_update_channel(self):
        """get_assistant_settings includes top-level update_channel from user doc."""
        snap = self._mock_user_doc(
            {
                'assistant_settings': {'focus': {'enabled': True}},
                'update_channel': 'beta',
            }
        )
        mock_db.collection.return_value.document.return_value.get.return_value = snap
        result = users_db.get_assistant_settings('test-uid')

        assert result['update_channel'] == 'beta'
        assert result['focus'] == {'enabled': True}

    def test_deep_merge_preserves_sibling_sections(self):
        """update_assistant_settings deep-merges without destroying sibling sections."""
        existing_data = {
            'assistant_settings': {
                'focus': {'enabled': True, 'cooldown_interval': 30},
                'task': {'enabled': False},
            },
        }
        snap = self._mock_user_doc(existing_data)
        mock_db.collection.return_value.document.return_value.get.return_value = snap
        result = users_db.update_assistant_settings('test-uid', {'focus': {'enabled': False}})

        # focus.enabled should be updated, but focus.cooldown_interval preserved
        assert result['focus']['enabled'] is False
        assert result['focus']['cooldown_interval'] == 30
        # task section should be untouched
        assert result['task'] == {'enabled': False}

    def test_update_channel_written_to_top_level(self):
        """update_assistant_settings writes update_channel to top-level, not inside assistant_settings."""
        snap = self._mock_user_doc({'assistant_settings': {}})
        captured_updates = {}

        def capture_update(data):
            import copy

            captured_updates.update(copy.deepcopy(data))

        mock_ref = mock_db.collection.return_value.document.return_value
        mock_ref.get.return_value = snap
        mock_ref.update.side_effect = capture_update
        users_db.update_assistant_settings('test-uid', {'update_channel': 'beta'})

        assert 'update_channel' in captured_updates
        assert captured_updates['update_channel'] == 'beta'
        assert 'update_channel' not in captured_updates.get('assistant_settings', {})

    def test_raw_assistant_settings_excludes_update_channel(self):
        """_get_raw_assistant_settings does NOT include update_channel."""
        snap = self._mock_user_doc(
            {
                'assistant_settings': {'focus': {'enabled': True}},
                'update_channel': 'beta',
            }
        )
        mock_db.collection.return_value.document.return_value.get.return_value = snap
        result = users_db._get_raw_assistant_settings('test-uid')

        assert 'update_channel' not in result
        assert result == {'focus': {'enabled': True}}


class TestDesktopMessagesWireCompat:
    """Verify message field names match cross-platform expectations."""

    def test_add_message_injects_plugin_id_mirror(self):
        """add_message persists plugin_id mirroring app_id even though Message dropped the field.

        The messages collection is still queried by `plugin_id` (get_messages,
        get_app_messages, get_chat_history, get_messages_reconcile_page,
        batch_delete_messages) and cross-platform writers keep storing it, so a
        Message.model_dump() written without the mirror would be invisible to
        every app-scoped query.
        """
        from models.chat import Message

        ai_message = Message(
            id='msg-1',
            text='hello',
            created_at=datetime.now(timezone.utc),
            sender='ai',
            app_id='my-app',
            type='text',
        )
        dump = ai_message.model_dump()
        assert 'plugin_id' not in dump  # the model no longer carries the field

        messages_col = MagicMock()
        with patch.object(chat_db, 'db') as patched_db:
            patched_db.collection.return_value.document.return_value.collection.return_value = messages_col
            chat_db.add_message('test-uid', dump)

        stored = messages_col.add.call_args[0][0]
        assert stored['plugin_id'] == 'my-app', 'stored rows must keep the plugin_id query mirror'
        assert stored['app_id'] == 'my-app'
        assert 'memories' not in stored

    def test_add_message_keeps_null_plugin_id_for_main_chat(self):
        """Main-chat rows (app_id None) store an explicit null plugin_id, matching pre-model-drop dumps."""
        from models.chat import Message

        ai_message = Message(
            id='msg-2',
            text='hello',
            created_at=datetime.now(timezone.utc),
            sender='ai',
            app_id=None,
            type='text',
        )
        dump = ai_message.model_dump()
        messages_col = MagicMock()
        with patch.object(chat_db, 'db') as patched_db:
            patched_db.collection.return_value.document.return_value.collection.return_value = messages_col
            chat_db.add_message('test-uid', dump)

        stored = messages_col.add.call_args[0][0]
        assert 'plugin_id' in stored
        assert stored['plugin_id'] is None

    def test_save_message_writes_expected_fields(self):
        """save_message writes plugin_id, chat_session_id, type='text', from_external_integration=False."""
        store = StrictFirestore({('users', 'test-uid', 'chat_sessions', 'session-123'): {'message_count': 0}})

        with patch.object(chat_db, 'acquire_chat_session', return_value='session-123'):
            result = chat_db.save_message(
                'test-uid', text='hello', sender='human', app_id='my-app', firestore_client=store
            )

        # Verify the doc written to Firestore
        set_call = store.rows[('users', 'test-uid', 'messages', result['id'])]
        assert set_call['plugin_id'] == 'my-app'
        assert set_call['app_id'] == 'my-app'
        assert set_call['chat_session_id'] == 'session-123'
        assert set_call['type'] == 'text'
        assert set_call['from_external_integration'] is False
        assert set_call['text'] == 'hello'
        assert set_call['sender'] == 'human'


class TestSessionScopedQueries:
    """Verify session-scoped queries use the correct FieldFilter field name."""

    def _get_field_filter_fields(self):
        """Extract field names from FieldFilter calls since last reset."""
        return [call.args[0] for call in field_filter_stub.FieldFilter.call_args_list if call.args]

    def setup_method(self):
        field_filter_stub.FieldFilter.reset_mock()

    def test_get_messages_session_scoped_filters_by_session_not_plugin(self):
        """get_messages with chat_session_id should filter by chat_session_id, NOT plugin_id."""
        mock_query = MagicMock()
        mock_query.where.return_value = mock_query
        mock_query.order_by.return_value = mock_query
        mock_query.limit.return_value = mock_query
        mock_query.offset.return_value = mock_query
        mock_query.stream.return_value = []

        with patch.object(chat_db, 'db') as patched_db:
            patched_db.collection.return_value.document.return_value.collection.return_value = mock_query
            chat_db.get_messages('uid', chat_session_id='sess-1', app_id='some-app')

        fields = self._get_field_filter_fields()
        assert 'chat_session_id' in fields, f"Expected chat_session_id filter, got: {fields}"
        assert 'plugin_id' not in fields, f"plugin_id should NOT be filtered when session_id is given: {fields}"

    def test_get_messages_app_scoped_filters_by_plugin_id(self):
        """get_messages without chat_session_id should filter by plugin_id."""
        mock_query = MagicMock()
        mock_query.where.return_value = mock_query
        mock_query.order_by.return_value = mock_query
        mock_query.limit.return_value = mock_query
        mock_query.offset.return_value = mock_query
        mock_query.stream.return_value = []

        with patch.object(chat_db, 'db') as patched_db:
            patched_db.collection.return_value.document.return_value.collection.return_value = mock_query
            chat_db.get_messages('uid', app_id='my-app')

        fields = self._get_field_filter_fields()
        assert 'plugin_id' in fields, f"Expected plugin_id filter, got: {fields}"
        assert 'chat_session_id' not in fields, f"chat_session_id should NOT be filtered in app-scoped mode: {fields}"

    def test_delete_messages_session_scoped_filters_by_session_not_plugin(self):
        """delete_messages with session_id should filter by chat_session_id, NOT plugin_id."""
        mock_col = MagicMock()
        mock_query = MagicMock()
        mock_col.where.return_value = mock_query
        mock_query.limit.return_value = mock_query
        mock_query.stream.return_value = []

        with patch.object(chat_db, 'db') as patched_db:
            patched_db.collection.return_value.document.return_value.collection.return_value = mock_col
            chat_db.delete_messages('uid', session_id='sess-1')

        fields = self._get_field_filter_fields()
        assert 'chat_session_id' in fields, f"Expected chat_session_id filter, got: {fields}"
        assert 'plugin_id' not in fields, f"plugin_id should NOT be filtered when session_id is given: {fields}"

    def test_delete_messages_app_scoped_filters_by_plugin_id(self):
        """delete_messages without session_id should filter by plugin_id."""
        mock_col = MagicMock()
        mock_query = MagicMock()
        mock_col.where.return_value = mock_query
        mock_query.limit.return_value = mock_query
        mock_query.stream.return_value = []

        with patch.object(chat_db, 'db') as patched_db:
            patched_db.collection.return_value.document.return_value.collection.return_value = mock_col
            chat_db.delete_messages('uid', app_id='my-app')

        fields = self._get_field_filter_fields()
        assert 'plugin_id' in fields, f"Expected plugin_id filter, got: {fields}"
        assert 'chat_session_id' not in fields, f"chat_session_id should NOT be filtered in app-scoped mode: {fields}"


class TestMessageReconcileKeyset:
    class FakeDocument:
        def __init__(self, document_id, payload, exists=True):
            self.id = document_id
            self._payload = payload
            self.exists = exists

        def to_dict(self):
            return dict(self._payload)

        def get(self):
            return self

    class FakeQuery:
        def __init__(self, collection, after_id=None, requested_limit=None):
            self.collection = collection
            self.after_id = after_id
            self.requested_limit = requested_limit

        def where(self, **_kwargs):
            return self

        def order_by(self, *_args, **_kwargs):
            return self

        def start_after(self, document):
            return self.__class__(self.collection, after_id=document.id)

        def limit(self, value):
            return self.__class__(self.collection, after_id=self.after_id, requested_limit=value)

        def stream(self):
            rows = self.collection.rows
            start = 0
            if self.after_id is not None:
                start = next(index for index, row in enumerate(rows) if row.id == self.after_id) + 1
            end = start + (self.requested_limit or len(rows))
            return rows[start:end]

    class FakeCollection:
        def __init__(self, rows):
            self.rows = rows

        def where(self, **_kwargs):
            return TestMessageReconcileKeyset.FakeQuery(self)

        def document(self, document_id):
            return next(
                (row for row in self.rows if row.id == document_id),
                TestMessageReconcileKeyset.FakeDocument(document_id, {}, exists=False),
            )

    @staticmethod
    def message(document_id, created_at, *, reported=False, plugin_id=None):
        return TestMessageReconcileKeyset.FakeDocument(
            document_id,
            {
                'id': document_id,
                'text': document_id,
                'sender': 'human',
                'type': 'text',
                'created_at': created_at,
                'plugin_id': plugin_id,
                'app_id': plugin_id,
                'reported': reported,
            },
        )

    @staticmethod
    def patched_db(collection):
        patched_db = MagicMock()
        patched_db.collection.return_value.document.return_value.collection.return_value = collection
        return patch.object(chat_db, 'db', patched_db)

    def test_insert_between_pages_does_not_skip_or_duplicate(self):
        now = datetime.now(timezone.utc)
        collection = self.FakeCollection(
            [
                self.message('remote-4', now),
                self.message('remote-3', now),
                self.message('remote-2', now),
                self.message('remote-1', now),
            ]
        )
        with self.patched_db(collection):
            first, cursor, has_more = chat_db.get_messages_reconcile_page('uid', limit=2)
            collection.rows.insert(0, self.message('remote-new', now))
            second, next_cursor, _ = chat_db.get_messages_reconcile_page('uid', limit=2, cursor_message_id=cursor)

        assert [row['id'] for row in first] == ['remote-4', 'remote-3']
        assert cursor == 'remote-3'
        assert has_more is True
        assert [row['id'] for row in second] == ['remote-2', 'remote-1']
        assert next_cursor == 'remote-1'

    def test_reported_rows_advance_cursor_without_consuming_page_capacity(self):
        now = datetime.now(timezone.utc)
        collection = self.FakeCollection(
            [
                self.message('visible-2', now),
                self.message('reported', now, reported=True),
                self.message('visible-1', now),
            ]
        )
        with self.patched_db(collection):
            rows, cursor, has_more = chat_db.get_messages_reconcile_page('uid', limit=2)
            tail_rows, tail_cursor, tail_has_more = chat_db.get_messages_reconcile_page(
                'uid', limit=2, cursor_message_id=cursor
            )

        assert [row['id'] for row in rows] == ['visible-2', 'visible-1']
        assert cursor == 'visible-1'
        assert has_more is True
        assert tail_rows == []
        assert tail_cursor is None
        assert tail_has_more is False

    def test_cursor_must_exist_in_authenticated_filter_scope(self):
        now = datetime.now(timezone.utc)
        collection = self.FakeCollection(
            [
                self.message('other-app', now, plugin_id='other'),
            ]
        )
        with self.patched_db(collection):
            with pytest.raises(chat_db.MessageReconcileCursorError):
                chat_db.get_messages_reconcile_page('uid', limit=2, cursor_message_id='other-app', app_id='requested')


class TestGetChatSessionsQuery:
    """Verify get_chat_sessions query construction."""

    def setup_method(self):
        field_filter_stub.FieldFilter.reset_mock()

    def test_orders_by_updated_at_descending(self):
        """get_chat_sessions should order by updated_at DESC."""
        mock_col = MagicMock()
        mock_query = MagicMock()
        mock_col.order_by.return_value = mock_query
        mock_query.where.return_value = mock_query
        mock_query.offset.return_value = mock_query
        mock_query.limit.return_value = mock_query
        mock_query.stream.return_value = []

        with patch.object(chat_db, 'db') as patched_db:
            patched_db.collection.return_value.document.return_value.collection.return_value = mock_col
            chat_db.get_chat_sessions('uid')

        mock_col.order_by.assert_called_once_with('updated_at', direction='DESCENDING')

    def test_filters_by_plugin_id_field(self):
        """get_chat_sessions should filter by plugin_id == app_id."""
        mock_col = MagicMock()
        mock_query = MagicMock()
        mock_col.order_by.return_value = mock_query
        mock_query.where.return_value = mock_query
        mock_query.offset.return_value = mock_query
        mock_query.limit.return_value = mock_query
        mock_query.stream.return_value = []

        with patch.object(chat_db, 'db') as patched_db:
            patched_db.collection.return_value.document.return_value.collection.return_value = mock_col
            chat_db.get_chat_sessions('uid', app_id='test-app')

        fields = [call.args[0] for call in field_filter_stub.FieldFilter.call_args_list if call.args]
        assert 'plugin_id' in fields, f"Expected plugin_id filter, got: {fields}"
        assert 'app_id' not in fields, f"Should use plugin_id, not app_id as filter field: {fields}"


class TestCreateChatSession:
    """Verify create_chat_session writes correct fields."""

    def test_default_title_and_counters(self):
        """create_chat_session with no title uses 'New Chat' and initializes counters."""
        mock_doc_ref = MagicMock()

        with patch.object(chat_db, 'db') as patched_db:
            patched_db.collection.return_value.document.return_value.collection.return_value.document.return_value = (
                mock_doc_ref
            )
            result = chat_db.create_chat_session('uid')

        assert result['title'] == 'New Chat'
        assert result['message_count'] == 0
        assert result['starred'] is False
        assert result['preview'] is None
        mock_doc_ref.set.assert_called_once()

    def test_plugin_id_matches_app_id(self):
        """create_chat_session sets both plugin_id and app_id to the given app_id."""
        mock_doc_ref = MagicMock()

        with patch.object(chat_db, 'db') as patched_db:
            patched_db.collection.return_value.document.return_value.collection.return_value.document.return_value = (
                mock_doc_ref
            )
            result = chat_db.create_chat_session('uid', app_id='my-plugin')

        assert result['plugin_id'] == 'my-plugin'
        assert result['app_id'] == 'my-plugin'

    def test_custom_title(self):
        """create_chat_session uses the provided title."""
        mock_doc_ref = MagicMock()

        with patch.object(chat_db, 'db') as patched_db:
            patched_db.collection.return_value.document.return_value.collection.return_value.document.return_value = (
                mock_doc_ref
            )
            result = chat_db.create_chat_session('uid', title='My Custom Chat')

        assert result['title'] == 'My Custom Chat'


class TestAcquireChatSession:
    """Verify acquire_chat_session reuse vs create logic."""

    def test_reuses_existing_session(self):
        """acquire_chat_session returns existing session ID when one exists."""
        with patch.object(chat_db, 'get_chat_session', return_value={'id': 'existing-session-id'}) as mock_get_session:
            result = chat_db.acquire_chat_session('uid', app_id='my-app')

        assert result == 'existing-session-id'
        mock_get_session.assert_called_once_with('uid', app_id='my-app')

    def test_creates_new_session_when_none_exists(self):
        """acquire_chat_session creates a new session when no matching session found."""
        with (
            patch.object(chat_db, 'get_chat_session', return_value=None),
            patch.object(  # No existing sessions
                chat_db, 'create_chat_session', return_value={'id': 'new-session-id'}
            ) as mock_create,
        ):
            result = chat_db.acquire_chat_session('uid', app_id='my-app')

        assert result == 'new-session-id'
        mock_create.assert_called_once_with('uid', app_id='my-app')


class TestUpdateChatSession:
    """Verify update_chat_session behavior."""

    def test_not_found_returns_none(self):
        """update_chat_session returns None when session doesn't exist."""
        mock_ref = MagicMock()
        mock_ref.get.return_value.exists = False

        with patch.object(chat_db, 'db') as patched_db:
            patched_db.collection.return_value.document.return_value.collection.return_value.document.return_value = (
                mock_ref
            )
            result = chat_db.update_chat_session('uid', 'nonexistent-session', title='New Title')

        assert result is None
        mock_ref.update.assert_not_called()

    def test_title_only_update(self):
        """update_chat_session with title only updates title and updated_at."""
        mock_ref = MagicMock()
        mock_ref.get.return_value.exists = True
        mock_ref.get.return_value.to_dict.return_value = {'title': 'Updated Title'}

        with patch.object(chat_db, 'db') as patched_db:
            patched_db.collection.return_value.document.return_value.collection.return_value.document.return_value = (
                mock_ref
            )
            chat_db.update_chat_session('uid', 'sess-1', title='Updated Title')

        update_call = mock_ref.update.call_args[0][0]
        assert 'title' in update_call
        assert 'updated_at' in update_call
        assert 'starred' not in update_call

    def test_starred_only_update(self):
        """update_chat_session with starred only updates starred and updated_at."""
        mock_ref = MagicMock()
        mock_ref.get.return_value.exists = True
        mock_ref.get.return_value.to_dict.return_value = {'starred': True}

        with patch.object(chat_db, 'db') as patched_db:
            patched_db.collection.return_value.document.return_value.collection.return_value.document.return_value = (
                mock_ref
            )
            chat_db.update_chat_session('uid', 'sess-1', starred=True)

        update_call = mock_ref.update.call_args[0][0]
        assert 'starred' in update_call
        assert 'updated_at' in update_call
        assert 'title' not in update_call


class TestDeleteChatSessionCascade:
    """Verify delete_chat_session with cascade_messages."""

    def test_cascade_deletes_messages_then_session(self):
        """delete_chat_session with cascade_messages=True deletes messages first."""
        mock_session_ref = MagicMock()
        mock_session_ref.get.return_value.exists = True
        mock_msg_col = MagicMock()
        mock_query = MagicMock()
        mock_msg_col.where.return_value = mock_query

        # Return 2 docs on first batch, then empty
        mock_doc1 = MagicMock()
        mock_doc1.id = 'msg-1'
        mock_doc2 = MagicMock()
        mock_doc2.id = 'msg-2'
        mock_query.limit.return_value = mock_query
        mock_query.stream.side_effect = [[mock_doc1, mock_doc2], []]

        mock_batch = MagicMock()

        with patch.object(chat_db, 'db') as patched_db:
            mock_user_ref = MagicMock()
            mock_user_ref.collection.side_effect = lambda name: (
                MagicMock(document=MagicMock(return_value=mock_session_ref))
                if name == 'chat_sessions'
                else mock_msg_col
            )
            patched_db.collection.return_value.document.return_value = mock_user_ref
            patched_db.batch.return_value = mock_batch
            chat_db.delete_chat_session('uid', 'sess-1', cascade_messages=True)

        mock_batch.commit.assert_called_once()
        mock_session_ref.delete.assert_called_once()

    def test_cascade_nonexistent_session_short_circuits(self):
        """delete_chat_session with cascade on nonexistent session returns False."""
        mock_session_ref = MagicMock()
        mock_session_ref.get.return_value.exists = False

        with patch.object(chat_db, 'db') as patched_db:
            mock_user_ref = MagicMock()
            mock_user_ref.collection.return_value.document.return_value = mock_session_ref
            patched_db.collection.return_value.document.return_value = mock_user_ref
            result = chat_db.delete_chat_session('uid', 'nonexistent', cascade_messages=True)

        assert result is False


class TestSaveMessageSessionBehavior:
    """Verify save_message session acquisition and preview behavior."""

    @pytest.fixture(autouse=True)
    def client_lookup(self, monkeypatch):
        # Legacy wire/revision mocks remain local; new transaction guards use the
        # shared strict fixture and real SDK in test_chat_message_save_atomic.py.
        monkeypatch.setattr(chat_db, 'get_firestore_client', lambda: chat_db.db)

    def test_client_message_id_retry_returns_same_row_without_second_write(self):
        payload_hash = chat_db._message_idempotency_payload_hash(
            text='hello',
            sender='human',
            app_id=None,
            session_id=None,
            metadata='{"origin":"typed_chat"}',
            message_source='desktop_chat',
        )
        existing = MagicMock()
        existing.exists = True
        existing.to_dict.return_value = {
            'id': 'turn-1',
            'text': 'hello',
            'sender': 'human',
            'metadata': '{"origin":"typed_chat"}',
            'message_source': 'desktop_chat',
            'chat_session_id': 'session-1',
            'client_message_payload_hash': payload_hash,
        }
        message_ref = MagicMock()
        message_ref.get.return_value = existing

        with patch.object(chat_db, 'db') as patched_db:
            patched_db.collection.return_value.document.return_value.collection.return_value.document.return_value = (
                message_ref
            )
            result = chat_db.save_message(
                'uid',
                text='hello',
                sender='human',
                metadata='{"origin":"typed_chat"}',
                client_message_id='turn-1',
            )

        assert result['id'] == 'turn-1'
        assert result['created'] is False
        message_ref.create.assert_not_called()
        message_ref.set.assert_not_called()

    def test_newer_journal_revision_atomically_enriches_delivered_message(self):
        existing = MagicMock()
        existing.exists = True
        existing.to_dict.return_value = {
            'id': 'turn-1',
            'text': 'Agent started.',
            'sender': 'ai',
            'app_id': None,
            'plugin_id': None,
            'metadata': '{"content_blocks":[{"type":"agent_spawn"}]}',
            'message_source': 'desktop_chat',
            'chat_session_id': 'session-1',
            'session_id': 'session-1',
            'journal_revision': 10,
            'client_message_payload_hash': 'sha256:old',
        }
        message_ref = MagicMock()
        message_ref.get.return_value = existing
        enriched_metadata = (
            '{"content_blocks":[{"type":"agent_spawn"},{"type":"agent_completion"}],'
            '"resources":[{"id":"artifact-1","type":"file"}]}'
        )

        with patch.object(chat_db, 'db') as patched_db:
            patched_db.collection.return_value.document.return_value.collection.return_value.document.return_value = (
                message_ref
            )
            result = chat_db.save_message(
                'uid',
                text='Agent started.',
                sender='ai',
                session_id='session-1',
                metadata=enriched_metadata,
                content_blocks=[
                    {'type': 'agentSpawn', 'id': 'spawn-1'},
                    {'type': 'agentCompletion', 'id': 'completion-1'},
                ],
                client_message_id='turn-1',
                journal_revision=11,
            )

        assert result['created'] is False
        assert result['updated'] is True
        assert result['journal_revision'] == 11
        assert patched_db.transaction.return_value.update.call_count == 3
        assert patched_db.transaction.return_value.update.call_args_list[2].args[1] == {
            'chat_context_generation': firestore_stub.Increment(1)
        }
        update = patched_db.transaction.return_value.update.call_args_list[1].args[1]
        assert update['metadata'] == enriched_metadata
        assert update['content_blocks'] == [
            {'type': 'agentSpawn', 'id': 'spawn-1'},
            {'type': 'agentCompletion', 'id': 'completion-1'},
        ]
        assert update['journal_revision'] == 11

    def test_equal_journal_revision_with_different_payload_fails_closed(self):
        existing = MagicMock()
        existing.exists = True
        existing.to_dict.return_value = {
            'id': 'turn-1',
            'text': 'original',
            'sender': 'ai',
            'app_id': None,
            'plugin_id': None,
            'metadata': None,
            'message_source': 'desktop_chat',
            'chat_session_id': 'session-1',
            'session_id': 'session-1',
            'journal_revision': 7,
            'client_message_payload_hash': 'sha256:original',
        }
        message_ref = MagicMock()
        message_ref.get.return_value = existing

        with patch.object(chat_db, 'db') as patched_db:
            patched_db.collection.return_value.document.return_value.collection.return_value.document.return_value = (
                message_ref
            )
            with pytest.raises(chat_db.ClientMessageIdPayloadConflict):
                chat_db.save_message(
                    'uid',
                    text='collision',
                    sender='ai',
                    session_id='session-1',
                    client_message_id='turn-1',
                    journal_revision=7,
                )

        patched_db.transaction.return_value.update.assert_not_called()

    def test_older_journal_revision_is_ignored_without_rollback(self):
        existing = MagicMock()
        existing.exists = True
        existing.to_dict.return_value = {
            'id': 'turn-1',
            'text': 'newest',
            'sender': 'ai',
            'app_id': None,
            'plugin_id': None,
            'metadata': '{"resources":[{"id":"new"}]}',
            'message_source': 'desktop_chat',
            'chat_session_id': 'session-1',
            'session_id': 'session-1',
            'journal_revision': 12,
            'client_message_payload_hash': 'sha256:newest',
        }
        message_ref = MagicMock()
        message_ref.get.return_value = existing

        with patch.object(chat_db, 'db') as patched_db:
            patched_db.collection.return_value.document.return_value.collection.return_value.document.return_value = (
                message_ref
            )
            result = chat_db.save_message(
                'uid',
                text='stale',
                sender='ai',
                session_id='session-1',
                metadata='{"resources":[]}',
                client_message_id='turn-1',
                journal_revision=11,
            )

        assert result['updated'] is False
        assert result['journal_revision'] == 12
        patched_db.transaction.return_value.update.assert_not_called()

    def test_lost_ack_then_newer_journal_revision_converges_without_remote_receipt(self):
        existing = MagicMock()
        existing.exists = True
        existing.to_dict.return_value = {
            'id': 'turn-1',
            'text': 'original',
            'sender': 'ai',
            'app_id': None,
            'plugin_id': None,
            'metadata': None,
            'message_source': 'desktop_chat',
            'chat_session_id': 'session-1',
            'session_id': 'session-1',
            'journal_revision': 2,
            'client_message_payload_hash': 'sha256:original',
        }
        message_ref = MagicMock()
        message_ref.get.return_value = existing

        with patch.object(chat_db, 'db') as patched_db:
            patched_db.collection.return_value.document.return_value.collection.return_value.document.return_value = (
                message_ref
            )
            result = chat_db.save_message(
                'uid',
                text='enriched after lost ack',
                sender='ai',
                session_id='session-1',
                metadata='{"content_blocks":[{"type":"agent_completion"}]}',
                client_message_id='turn-1',
                journal_revision=3,
            )

        assert result['updated'] is True
        assert result['journal_revision'] == 3
        assert patched_db.transaction.return_value.update.call_count == 3
        assert patched_db.transaction.return_value.update.call_args_list[2].args[1] == {
            'chat_context_generation': firestore_stub.Increment(1)
        }

    def test_client_message_id_fingerprint_distinguishes_omitted_from_explicit_session(self):
        payload_hash = chat_db._message_idempotency_payload_hash(
            text='hello',
            sender='human',
            app_id=None,
            session_id=None,
            metadata=None,
            message_source='desktop_chat',
        )
        existing = MagicMock()
        existing.exists = True
        existing.to_dict.return_value = {
            'id': 'turn-1',
            'text': 'hello',
            'sender': 'human',
            'metadata': None,
            'message_source': 'desktop_chat',
            'chat_session_id': 'session-1',
            'client_message_payload_hash': payload_hash,
        }
        message_ref = MagicMock()
        message_ref.get.return_value = existing

        with patch.object(chat_db, 'db') as patched_db:
            patched_db.collection.return_value.document.return_value.collection.return_value.document.return_value = (
                message_ref
            )
            with pytest.raises(chat_db.ClientMessageIdPayloadConflict):
                chat_db.save_message(
                    'uid',
                    text='hello',
                    sender='human',
                    session_id='session-1',
                    client_message_id='turn-1',
                )

        message_ref.create.assert_not_called()

    def test_client_message_id_payload_collision_is_rejected(self):
        existing = MagicMock()
        existing.exists = True
        existing.to_dict.return_value = {
            'id': 'turn-1',
            'text': 'original',
            'sender': 'human',
            'metadata': None,
            'message_source': 'desktop_chat',
            'chat_session_id': 'session-1',
        }
        message_ref = MagicMock()
        message_ref.get.return_value = existing

        with patch.object(chat_db, 'db') as patched_db:
            patched_db.collection.return_value.document.return_value.collection.return_value.document.return_value = (
                message_ref
            )
            with pytest.raises(chat_db.ClientMessageIdPayloadConflict):
                chat_db.save_message(
                    'uid',
                    text='different',
                    sender='human',
                    session_id='session-1',
                    client_message_id='turn-1',
                )

        message_ref.create.assert_not_called()

    def test_legacy_client_message_id_rejects_different_app_when_retry_omits_app(self):
        existing = MagicMock()
        existing.exists = True
        existing.to_dict.return_value = {
            'id': 'turn-1',
            'text': 'hello',
            'sender': 'human',
            'app_id': 'different-app',
            'plugin_id': 'different-app',
            'metadata': None,
            'message_source': 'desktop_chat',
            'chat_session_id': 'session-1',
        }
        message_ref = MagicMock()
        message_ref.get.return_value = existing

        with patch.object(chat_db, 'db') as patched_db:
            patched_db.collection.return_value.document.return_value.collection.return_value.document.return_value = (
                message_ref
            )
            with pytest.raises(chat_db.ClientMessageIdPayloadConflict):
                chat_db.save_message(
                    'uid',
                    text='hello',
                    sender='human',
                    client_message_id='turn-1',
                )

        message_ref.create.assert_not_called()

    def test_legacy_race_validates_the_requested_session_not_the_locally_acquired_session(self):
        missing = MagicMock()
        missing.exists = False
        winner = MagicMock()
        winner.to_dict.return_value = {
            'id': 'turn-1',
            'text': 'hello',
            'sender': 'human',
            'app_id': None,
            'plugin_id': None,
            'metadata': None,
            'message_source': 'desktop_chat',
            'chat_session_id': 'winner-session',
            'session_id': 'winner-session',
        }
        message_ref = MagicMock()
        message_ref.get.side_effect = [missing, winner]
        session_ref = MagicMock()
        session_ref.get.return_value.exists = True

        with (
            patch.object(chat_db, 'acquire_chat_session', return_value='locally-acquired-session'),
            patch.object(chat_db, 'db') as patched_db,
        ):
            patched_db.collection.return_value.document.return_value.collection.side_effect = lambda name: MagicMock(
                document=MagicMock(return_value=session_ref if name == 'chat_sessions' else message_ref)
            )
            patched_db.transaction.return_value.create.side_effect = chat_db.AlreadyExists('concurrent writer won')
            result = chat_db.save_message(
                'uid',
                text='hello',
                sender='human',
                client_message_id='turn-1',
            )

        assert result['id'] == 'turn-1'
        assert result['session_id'] == 'winner-session'
        assert result['created'] is False
        patched_db.transaction.return_value.create.assert_called_once()

    def test_explicit_session_id_skips_acquire(self):
        """save_message with explicit session_id doesn't call acquire_chat_session."""
        store = StrictFirestore({('users', 'uid', 'chat_sessions', 'my-session'): {'message_count': 0}})

        with patch.object(chat_db, 'acquire_chat_session') as mock_acquire:
            chat_db.save_message('uid', text='hello', sender='human', session_id='my-session', firestore_client=store)

        mock_acquire.assert_not_called()

    def test_preview_truncated_to_100_chars(self):
        """save_message truncates preview to 100 characters."""
        long_text = 'x' * 200
        store = StrictFirestore({('users', 'uid', 'chat_sessions', 'sess-1'): {'message_count': 0}})

        with patch.object(chat_db, 'acquire_chat_session', return_value='sess-1'):
            chat_db.save_message('uid', text=long_text, sender='human', firestore_client=store)

        assert store.transactions[0].updates[0][1]['preview'] == 'x' * 100


class TestDeleteMessagesCount:
    """Verify delete_messages returns correct count."""

    def test_returns_zero_when_no_messages(self):
        """delete_messages returns 0 when no matching messages found."""
        mock_col = MagicMock()
        mock_query = MagicMock()
        mock_col.where.return_value = mock_query
        mock_query.limit.return_value = mock_query
        mock_query.stream.return_value = []

        with patch.object(chat_db, 'db') as patched_db:
            patched_db.collection.return_value.document.return_value.collection.return_value = mock_col
            result = chat_db.delete_messages('uid', app_id='my-app')

        assert result == 0

    def test_returns_count_of_deleted_messages(self):
        """delete_messages returns total count of deleted messages."""
        mock_col = MagicMock()
        mock_query = MagicMock()
        mock_col.where.return_value = mock_query
        mock_query.limit.return_value = mock_query

        doc1 = MagicMock()
        doc1.id = 'msg-1'
        doc2 = MagicMock()
        doc2.id = 'msg-2'
        doc3 = MagicMock()
        doc3.id = 'msg-3'
        mock_query.stream.side_effect = [[doc1, doc2, doc3], []]

        mock_batch = MagicMock()
        with patch.object(chat_db, 'db') as patched_db:
            patched_db.collection.return_value.document.return_value.collection.return_value = mock_col
            patched_db.batch.return_value = mock_batch
            result = chat_db.delete_messages('uid', app_id='my-app')

        assert result == 3
        mock_batch.commit.assert_called_once()

    def test_delete_applies_inverse_session_metadata_in_same_preconditioned_batch(self):
        """Source deletion and inverse count/ID/preview updates commit together."""
        mock_msg_col = MagicMock()
        mock_delete_query = MagicMock()
        mock_msg_col.where.return_value = mock_delete_query
        mock_delete_query.limit.return_value = mock_delete_query

        doc1 = MagicMock()
        doc1.id = 'msg-1'
        doc1.update_time = object()
        doc1.to_dict.return_value = {'id': 'logical-1', 'chat_session_id': 'sess-1', 'text': 'older'}
        doc2 = MagicMock()
        doc2.id = 'msg-2'
        doc2.update_time = object()
        doc2.to_dict.return_value = {'id': 'logical-2', 'chat_session_id': 'sess-1', 'text': 'latest'}
        mock_delete_query.stream.side_effect = [[doc1, doc2], []]

        mock_session_snapshot = MagicMock()
        mock_session_snapshot.exists = True
        mock_session_snapshot.update_time = object()
        mock_session_snapshot.to_dict.return_value = {
            'message_count': 5,
            'message_ids': ['logical-1', 'logical-2', 'older-id'],
            'preview': 'latest',
        }
        mock_session_ref = MagicMock()
        mock_session_ref.get.return_value = mock_session_snapshot
        mock_session_col = MagicMock()
        mock_session_col.document.return_value = mock_session_ref

        mock_user_ref = MagicMock()
        mock_user_ref.collection.side_effect = lambda name: (
            mock_session_col if name == 'chat_sessions' else mock_msg_col
        )
        mock_batch = MagicMock()

        with patch.object(chat_db, 'db') as patched_db:
            patched_db.collection.return_value.document.return_value = mock_user_ref
            patched_db.batch.return_value = mock_batch
            patched_db.write_option.side_effect = lambda **kwargs: ('last_update', kwargs['last_update_time'])
            result = chat_db.delete_messages('uid', app_id=None)

        assert result == 2
        mock_delete_query.limit.assert_called_with(chat_db.DELETE_MESSAGES_BATCH_LIMIT)
        assert mock_batch.update.call_count == 2
        mock_batch.update.assert_any_call(mock_user_ref, {'chat_context_generation': firestore_stub.Increment(1)})
        mock_batch.update.assert_any_call(
            mock_session_ref,
            {
                'shaped_context': firestore_stub.DELETE_FIELD,
                'shaped_context_revision': firestore_stub.Increment(1),
                'message_ids': firestore_stub.ArrayRemove(['logical-1', 'logical-2']),
                'message_count': firestore_stub.Increment(-2),
                'preview': None,
            },
            option=('last_update', mock_session_snapshot.update_time),
        )
        assert mock_batch.delete.call_count == 2
        assert all(call.kwargs['option'][0] == 'last_update' for call in mock_batch.delete.call_args_list)

    def test_overlapping_clear_requeries_after_precondition_conflict(self):
        """A losing clear never applies a second decrement to already-deleted docs."""
        mock_msg_col = MagicMock()
        mock_delete_query = MagicMock()
        mock_msg_col.where.return_value = mock_delete_query
        mock_delete_query.limit.return_value = mock_delete_query

        message = MagicMock()
        message.id = 'msg-1'
        message.update_time = object()
        message.to_dict.return_value = {'id': 'logical-1', 'chat_session_id': 'sess-1'}
        mock_delete_query.stream.side_effect = [[message], []]

        mock_session_snapshot = MagicMock()
        mock_session_snapshot.exists = True
        mock_session_snapshot.update_time = object()
        mock_session_snapshot.to_dict.return_value = {'message_count': 1}
        mock_session_ref = MagicMock()
        mock_session_ref.get.return_value = mock_session_snapshot
        mock_session_col = MagicMock()
        mock_session_col.document.return_value = mock_session_ref

        mock_user_ref = MagicMock()
        mock_user_ref.collection.side_effect = lambda name: (
            mock_session_col if name == 'chat_sessions' else mock_msg_col
        )
        mock_batch = MagicMock()
        mock_batch.commit.side_effect = chat_db.FailedPrecondition('overlapping clear won')

        with patch.object(chat_db, 'db') as patched_db:
            patched_db.collection.return_value.document.return_value = mock_user_ref
            patched_db.batch.return_value = mock_batch
            patched_db.write_option.return_value = object()
            result = chat_db.delete_messages('uid', app_id=None)

        assert result == 0
        mock_batch.commit.assert_called_once()

    def test_persistent_precondition_conflict_is_bounded(self):
        """A hot session cannot hold a sync worker in an unbounded retry loop."""
        mock_msg_col = MagicMock()
        mock_delete_query = MagicMock()
        mock_msg_col.where.return_value = mock_delete_query
        mock_delete_query.limit.return_value = mock_delete_query

        message = MagicMock()
        message.id = 'msg-1'
        message.update_time = object()
        message.to_dict.return_value = {'id': 'logical-1', 'chat_session_id': 'sess-1'}
        mock_delete_query.stream.side_effect = [[message] for _ in range(chat_db.DELETE_MESSAGES_CONFLICT_RETRIES)]

        mock_session_snapshot = MagicMock()
        mock_session_snapshot.exists = True
        mock_session_snapshot.update_time = object()
        mock_session_snapshot.to_dict.return_value = {'message_count': 1}
        mock_session_ref = MagicMock()
        mock_session_ref.get.return_value = mock_session_snapshot
        mock_session_col = MagicMock()
        mock_session_col.document.return_value = mock_session_ref

        mock_user_ref = MagicMock()
        mock_user_ref.collection.side_effect = lambda name: (
            mock_session_col if name == 'chat_sessions' else mock_msg_col
        )
        mock_batch = MagicMock()
        mock_batch.commit.side_effect = chat_db.FailedPrecondition('persistent conflict')

        with patch.object(chat_db, 'db') as patched_db:
            patched_db.collection.return_value.document.return_value = mock_user_ref
            patched_db.batch.return_value = mock_batch
            patched_db.write_option.return_value = object()
            with pytest.raises(chat_db.FailedPrecondition, match='persistent conflict'):
                chat_db.delete_messages('uid', app_id=None)

        assert mock_batch.commit.call_count == chat_db.DELETE_MESSAGES_CONFLICT_RETRIES


class TestLlmUsageBucketParam:
    """Verify configurable bucket parameter in LLM usage functions."""

    def test_custom_bucket_dual_writes(self):
        """record_llm_usage_bucket with custom bucket writes to both bucket and bucket_account."""
        mock_ref = MagicMock()

        with patch.object(llm_usage_db, 'db') as patched_db:
            patched_db.collection.return_value.document.return_value.collection.return_value.document.return_value = (
                mock_ref
            )
            llm_usage_db.record_llm_usage_bucket(
                'uid',
                input_tokens=10,
                output_tokens=20,
                bucket='custom_feature',
                account='openai',
            )

        set_call = mock_ref.set.call_args
        update_data = set_call[0][0]
        # Primary bucket. `set(merge=True)` reads a dot as a literal character, not as a
        # field path, so the counters must arrive already nested for a reader that walks
        # bucket -> counter to find them.
        assert 'input_tokens' in update_data['custom_feature']
        assert 'output_tokens' in update_data['custom_feature']
        assert 'call_count' in update_data['custom_feature']
        # Per-account bucket
        assert 'input_tokens' in update_data['custom_feature_openai']
        assert 'output_tokens' in update_data['custom_feature_openai']

    def test_get_total_llm_cost_custom_bucket(self):
        """get_total_llm_cost with custom bucket reads from the specified bucket only."""
        mock_doc1 = MagicMock()
        mock_doc1.to_dict.return_value = {
            'custom_feature': {'cost_usd': 0.5},
            'custom_feature_openai': {'cost_usd': 0.5},  # Should NOT be double-counted
            'desktop_chat': {'cost_usd': 1.0},  # Different bucket, should be excluded
        }
        mock_col = MagicMock()
        mock_col.stream.return_value = [mock_doc1]

        with patch.object(llm_usage_db, 'db') as patched_db:
            patched_db.collection.return_value.document.return_value.collection.return_value = mock_col
            result = llm_usage_db.get_total_llm_cost('uid', bucket='custom_feature')

        assert result == 0.5  # Only custom_feature, not custom_feature_openai or desktop_chat


# ===========================================================================
# 3. SCORE COMPUTATION TESTS (mock Firestore)
# ===========================================================================


class TestDailyScoreWireCompat:
    """Verify daily-score returns Swift DailyScore-compatible fields."""

    def _make_mock_doc(self, data):
        doc = MagicMock()
        doc.to_dict.return_value = data
        doc.id = data.get('id', 'doc-1')
        return doc

    def test_daily_score_uses_completed_tasks_and_total_tasks(self):
        """get_daily_score returns completed_tasks/total_tasks, not completed/total."""
        mock_col = MagicMock()
        mock_query = MagicMock()
        mock_query.where.return_value = mock_query
        mock_query.stream.return_value = [
            self._make_mock_doc({'completed': True}),
            self._make_mock_doc({'completed': False}),
        ]
        mock_col.where.return_value = mock_query

        with patch.object(action_items_db, 'db') as patched_db:
            patched_db.collection.return_value.document.return_value.collection.return_value = mock_col
            result = action_items_db.get_daily_score('test-uid', date='2025-01-15')

        assert 'completed_tasks' in result, f"Expected completed_tasks, got keys: {result.keys()}"
        assert 'total_tasks' in result, f"Expected total_tasks, got keys: {result.keys()}"
        assert 'completed' not in result, "Should not have raw 'completed' key"
        assert 'total' not in result, "Should not have raw 'total' key"
        assert result['completed_tasks'] == 1
        assert result['total_tasks'] == 2
        assert result['date'] == '2025-01-15'
        assert result['score'] == 50


class _ScoreDoc:
    def __init__(self, doc_id, data):
        self.id = doc_id
        self._data = data

    def to_dict(self):
        return self._data


class _ScoreFilter:
    def __init__(self, field_path, op_string, value):
        self.field_path = field_path
        self.op_string = op_string
        self.value = value


class _ScoreCount:
    def __init__(self, value):
        self.value = value


class _ScoreAggregation:
    def __init__(self, query):
        self.query = query

    def get(self):
        return [[_ScoreCount(len(self.query._matching_docs()))]]


class _ScoreQuery:
    def __init__(self, docs, filters=(), tracker=None, cursor=None, page_limit=None):
        self.docs = docs
        self.filters = filters
        self.tracker = tracker if tracker is not None else {'filters': [], 'streams': []}
        self.cursor = cursor
        self.page_limit = page_limit

    def where(self, *, filter):
        self.tracker['filters'].append((filter.field_path, filter.op_string, filter.value))
        return _ScoreQuery(
            self.docs,
            self.filters + ((filter.field_path, filter.op_string, filter.value),),
            self.tracker,
            self.cursor,
            self.page_limit,
        )

    def order_by(self, *_args, **_kwargs):
        return self

    def limit(self, value):
        return _ScoreQuery(self.docs, self.filters, self.tracker, self.cursor, value)

    def start_after(self, cursor):
        return _ScoreQuery(self.docs, self.filters, self.tracker, cursor, self.page_limit)

    def _matching_docs(self):
        docs = self.docs
        for field, op, value in self.filters:
            if op == '==':
                docs = [
                    doc for doc in docs if type(doc._data.get(field)) is type(value) and doc._data.get(field) == value
                ]
            elif op == '>=':
                docs = [doc for doc in docs if doc._data.get(field) is not None and doc._data[field] >= value]
            elif op == '<':
                docs = [doc for doc in docs if doc._data.get(field) is not None and doc._data[field] < value]
            else:
                raise AssertionError(f'unsupported fake filter: {op}')
        if self.cursor is not None:
            cursor_index = next(index for index, doc in enumerate(docs) if doc.id == self.cursor.id)
            docs = docs[cursor_index + 1 :]
        return docs[: self.page_limit]

    def count(self):
        return _ScoreAggregation(self)

    def stream(self):
        self.tracker['streams'].append(self.filters)
        return self._matching_docs()


class _ScoreFirestore:
    def __init__(self, rows):
        self.query = _ScoreQuery([_ScoreDoc(f'task-{index}', row) for index, row in enumerate(rows)])

    def collection(self, _name):
        if _name == action_items_db.action_items_collection:
            return self.query
        return self

    def document(self, _doc_id):
        return self


class TestScoreComputation:
    """Verify score computation logic through aggregate-query semantics."""

    @pytest.fixture(autouse=True)
    def _use_evaluable_field_filters(self, monkeypatch):
        monkeypatch.setattr(action_items_db, 'FieldFilter', _ScoreFilter)

    def test_weekly_uses_created_at_and_seven_day_window(self):
        from datetime import timedelta

        client = _ScoreFirestore([])
        action_items_db.get_scores('test-uid', date='2026-07-19', firestore_client=client)

        day = datetime(2026, 7, 19, tzinfo=timezone.utc)
        filters = client.query.tracker['filters']
        created_at_lower = [value for field, op, value in filters if field == 'created_at' and op == '>=']
        assert created_at_lower == [day - timedelta(days=6)] * 2

    def test_default_tab_daily_when_highest(self):
        day = datetime(2025, 1, 15, 12, tzinfo=timezone.utc)
        client = _ScoreFirestore(
            [
                {'completed': True, 'due_at': day, 'created_at': day},
                {'completed': True, 'due_at': day, 'created_at': day},
            ]
        )

        result = action_items_db.get_scores('test-uid', date='2025-01-15', firestore_client=client)

        assert result['default_tab'] == 'daily'

    def test_default_tab_weekly_when_no_daily_tasks(self):
        day = datetime(2025, 1, 15, 12, tzinfo=timezone.utc)
        client = _ScoreFirestore(
            [
                {'completed': True, 'created_at': day},
                {'completed': False, 'created_at': day},
            ]
        )

        result = action_items_db.get_scores('test-uid', date='2025-01-15', firestore_client=client)

        assert result['default_tab'] == 'weekly'

    def test_default_tab_overall_when_weekly_is_lower(self):
        client = _ScoreFirestore(
            [
                {'completed': False, 'created_at': datetime(2025, 1, 15, 12, tzinfo=timezone.utc)},
                {'completed': True, 'created_at': datetime(2024, 1, 1, tzinfo=timezone.utc)},
            ]
        )

        result = action_items_db.get_scores('test-uid', date='2025-01-15', firestore_client=client)

        assert result['default_tab'] == 'overall'

    def test_soft_deleted_tasks_are_subtracted_without_full_document_scans(self):
        day = datetime(2025, 1, 15, 12, tzinfo=timezone.utc)
        client = _ScoreFirestore(
            [
                {'completed': True, 'due_at': day, 'created_at': day},
                {'completed': True, 'deleted': True, 'due_at': day, 'created_at': day},
            ]
        )

        result = action_items_db.get_scores('test-uid', date='2025-01-15', firestore_client=client)

        assert result['daily'] == {'score': 100.0, 'completed_tasks': 1, 'total_tasks': 1}
        assert result['weekly'] == {'score': 100.0, 'completed_tasks': 1, 'total_tasks': 1}
        assert result['overall'] == {'score': 100.0, 'completed_tasks': 1, 'total_tasks': 1}
        assert client.query.tracker['streams'] == [(('deleted', '==', True),)]


# ===========================================================================
# 4. LLM USAGE TESTS (mock Firestore)
# ===========================================================================


class TestLlmUsage:
    """Verify LLM usage dual-write and cost summation."""

    def test_record_dual_writes_desktop_chat_and_account(self):
        """record_llm_usage_bucket dual-writes both 'desktop_chat' and 'desktop_chat_{account}'."""
        mock_ref = MagicMock()
        with patch.object(llm_usage_db, 'db') as patched_db:
            patched_db.collection.return_value.document.return_value.collection.return_value.document.return_value = (
                mock_ref
            )
            llm_usage_db.record_llm_usage_bucket(
                'test-uid',
                input_tokens=100,
                output_tokens=50,
                account='anthropic',
            )

        # Verify set(merge=True) was called
        mock_ref.set.assert_called_once()
        update_data = mock_ref.set.call_args[0][0]
        assert mock_ref.set.call_args[1] == {'merge': True}

        # Must have both desktop_chat and desktop_chat_anthropic buckets
        assert update_data.get('desktop_chat'), "Missing desktop_chat bucket"
        assert update_data.get('desktop_chat_anthropic'), "Missing desktop_chat_anthropic bucket"

        # Verify input_tokens increment is present for both buckets
        assert 'input_tokens' in update_data['desktop_chat']
        assert 'input_tokens' in update_data['desktop_chat_anthropic']

    def test_record_default_account_omi(self):
        """Default account produces desktop_chat_omi keys."""
        mock_ref = MagicMock()
        with patch.object(llm_usage_db, 'db') as patched_db:
            patched_db.collection.return_value.document.return_value.collection.return_value.document.return_value = (
                mock_ref
            )
            llm_usage_db.record_llm_usage_bucket('test-uid', input_tokens=10, output_tokens=5)

        update_data = mock_ref.set.call_args[0][0]
        assert 'input_tokens' in update_data['desktop_chat_omi']

    def test_get_total_cost_only_sums_desktop_chat_bucket(self):
        """get_total_llm_cost only sums the desktop_chat bucket, not desktop_chat_{account}."""
        doc1 = MagicMock()
        doc1.to_dict.return_value = {
            'desktop_chat': {'cost_usd': 0.05, 'call_count': 10},
            'desktop_chat_anthropic': {'cost_usd': 0.05, 'call_count': 10},
        }
        doc2 = MagicMock()
        doc2.to_dict.return_value = {
            'desktop_chat': {'cost_usd': 0.03, 'call_count': 5},
            'desktop_chat_omi': {'cost_usd': 0.03, 'call_count': 5},
        }

        mock_col = MagicMock()
        mock_col.stream.return_value = [doc1, doc2]

        with patch.object(llm_usage_db, 'db') as patched_db:
            patched_db.collection.return_value.document.return_value.collection.return_value = mock_col
            total = llm_usage_db.get_total_llm_cost('test-uid')

        # Should only sum desktop_chat: 0.05 + 0.03 = 0.08
        assert total == round(0.08, 6)

    def test_get_total_cost_ignores_non_dict_desktop_chat(self):
        """get_total_llm_cost handles docs where desktop_chat is not a dict."""
        doc1 = MagicMock()
        doc1.to_dict.return_value = {'desktop_chat': 'corrupted', 'other_key': 123}
        doc2 = MagicMock()
        doc2.to_dict.return_value = {'desktop_chat': {'cost_usd': 0.01}}

        mock_col = MagicMock()
        mock_col.stream.return_value = [doc1, doc2]

        with patch.object(llm_usage_db, 'db') as patched_db:
            patched_db.collection.return_value.document.return_value.collection.return_value = mock_col
            total = llm_usage_db.get_total_llm_cost('test-uid')

        assert total == 0.01


# ===========================================================================
# 5. BATCH LIMIT TEST
# ===========================================================================


class TestBatchLimit:
    """Verify _commit_batch triggers commit at BATCH_LIMIT=500."""

    def test_commit_at_batch_limit(self):
        """_commit_batch commits and returns fresh batch when count >= BATCH_LIMIT."""
        mock_batch = MagicMock()
        new_batch = MagicMock()
        with patch.object(staged_tasks_db, 'db') as patched_db:
            patched_db.batch.return_value = new_batch
            result_batch, result_count = staged_tasks_db._commit_batch(mock_batch, 500)

        mock_batch.commit.assert_called_once()
        assert result_batch is new_batch
        assert result_count == 0

    def test_no_commit_below_limit(self):
        """_commit_batch does NOT commit when count < BATCH_LIMIT."""
        mock_batch = MagicMock()

        result_batch, result_count = staged_tasks_db._commit_batch(mock_batch, 499)

        mock_batch.commit.assert_not_called()
        assert result_batch is mock_batch
        assert result_count == 499

    def test_batch_limit_is_500(self):
        """BATCH_LIMIT constant is 500."""
        assert staged_tasks_db.BATCH_LIMIT == 500


# ===========================================================================
# 6. PROMOTE RESPONSE WIRE-COMPAT (PromoteResponse envelope)
# ===========================================================================

import database.focus_sessions as focus_sessions_db


class TestPromoteResponseWireCompat:
    """Verify promote endpoint returns PromoteResponse envelope expected by Swift client."""

    def test_promote_returns_envelope_when_task_exists(self):
        """Router selects the first projection and builds the response envelope."""
        from routers.staged_tasks import promote_staged_task

        mock_action_item = {'id': 'ai-1', 'description': 'Test task', 'completed': False}
        candidate = MagicMock(candidate_id='candidate-1')

        with (
            patch.object(staged_router, '_merged_staged_projection', return_value=[{'id': 'candidate-1'}]),
            patch.object(
                staged_router,
                '_control',
                return_value=MagicMock(account_generation=7),
            ),
            patch.object(staged_router, '_candidate_for_public_id', return_value=candidate),
            patch.object(staged_router, '_accept_candidate', return_value=mock_action_item) as accept_candidate,
            patch.object(staged_router, '_retire_candidate_historical_rows') as retire_rows,
        ):
            result = promote_staged_task(uid='test-uid')

        accept_candidate.assert_called_once_with('test-uid', candidate, account_generation=7)
        retire_rows.assert_called_once_with('test-uid', candidate)
        assert result['promoted'] is True
        assert result['reason'] is None
        assert result['promoted_task'] == mock_action_item

    def test_promote_returns_envelope_when_no_tasks(self):
        """Router wraps None in {promoted: false, reason: '...', promoted_task: null}."""
        from routers.staged_tasks import promote_staged_task

        with patch.object(staged_router, '_merged_staged_projection', return_value=[]):
            result = promote_staged_task(uid='test-uid')

        assert result['promoted'] is False
        assert result['reason'] is not None
        assert result['promoted_task'] is None

    def test_migrate_returns_status_string(self):
        """migrate endpoint returns {status: str} matching Swift StatusResponse."""
        from routers.staged_tasks import migrate_ai_tasks

        result = migrate_ai_tasks(uid='test-uid')

        assert 'status' in result
        assert isinstance(result['status'], str)
        assert result['status'].startswith('legacy task migration retired')

    def test_migrate_conversation_items_returns_status_migrated_deleted(self):
        """migrate-conversation-items returns {status, migrated, deleted} matching Swift MigrateResponse."""
        from routers.staged_tasks import migrate_conversation_items

        with patch.object(
            staged_router.staged_tasks_db,
            'restore_legacy_conversation_items',
            side_effect=AssertionError('retired compatibility route must not bulk-migrate'),
        ):
            result = migrate_conversation_items(uid='test-uid', limit=50, cursor=None)

        assert result['status'] == 'ok'
        assert result['migrated'] == 0
        assert 'deleted' in result
        assert result['restored'] == 0


# ===========================================================================
# 7. FOCUS STATS WIRE-COMPAT (FocusStatsResponse shape)
# ===========================================================================


class TestFocusStatsWireCompat:
    """Verify focus stats returns FocusStatsResponse shape expected by Swift client."""

    def test_focus_stats_has_all_required_fields(self):
        """get_focus_stats returns date, focused_minutes, distracted_minutes, session_count, etc."""
        with patch.object(focus_sessions_db, 'get_focus_sessions', return_value=[]):
            result = focus_sessions_db.get_focus_stats('test-uid', date='2025-01-15')

        required_keys = {
            'date',
            'focused_minutes',
            'distracted_minutes',
            'session_count',
            'focused_count',
            'distracted_count',
            'top_distractions',
        }
        assert required_keys.issubset(result.keys()), f"Missing keys: {required_keys - result.keys()}"

    def test_focus_stats_computes_minutes(self):
        """Focused/distracted times are reported in minutes."""
        sessions = [
            {'status': 'focused', 'duration_seconds': 300},
            {'status': 'focused', 'duration_seconds': 180},
            {'status': 'distracted', 'duration_seconds': 120, 'app_or_site': 'Twitter'},
        ]
        with patch.object(focus_sessions_db, 'get_focus_sessions', return_value=sessions):
            result = focus_sessions_db.get_focus_stats('test-uid', date='2025-01-15')

        assert result['focused_minutes'] == 8  # (300+180)//60
        assert result['distracted_minutes'] == 2  # 120//60
        assert result['session_count'] == 3
        assert result['focused_count'] == 2
        assert result['distracted_count'] == 1
        assert result['date'] == '2025-01-15'

    def test_top_distractions_is_list_of_dicts(self):
        """top_distractions must be list of {app_or_site, total_seconds, count} dicts, not tuples."""
        sessions = [
            {'status': 'distracted', 'duration_seconds': 120, 'app_or_site': 'Twitter'},
            {'status': 'distracted', 'duration_seconds': 60, 'app_or_site': 'Twitter'},
            {'status': 'distracted', 'duration_seconds': 300, 'app_or_site': 'Reddit'},
        ]
        with patch.object(focus_sessions_db, 'get_focus_sessions', return_value=sessions):
            result = focus_sessions_db.get_focus_stats('test-uid', date='2025-01-15')

        distractions = result['top_distractions']
        assert isinstance(distractions, list)
        assert len(distractions) == 2

        # Sorted by total_seconds descending: Reddit (300) > Twitter (180)
        assert distractions[0]['app_or_site'] == 'Reddit'
        assert distractions[0]['total_seconds'] == 300
        assert distractions[0]['count'] == 1
        assert distractions[1]['app_or_site'] == 'Twitter'
        assert distractions[1]['total_seconds'] == 180
        assert distractions[1]['count'] == 2


# ===========================================================================
# 8. MODEL PARITY (inline models match routers/users.py source)
# ===========================================================================


class TestModelParity:
    """Verify inline test models match the real router models via AST."""

    def test_notification_settings_fields_match_source(self):
        """Inline UpdateNotificationSettingsRequest matches routers/users.py definition."""
        import ast

        source = (BACKEND_DIR / 'routers' / 'users.py').read_text(encoding='utf-8')
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef) and node.name == 'UpdateNotificationSettingsRequest':
                field_names = [
                    stmt.target.id
                    for stmt in node.body
                    if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name)
                ]
                break
        else:
            pytest.fail("UpdateNotificationSettingsRequest not found in routers/users.py")
        expected = [f.alias or name for name, f in UpdateNotificationSettingsRequest.model_fields.items()]
        assert set(field_names) == set(expected), f"Field mismatch: source={field_names} test={expected}"

    def test_llm_usage_fields_match_source(self):
        """Inline RecordLlmUsageBucketRequest matches routers/users.py definition."""
        import ast

        source = (BACKEND_DIR / 'routers' / 'users.py').read_text(encoding='utf-8')
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef) and node.name == 'RecordLlmUsageBucketRequest':
                field_names = [
                    stmt.target.id
                    for stmt in node.body
                    if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name)
                ]
                break
        else:
            pytest.fail("RecordLlmUsageBucketRequest not found in routers/users.py")
        expected = [f.alias or name for name, f in RecordLlmUsageBucketRequest.model_fields.items()]
        assert set(field_names) == set(expected), f"Field mismatch: source={field_names} test={expected}"


# ===========================================================================
# 9. RATING=0 BOUNDARY (route rejects 0 despite model allowing it)
# ===========================================================================


class TestRatingZeroBoundary:
    """Verify rating=0 is accepted by Pydantic but rejected by route logic."""

    def test_rating_0_passes_model(self):
        """RateMessageRequest allows rating=0 (within ge=-1, le=1)."""
        r = RateMessageRequest(rating=0)
        assert r.rating == 0

    def test_rating_0_rejected_by_route(self):
        """The rate_message route rejects rating=0 with 400."""
        from routers.chat_sessions import rate_message

        with pytest.raises(Exception) as exc_info:
            rate_message(message_id='msg-1', request=RateMessageRequest(rating=0), uid='test-uid')
        assert '400' in str(exc_info.value) or 'Rating must be' in str(exc_info.value)


# ===========================================================================
# 10. MIGRATION BATCH INTEGRATION (exercises real caller accounting)
# ===========================================================================


class TestLegacyConversationRecovery:
    """Exercise the recovery path for rows moved by the retired migration."""

    def test_restore_legacy_conversation_items_recreates_exact_marked_rows(self):
        """Recovery removes only its marker and atomically recreates the original action item."""
        staged_snapshot = MagicMock()
        staged_snapshot.id = 'legacy-task'
        staged_snapshot.update_time = object()
        staged_snapshot.to_dict.return_value = {
            'id': 'legacy-task',
            'description': 'Call supplier',
            'conversation_id': 'conversation-1',
            'completed': False,
            'source': 'conversation_migration',
        }
        ordinary_staged_snapshot = MagicMock()
        ordinary_staged_snapshot.id = 'ordinary-staged-task'
        ordinary_staged_snapshot.to_dict.return_value = {
            'id': 'ordinary-staged-task',
            'description': 'Keep this staged task',
            'completed': False,
            'source': 'screenshot',
        }
        action_items_col = MagicMock()
        staged_col = MagicMock()
        recovery_query = MagicMock()
        recovery_query.order_by.return_value = recovery_query
        recovery_query.limit.return_value = recovery_query
        recovery_query.stream.return_value = [staged_snapshot, ordinary_staged_snapshot]
        staged_col.where.return_value = recovery_query
        action_item_ref = MagicMock()
        action_items_col.document.return_value = action_item_ref
        staged_ref = MagicMock()
        staged_col.document.return_value = staged_ref
        batch = MagicMock()
        delete_option = object()

        def col_side_effect(collection_name):
            return action_items_col if collection_name == 'action_items' else staged_col

        firestore_client = MagicMock()
        firestore_client.collection.return_value.document.return_value.collection.side_effect = col_side_effect
        firestore_client.batch.return_value = batch
        firestore_client.write_option.return_value = delete_option
        with patch.object(staged_tasks_db, 'get_firestore_client') as get_firestore_client:
            result = staged_tasks_db.restore_legacy_conversation_items('test-uid', firestore_client=firestore_client)

        get_firestore_client.assert_not_called()

        assert result == {
            'restored': 1,
            'skipped_existing': 0,
            'has_more': False,
            'next_cursor': None,
        }
        batch.create.assert_called_once_with(
            action_item_ref,
            {
                'description': 'Call supplier',
                'conversation_id': 'conversation-1',
                'completed': False,
            },
        )
        firestore_client.write_option.assert_called_once_with(last_update_time=staged_snapshot.update_time)
        batch.delete.assert_called_once_with(staged_ref, option=delete_option)
        batch.commit.assert_called_once()

    @pytest.mark.parametrize('conflict_error', ['already_exists', 'conflict'])
    def test_restore_legacy_conversation_items_does_not_overwrite_an_existing_task(self, conflict_error):
        """An identity collision preserves both copies instead of overwriting current task data."""
        from google.api_core.exceptions import AlreadyExists, Conflict

        staged_snapshot = MagicMock()
        staged_snapshot.id = 'legacy-task'
        staged_snapshot.to_dict.return_value = {
            'id': 'legacy-task',
            'description': 'Call supplier',
            'completed': False,
            'source': 'conversation_migration',
        }
        action_items_col = MagicMock()
        staged_col = MagicMock()
        recovery_query = MagicMock()
        recovery_query.order_by.return_value = recovery_query
        recovery_query.limit.return_value = recovery_query
        recovery_query.stream.return_value = [staged_snapshot]
        staged_col.where.return_value = recovery_query
        batch = MagicMock()
        batch.commit.side_effect = {
            'already_exists': AlreadyExists('task already exists'),
            'conflict': Conflict('task already exists'),
        }[conflict_error]

        def col_side_effect(collection_name):
            return action_items_col if collection_name == 'action_items' else staged_col

        firestore_client = MagicMock()
        firestore_client.collection.return_value.document.return_value.collection.side_effect = col_side_effect
        firestore_client.batch.return_value = batch
        result = staged_tasks_db.restore_legacy_conversation_items('test-uid', firestore_client=firestore_client)

        assert result == {
            'restored': 0,
            'skipped_existing': 1,
            'has_more': False,
            'next_cursor': None,
        }
        batch.delete.assert_called_once()

    def test_restore_legacy_conversation_items_skips_stale_row_and_continues(self):
        """A staged-row precondition race refreshes the row and retries the restore."""
        from google.api_core.exceptions import FailedPrecondition

        snapshots = []
        for index in range(2):
            snapshot = MagicMock()
            snapshot.id = f'legacy-task-{index}'
            snapshot.update_time = object()
            snapshot.to_dict.return_value = {
                'id': snapshot.id,
                'description': f'Call supplier {index}',
                'completed': False,
                'source': 'conversation_migration',
            }
            snapshots.append(snapshot)

        action_items_col = MagicMock()
        staged_col = MagicMock()
        recovery_query = MagicMock()
        recovery_query.order_by.return_value = recovery_query
        recovery_query.limit.return_value = recovery_query
        recovery_query.stream.return_value = snapshots
        staged_col.where.return_value = recovery_query
        batch = MagicMock()
        batch.commit.side_effect = [FailedPrecondition('staged row changed'), None, None]
        refreshed_snapshot = MagicMock()
        refreshed_snapshot.id = snapshots[0].id
        refreshed_snapshot.update_time = object()
        refreshed_snapshot.exists = True
        refreshed_snapshot.to_dict.return_value = {
            'id': refreshed_snapshot.id,
            'description': 'Updated supplier call',
            'completed': False,
            'source': 'conversation_migration',
        }

        def col_side_effect(collection_name):
            return action_items_col if collection_name == 'action_items' else staged_col

        firestore_client = MagicMock()
        firestore_client.collection.return_value.document.return_value.collection.side_effect = col_side_effect
        firestore_client.batch.return_value = batch
        staged_col.document.return_value.get.return_value = refreshed_snapshot

        result = staged_tasks_db.restore_legacy_conversation_items('test-uid', firestore_client=firestore_client)

        assert result == {
            'restored': 2,
            'skipped_existing': 0,
            'has_more': False,
            'next_cursor': None,
        }
        assert batch.commit.call_count == 3
        assert batch.create.call_count == 3
        assert batch.delete.call_count == 3
        assert staged_col.document.return_value.get.call_count == 1

    def test_restore_legacy_conversation_items_does_not_acknowledge_repeated_stale_rows(self):
        """Repeated contention fails the sweep instead of marking the row recovered."""
        from google.api_core.exceptions import FailedPrecondition

        staged_snapshot = MagicMock()
        staged_snapshot.id = 'legacy-task'
        staged_snapshot.update_time = object()
        staged_snapshot.to_dict.return_value = {
            'id': 'legacy-task',
            'description': 'Call supplier',
            'completed': False,
            'source': 'conversation_migration',
        }
        refreshed_snapshots = []
        for index in range(staged_tasks_db.LEGACY_CONVERSATION_RECOVERY_MAX_CONTENTION_RETRIES):
            refreshed = MagicMock()
            refreshed.id = staged_snapshot.id
            refreshed.update_time = object()
            refreshed.exists = True
            refreshed.to_dict.return_value = {
                'id': staged_snapshot.id,
                'description': f'Call supplier {index}',
                'completed': False,
                'source': 'conversation_migration',
            }
            refreshed_snapshots.append(refreshed)

        action_items_col = MagicMock()
        staged_col = MagicMock()
        recovery_query = MagicMock()
        recovery_query.order_by.return_value = recovery_query
        recovery_query.limit.return_value = recovery_query
        recovery_query.stream.return_value = [staged_snapshot]
        staged_col.where.return_value = recovery_query
        staged_ref = staged_col.document.return_value
        staged_ref.get.side_effect = refreshed_snapshots
        batch = MagicMock()
        batch.commit.side_effect = [
            FailedPrecondition(f'staged row changed {index}')
            for index in range(staged_tasks_db.LEGACY_CONVERSATION_RECOVERY_MAX_CONTENTION_RETRIES + 1)
        ]

        def col_side_effect(collection_name):
            return action_items_col if collection_name == 'action_items' else staged_col

        firestore_client = MagicMock()
        firestore_client.collection.return_value.document.return_value.collection.side_effect = col_side_effect
        firestore_client.batch.return_value = batch

        with pytest.raises(FailedPrecondition):
            staged_tasks_db.restore_legacy_conversation_items('test-uid', firestore_client=firestore_client)

        assert batch.commit.call_count == staged_tasks_db.LEGACY_CONVERSATION_RECOVERY_MAX_CONTENTION_RETRIES + 1
        assert staged_ref.get.call_count == staged_tasks_db.LEGACY_CONVERSATION_RECOVERY_MAX_CONTENTION_RETRIES

    def test_restore_legacy_conversation_items_pages_by_document_id(self):
        """Recovery bounds each request and returns an exclusive continuation cursor."""
        snapshots = []
        for index in range(3):
            snapshot = MagicMock()
            snapshot.id = f'legacy-{index}'
            snapshot.to_dict.return_value = {
                'id': f'legacy-{index}',
                'description': f'Call supplier {index}',
                'completed': False,
                'source': 'conversation_migration',
            }
            snapshots.append(snapshot)

        action_items_col = MagicMock()
        staged_col = MagicMock()
        recovery_query = MagicMock()
        recovery_query.order_by.return_value = recovery_query
        recovery_query.limit.return_value = recovery_query
        recovery_query.stream.return_value = snapshots
        staged_col.where.return_value = recovery_query

        firestore_client = MagicMock()
        firestore_client.collection.return_value.document.return_value.collection.side_effect = (
            lambda collection_name: (action_items_col if collection_name == 'action_items' else staged_col)
        )
        result = staged_tasks_db.restore_legacy_conversation_items(
            'test-uid', limit=2, firestore_client=firestore_client
        )

        recovery_query.order_by.assert_called_once_with('__name__')
        recovery_query.limit.assert_called_once_with(3)
        assert result == {
            'restored': 2,
            'skipped_existing': 0,
            'has_more': True,
            'next_cursor': 'legacy-1',
        }

    def test_restore_legacy_conversation_items_applies_exclusive_cursor(self):
        """A continuation skips already-scanned collisions instead of retrying them forever."""
        action_items_col = MagicMock()
        staged_col = MagicMock()
        recovery_query = MagicMock()
        recovery_query.order_by.return_value = recovery_query
        recovery_query.start_after.return_value = recovery_query
        recovery_query.limit.return_value = recovery_query
        recovery_query.stream.return_value = []
        staged_col.where.return_value = recovery_query
        cursor_ref = MagicMock()
        staged_col.document.return_value = cursor_ref

        firestore_client = MagicMock()
        firestore_client.collection.return_value.document.return_value.collection.side_effect = (
            lambda collection_name: (action_items_col if collection_name == 'action_items' else staged_col)
        )
        result = staged_tasks_db.restore_legacy_conversation_items(
            'test-uid', cursor='legacy-1', firestore_client=firestore_client
        )

        recovery_query.start_after.assert_called_once_with({'__name__': cursor_ref})
        assert result == {
            'restored': 0,
            'skipped_existing': 0,
            'has_more': False,
            'next_cursor': None,
        }

    def test_released_recovery_route_is_inert_under_universal_candidate_authority(self):
        """Released shape stays decodable without moving historical rows to action items."""
        with patch.object(
            staged_router.staged_tasks_db,
            'restore_legacy_conversation_items',
            side_effect=AssertionError('retired recovery must not bypass Candidate authority'),
        ):
            result = staged_router.restore_legacy_conversation_items(uid='test-uid', limit=50, cursor=None)

        assert result == {
            'status': 'ok',
            'restored': 0,
            'skipped_existing': 0,
            'has_more': False,
            'next_cursor': None,
        }


# ============================================================================
# TESTER-REQUESTED: Focus-stats duration_seconds=0 boundary
# ============================================================================


class TestFocusStatsDurationBoundary:
    """Verify duration_seconds=0 and missing duration behavior."""

    def test_distracted_zero_duration_treated_as_default(self):
        """Explicit duration_seconds=0 is preserved as 0 seconds in get_focus_stats."""
        sessions = [{'status': 'distracted', 'app_or_site': 'Twitter', 'duration_seconds': 0}]
        with patch.object(focus_sessions_db, 'get_focus_sessions', return_value=sessions):
            result = focus_sessions_db.get_focus_stats('uid', '2026-04-06')
        assert result['distracted_minutes'] == 0
        assert result['top_distractions'][0]['total_seconds'] == 0

    def test_distracted_missing_duration_treated_as_default(self):
        """Missing duration_seconds defaults to 60 via `or 60`."""
        sessions = [{'status': 'distracted', 'app_or_site': 'Reddit'}]
        with patch.object(focus_sessions_db, 'get_focus_sessions', return_value=sessions):
            result = focus_sessions_db.get_focus_stats('uid', '2026-04-06')
        assert result['distracted_minutes'] == 1

    def test_focused_zero_duration_is_zero(self):
        """Focused sessions with duration_seconds=0 contribute 0 minutes."""
        sessions = [{'status': 'focused', 'duration_seconds': 0}]
        with patch.object(focus_sessions_db, 'get_focus_sessions', return_value=sessions):
            result = focus_sessions_db.get_focus_stats('uid', '2026-04-06')
        assert result['focused_minutes'] == 0


# ============================================================================
# TESTER-REQUESTED: BatchUpdateScoresRequest max_length=500 validation
# ============================================================================


class TestBatchScoresOverflow:
    """Verify batch-scores rejects >500 items via Pydantic validation."""

    def test_501_scores_rejected(self):
        """BatchUpdateScoresRequest rejects list with 501 entries."""
        with pytest.raises(ValidationError):
            BatchUpdateScoresRequest(
                scores=[BatchScoreEntry(id=f'id-{i}', relevance_score=i % 1000) for i in range(501)]
            )

    def test_500_scores_accepted(self):
        """BatchUpdateScoresRequest accepts list with exactly 500 entries."""
        req = BatchUpdateScoresRequest(
            scores=[BatchScoreEntry(id=f'id-{i}', relevance_score=i % 1000) for i in range(500)]
        )
        assert len(req.scores) == 500


# ============================================================================
# TESTER-REQUESTED: Session-scoped query precedence
# ============================================================================


class TestSessionScopedPrecedence:
    """Verify session_id takes precedence over app_id in get_messages/delete_messages."""

    @staticmethod
    def _get_field_filter_fields():
        """Extract field names from all FieldFilter() calls."""
        from google.cloud.firestore_v1.base_query import FieldFilter

        fields = []
        for call in FieldFilter.call_args_list:
            if call.args:
                fields.append(call.args[0])
        return fields

    def test_get_messages_session_id_ignores_app_id(self):
        """When both app_id and chat_session_id are provided, only session filter is applied."""
        from google.cloud.firestore_v1.base_query import FieldFilter

        FieldFilter.reset_mock()

        mock_col = MagicMock()
        mock_query = MagicMock()
        mock_col.where.return_value = mock_query
        mock_query.order_by.return_value = mock_query
        mock_query.limit.return_value = mock_query
        mock_query.offset.return_value = mock_query
        mock_query.stream.return_value = []

        with patch.object(chat_db, 'db') as patched_db:
            patched_db.collection.return_value.document.return_value.collection.return_value = mock_col
            chat_db.get_messages('uid', app_id='some-app', chat_session_id='sess-123')

        fields = self._get_field_filter_fields()
        assert 'chat_session_id' in fields, f"Expected chat_session_id filter, got: {fields}"
        assert 'plugin_id' not in fields, f"plugin_id should NOT be filtered when session_id present: {fields}"

    def test_delete_messages_session_id_ignores_app_id(self):
        """When both app_id and session_id are provided, only session filter is applied."""
        from google.cloud.firestore_v1.base_query import FieldFilter

        FieldFilter.reset_mock()

        mock_col = MagicMock()
        mock_query = MagicMock()
        mock_col.where.return_value = mock_query
        mock_query.limit.return_value = mock_query
        mock_query.stream.return_value = []

        with patch.object(chat_db, 'db') as patched_db:
            patched_db.collection.return_value.document.return_value.collection.return_value = mock_col
            chat_db.delete_messages('uid', app_id='some-app', session_id='sess-123')

        fields = self._get_field_filter_fields()
        assert 'chat_session_id' in fields, f"Expected chat_session_id filter, got: {fields}"
        assert 'plugin_id' not in fields, f"plugin_id should NOT be filtered when session_id present: {fields}"


# ============================================================================
# TESTER-REQUESTED: LLM dual-write full payload parity
# ============================================================================


class TestLlmDualWritePayloadParity:
    """Verify all fields are written to both primary and per-account buckets."""

    def test_all_fields_written_to_both_buckets(self):
        """record_llm_usage_bucket writes all fields to both desktop_chat and desktop_chat_omi in single set()."""
        mock_ref = MagicMock()
        with patch.object(llm_usage_db, 'db') as patched_db:
            patched_db.collection.return_value.document.return_value.collection.return_value.document.return_value = (
                mock_ref
            )
            llm_usage_db.record_llm_usage_bucket(
                uid='uid',
                input_tokens=100,
                output_tokens=50,
                cache_read_tokens=20,
                cache_write_tokens=10,
                total_tokens=180,
                cost_usd=0.05,
                bucket='desktop_chat',
                account='omi',
            )

        # Single set(merge=True) call containing both bucket prefixes
        mock_ref.set.assert_called_once()
        data = mock_ref.set.call_args[0][0]

        # Check all fields for primary bucket
        expected_fields = [
            'input_tokens',
            'output_tokens',
            'cache_read_tokens',
            'cache_write_tokens',
            'total_tokens',
            'cost_usd',
            'call_count',
        ]
        for field in expected_fields:
            assert field in data['desktop_chat'], f"Missing desktop_chat.{field}"
            assert field in data['desktop_chat_omi'], f"Missing desktop_chat_omi.{field}"

        # Verify shared metadata fields
        assert 'date' in data
        assert 'last_updated' in data


# ============================================================================
# Chat AI endpoint tests (migrated from Rust)
# ============================================================================


class TestInitialMessageEndpoint:
    """Test v2/chat/initial-message endpoint wire format."""

    def test_returns_message_and_message_id(self):
        from routers.chat_sessions import create_initial_message, InitialMessageRequest

        mock_msg = MagicMock()
        mock_msg.text = 'Hello! How can I help?'
        mock_msg.id = 'msg-123'

        with patch('routers.chat_sessions.initial_message_util', return_value=mock_msg):
            result = create_initial_message(InitialMessageRequest(session_id='s1', app_id='app1'), uid='u1')

        assert result == {'message': 'Hello! How can I help?', 'message_id': 'msg-123'}

    def test_app_id_defaults_to_none(self):
        from routers.chat_sessions import create_initial_message, InitialMessageRequest

        mock_msg = MagicMock()
        mock_msg.text = 'Hi'
        mock_msg.id = 'msg-456'
        mock_util = MagicMock(return_value=mock_msg)

        with patch('routers.chat_sessions.initial_message_util', mock_util):
            create_initial_message(InitialMessageRequest(session_id='s1'), uid='u1')
            mock_util.assert_called_once_with('u1', None, chat_session_id='s1')

    def test_session_id_passed_to_util(self):
        from routers.chat_sessions import create_initial_message, InitialMessageRequest

        mock_msg = MagicMock()
        mock_msg.text = 'Hi'
        mock_msg.id = 'msg-789'
        mock_util = MagicMock(return_value=mock_msg)

        with patch('routers.chat_sessions.initial_message_util', mock_util):
            create_initial_message(InitialMessageRequest(session_id='sess-42', app_id='myapp'), uid='u1')
            mock_util.assert_called_once_with('u1', 'myapp', chat_session_id='sess-42')


class TestGenerateTitleEndpoint:
    """Test v2/chat/generate-title endpoint."""

    @patch('database.chat.get_chat_session_by_id', return_value={'id': 's1'})
    @patch('database.chat.update_chat_session')
    def test_returns_title(self, mock_update, _mock_get_session):
        from routers.chat_sessions import generate_session_title, GenerateTitleRequest, TitleMessageInput

        mock_llm = MagicMock()
        mock_response = MagicMock()
        mock_response.content = 'Project Discussion'
        mock_llm.invoke.return_value = mock_response

        request = GenerateTitleRequest(
            session_id='s1',
            messages=[TitleMessageInput(text='hi', sender='human'), TitleMessageInput(text='hello', sender='ai')],
        )
        mock_get_llm = MagicMock(return_value=mock_llm)
        with patch('routers.chat_sessions.get_llm', mock_get_llm):
            result = generate_session_title(request, uid='u1')

        assert result == {'title': 'Project Discussion'}
        mock_get_llm.assert_called_once_with('session_titles')
        mock_update.assert_called_once_with('u1', 's1', title='Project Discussion')

    @patch('database.chat.get_chat_session_by_id', return_value={'id': 's1'})
    @patch('database.chat.update_chat_session')
    def test_empty_response_defaults_to_new_chat(self, mock_update, _mock_get_session):
        from routers.chat_sessions import generate_session_title, GenerateTitleRequest, TitleMessageInput

        mock_llm = MagicMock()
        mock_response = MagicMock()
        mock_response.content = '  '
        mock_llm.invoke.return_value = mock_response

        request = GenerateTitleRequest(
            session_id='s1',
            messages=[TitleMessageInput(text='hi', sender='human')],
        )
        mock_get_llm = MagicMock(return_value=mock_llm)
        with patch('routers.chat_sessions.get_llm', mock_get_llm):
            result = generate_session_title(request, uid='u1')

        assert result == {'title': 'New Chat'}
        mock_get_llm.assert_called_once_with('session_titles')


class TestChatMessageCount:
    """Test v1/users/stats/chat-messages endpoint."""

    @patch('database.chat.get_message_count')
    def test_returns_count(self, mock_count):
        from routers.chat_sessions import get_chat_message_count

        mock_count.return_value = 42
        result = get_chat_message_count(uid='u1')

        assert result == {'count': 42}
        mock_count.assert_called_once_with('u1')
