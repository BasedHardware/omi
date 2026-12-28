"""Shared stubbing harness for chat router/util unit tests.

Both ``test_chat_quota_counting_router`` and ``test_chat_stream_error_fallback``
load the real ``routers.chat`` (and, for the fallback suite, the real
``utils.chat``) with every heavy dependency stubbed. The stub-installation trio
and the large common block of module stubs are identical between the two suites;
they live here so each suite only layers its scenario-specific mocks on top.

Test isolation: all ``sys.modules`` mutation happens inside functions called by a
per-test fixture that snapshots ``sys.modules`` first and restores it in a
``finally`` via :func:`cleanup`. Nothing here mutates ``sys.modules`` at module
scope.
"""

import asyncio
import importlib.util
import os
import shutil
import sys
from collections import namedtuple
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

BACKEND_DIR = Path(__file__).resolve().parents[2]

os.environ.setdefault(
    "ENCRYPTION_SECRET",
    "omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv",
)


def install_package(name: str, path: Path) -> ModuleType:
    module = ModuleType(name)
    module.__path__ = [str(path)]
    sys.modules[name] = module
    return module


def install_module(name: str, module=None, *, default_factory=None):
    if module is None:
        module = default_factory(name) if default_factory is not None else MagicMock()
    sys.modules[name] = module
    if '.' in name:
        parent_name, attr_name = name.rsplit('.', 1)
        parent = sys.modules.get(parent_name)
        if parent is not None:
            setattr(parent, attr_name, module)
    return module


def load_real_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    if '.' in name:
        parent_name, attr_name = name.rsplit('.', 1)
        parent = sys.modules.get(parent_name)
        if parent is not None:
            setattr(parent, attr_name, module)
    spec.loader.exec_module(module)
    return module


_REAL_MODULES = {}
# Real modules that also survive cleanup(); see cleanup().
_PROCESS_MODULES = (
    'utils.observability.firestore_request_reads',
    'utils.observability.stt_cap_dispatch',
    'utils.sync.upload_response_attribution',
    'utils.stt.parakeet_request_metrics',
    'utils.stt.server_text',
    'utils.stt.server_text_send',
    'utils.stt.vendor_guard',
    'utils.batch_pipeline.vendor_admission',
)


def _real_module_once(qualified: str, path: Path, marker: str):
    """Load ``path`` as ``qualified`` once per process and serve it under the stub packages.

    Some real submodules register Prometheus series at import (reasons: omi_reason_total; the
    speaker_evidence_erasure counters that utils.metrics imports; the SCA-3376 sync upload
    answer counters), and cleanup() drops harness-loaded modules, so a re-exec would duplicate
    the series. ``marker`` is an attribute only the real module defines, so a stub left in
    sys.modules is not reused.
    """
    loaded = sys.modules.get(qualified)
    if loaded is not None and hasattr(loaded, marker):
        _REAL_MODULES[qualified] = loaded
    module = _REAL_MODULES.get(qualified)
    if module is None:
        spec = importlib.util.spec_from_file_location(qualified, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[qualified] = module
        spec.loader.exec_module(module)
        _REAL_MODULES[qualified] = module
    sys.modules[qualified] = module
    return module


def _real_observability_module(name: str, marker: str):
    """Serve the real utils/observability/<name>.py (once per process) under the stub package."""
    return _real_module_once(
        f'utils.observability.{name}', BACKEND_DIR / 'utils' / 'observability' / f'{name}.py', marker
    )


def _real_reasons_module():
    return _real_observability_module('reasons', 'LiveSttReason')


def cleanup(saved):
    for name in [k for k in sys.modules if k not in saved]:
        del sys.modules[name]
    for name, module in saved.items():
        if module is None:
            # The module was never imported before this suite stubbed it.
            # Writing None back into sys.modules poisons every later import of
            # that package for the rest of the shard process ( ImportModuleError
            # "No module named 'database.read_boundary'" in unrelated files).
            sys.modules.pop(name, None)
        else:
            sys.modules[name] = module
    # A real module the rest of the process imports normally (outside these stubs) stays
    # loaded: dropping it would make the next plain import re-register its Prometheus series.
    for name in _PROCESS_MODULES:
        if name in _REAL_MODULES and sys.modules.get(name) is None:
            sys.modules[name] = _REAL_MODULES[name]


def wire_common_stubs(install) -> SimpleNamespace:
    """Install the module stubs shared verbatim by both chat test suites.

    ``install`` is the caller's bound installer (it carries that suite's default
    module factory, so bare ``database.*`` stubs stay ``MagicMock`` or
    ``ModuleType`` exactly as each suite had them). ``utils.*`` stubs are forced
    to ``ModuleType`` because both suites installed them that way. Returns the
    handles a suite layers extra attributes onto.
    """
    sys.modules.pop('utils.chat_turn', None)
    # Rebind the Lead Agent hand-off to this harness's database and executor stubs.
    sys.modules.pop('utils.voice_inbox', None)
    sys.modules.pop('utils.agent_handoff', None)
    # Rebind the session resolver to this harness's database.chat stub.
    sys.modules.pop('utils.chat_session_target', None)
    # These suites exercise chat responses, not the real billing observer.
    allowance = install('utils.stt.allowance_session', ModuleType('utils.stt.allowance_session'))
    allowance.operation = lambda *a, **kw: lambda endpoint: endpoint
    allowance.current = SimpleNamespace(get=lambda: None)
    # Keep the stub off the real messaging package shared with later tests.
    install_package('utils.messaging', BACKEND_DIR / 'utils' / 'messaging')
    install('utils.messaging.app_awareness', ModuleType('utils.messaging.app_awareness'))
    load_real_module('models.chat', BACKEND_DIR / 'models' / 'chat.py')

    deletion_marker = install('database.account_deletion_marker')
    deletion_marker.account_deletion_blocks_user_work = MagicMock(return_value=False)

    # The real module pulls firestore_v1 protos into suites that stub it.
    legal_holds = install('database.legal_holds')
    legal_holds.LegalHoldActive = type('LegalHoldActive', (RuntimeError,), {})
    notification_db = install('database.notifications')
    notification_db.get_user_time_zone = MagicMock(return_value=None)
    notification_db.set_user_time_zone = MagicMock()
    notification_db.sync_user_time_zone_from_client = MagicMock(
        side_effect=lambda _uid, request_tz: request_tz or 'UTC'
    )

    chat_db = install('database.chat')
    chat_db.get_chat_session = MagicMock(return_value=None)
    chat_db.get_messages = MagicMock(return_value=[])
    chat_db.get_cache_aligned_messages = MagicMock(return_value=[])
    chat_db.add_message = MagicMock(
        side_effect=lambda uid, message_data, *, voice_upload=False, document_id=None: message_data
    )
    chat_db.add_message_to_chat_session = MagicMock()
    install('database.conversations')
    install('database.live_language_profile').get_live_language_sessions = MagicMock(return_value=[])
    apps_db = install('database.apps')
    apps_db.record_app_usage = MagicMock()
    llm_usage_db = install('database.llm_usage')
    llm_usage_db.record_chat_quota_question = MagicMock(return_value=True)
    users_db = install('database.users')
    users_db.set_chat_message_rating_score = MagicMock()
    # The feedback ledger reaches Firestore for real. Importing it inside a
    # process that has stubbed google.cloud.firestore_v1 makes protobuf reject
    # the duplicate descriptor registration, so stub it like its siblings.
    feedback_utils = install('utils.feedback', ModuleType('utils.feedback'))
    feedback_utils.record_chat_message_feedback = MagicMock()
    # product_metrics reaches Firestore through its account-cutover/journeys
    # import chain. Importing it inside a process that has stubbed
    # google.cloud.firestore_v1 makes protobuf reject the duplicate descriptor
    # registration (document.proto), so stub it like utils.feedback above.
    product_metrics = install('utils.product_metrics', ModuleType('utils.product_metrics'))
    product_metrics.extract_app_build = MagicMock(return_value='unknown')
    product_metrics.release_build_band = MagicMock(return_value='unknown')
    product_metrics.record_product_event = MagicMock()
    install('database.voice_chat_wake').publish_voice_message = AsyncMock()
    # utils.voice_inbox (the Lead Agent hand-off) reads and writes Firestore through these.
    install('database.lead_agent').stored_lead_agent_id = MagicMock(return_value=None)
    install('database.button_agents')
    install('database.voice_inbox').DeliveryState = namedtuple('DeliveryState', ['status', 'error'])
    redis_db = install('database.redis_db')
    redis_db.try_acquire_goal_extraction_lock = MagicMock(return_value=False)
    redis_db.check_rate_limit = MagicMock(return_value=(True, 99, 0))
    redis_db.store_chat_share = MagicMock()
    redis_db.get_chat_share = MagicMock(return_value=None)
    redis_db.r = MagicMock()

    executors = install('utils.executors', ModuleType('utils.executors'))
    executors.get_executor_metrics = MagicMock(return_value=[])
    executors.critical_executor = MagicMock()
    executors.db_executor = MagicMock()
    executors.llm_executor = MagicMock()
    executors.storage_executor = MagicMock()
    executors.sync_executor = MagicMock()
    executors.submit_with_context = MagicMock()
    executors.start_background_task = lambda work, **_kwargs: asyncio.ensure_future(work)

    async def run_blocking_side_effect(_executor, fn, *args, **kwargs):
        return fn(*args, **kwargs)

    executors.run_blocking = AsyncMock(side_effect=run_blocking_side_effect)

    utils_apps = install('utils.apps', ModuleType('utils.apps'))
    utils_apps.get_available_app_by_id = MagicMock(return_value=None)
    helpers = install('utils.conversation_helpers', ModuleType('utils.conversation_helpers'))
    helpers.extract_memory_ids = MagicMock(return_value=[])
    goals = install('utils.llm.goals', ModuleType('utils.llm.goals'))
    goals.extract_and_update_goal_progress = MagicMock()
    # routers.chat resolves the chat-agent provider through the gateway route
    # pin (a6988be309); stub it so these suites stay off the real LLM package.
    gateway_client = install('utils.llm.gateway_client', ModuleType('utils.llm.gateway_client'))
    gateway_client.CHAT_AGENT_ROUTE_DIRECT = 'direct'
    gateway_client.CHAT_AGENT_ROUTE_GATEWAY = 'gateway'
    gateway_client.get_chat_agent_route = MagicMock(return_value='direct')
    gateway_client.GatewayDirectModelSurfaceBlocked = type('GatewayDirectModelSurfaceBlocked', (Exception,), {})
    # chat_file's gateway-mode helpers; the upload suite loads the real chat_file,
    # so the imports must resolve even though these tests never call them.
    gateway_client.should_route_features_through_gateway = MagicMock(return_value=False)
    gateway_client.file_chat_auto_lane_id = MagicMock(return_value='omi:auto:file-chat-vision')
    gateway_client.file_chat_feature_header = MagicMock(return_value={})
    gateway_client.get_file_chat_gateway_async_client = MagicMock()
    gateway_client.get_file_chat_gateway_sync_client = MagicMock()
    gateway_client.is_gateway_model_not_found = MagicMock(return_value=False)
    # chat_file imports LUNA_MODEL from model_config, which imports this name.
    gateway_client.is_auto_lane_id = MagicMock(return_value=False)
    users = install('utils.users', ModuleType('utils.users'))
    users.get_user_display_name = MagicMock(return_value='Test User')
    sanitizer = install('utils.log_sanitizer', ModuleType('utils.log_sanitizer'))
    sanitizer.sanitize_pii = lambda value: value
    observability = install('utils.observability', ModuleType('utils.observability'))
    observability.submit_langsmith_feedback = MagicMock()
    # routers.chat imports utils.observability.fallback as a submodule; keep it
    # stubbed here so suites that only load the router do not require the real package.
    fallback_observability = install('utils.observability.fallback', ModuleType('utils.observability.fallback'))
    fallback_observability.record_fallback = MagicMock()
    observability.record_fallback = fallback_observability.record_fallback
    # routers.chat -> utils.stt.provider_resilience -> utils.stt.live_reason imports the pure reason
    # enums from utils.observability.reasons; serve the real module (reused if already loaded,
    # since it registers a Prometheus counter) under the stub package.
    reasons = _real_reasons_module()
    sys.modules['utils.observability.reasons'] = reasons
    observability.reasons = reasons
    # routers.chat -> utils.stt.provider_resilience -> utils.metrics imports the
    # speaker_evidence_erasure counters from utils.observability; the bare stub package has
    # no __path__, so serve the real module (once per process) the same way.
    evidence_erasure = _real_observability_module('speaker_evidence_erasure', 'SWEEP_STARTED')
    sys.modules['utils.observability.speaker_evidence_erasure'] = evidence_erasure
    observability.speaker_evidence_erasure = evidence_erasure
    # routers.chat -> utils.stt.server_text shares the dispatch counters.
    cap_dispatch = _real_observability_module('stt_cap_dispatch', 'DispatchReason')
    sys.modules['utils.observability.stt_cap_dispatch'] = cap_dispatch
    observability.stt_cap_dispatch = cap_dispatch
    # Keep both owner checks with their process-wide Prometheus counters across chat fixtures.
    _real_module_once('utils.stt.server_text', BACKEND_DIR / 'utils' / 'stt' / 'server_text.py', 'READS')
    _real_module_once('utils.stt.server_text_send', BACKEND_DIR / 'utils' / 'stt' / 'server_text_send.py', 'REFUSED')
    # utils.chat stops a question's sound with these two, which own vendor gauges.
    _real_module_once('utils.stt.vendor_guard', BACKEND_DIR / 'utils' / 'stt' / 'vendor_guard.py', 'BREAKER_OPEN_GAUGE')
    _real_module_once(
        'utils.batch_pipeline.vendor_admission',
        BACKEND_DIR / 'utils' / 'batch_pipeline' / 'vendor_admission.py',
        'StopSending',
    )
    # utils.metrics also installs the logged exception-event counter (SCA-7910).
    exception_events = _real_observability_module('exception_events', 'EXCEPTION_EVENTS')
    sys.modules['utils.observability.exception_events'] = exception_events
    observability.exception_events = exception_events
    # routers.chat -> routers.chat_video -> utils.multipart -> utils.sync.upload_response_attribution
    # imports the request read trace from utils.observability and registers the SCA-3376
    # omi_sync_upload_* counters at import; serve both real modules once per process.
    request_reads = _real_observability_module('firestore_request_reads', 'RequestReadTrace')
    observability.firestore_request_reads = request_reads
    _real_module_once(
        'utils.sync.upload_response_attribution',
        BACKEND_DIR / 'utils' / 'sync' / 'upload_response_attribution.py',
        'RESPONSES',
    )
    # utils.multipart also imports upload_retry_mark, which registers its own counter and binds the
    # product_metrics stub, so a double replaces it. These suites never upload a sync file.
    retry_mark = install('utils.sync.upload_retry_mark', ModuleType('utils.sync.upload_retry_mark'))
    retry_mark.settle = lambda answer, headers, names: answer

    # The real utils.chat imports the parakeet request histogram, which registers at import.
    _real_module_once(
        'utils.stt.parakeet_request_metrics',
        BACKEND_DIR / 'utils' / 'stt' / 'parakeet_request_metrics.py',
        'parakeet_caller',
    )

    journey_observability = install('utils.observability.journeys', ModuleType('utils.observability.journeys'))

    class JourneyAttempt:
        """Spy double: records every attempt and its finish() outcomes per suite run."""

        instances = []

        def __init__(self, journey):
            self.journey = journey
            self.finished = False
            self.outcomes = []
            self.__class__.instances.append(self)

        def finish(self, outcome, *, failure_reason=None, error_type=None):
            if self.finished:
                return
            self.finished = True
            self.outcomes.append(outcome)
            self.failure_reasons = [*getattr(self, 'failure_reasons', []), failure_reason]

    class ClientJourneyAttempt:
        """Stream-aware spy for the client-segmented journey wired by the router."""

        instances = []

        def __init__(self, journey, client_kind, app_build='unknown'):
            self.journey = journey
            self.client_kind = client_kind
            self.app_build = app_build
            self.finished = False
            self.outcome = None
            self.issue_class = None
            self.__class__.instances.append(self)

        def finish(self, outcome, *, issue_class=None):
            if self.finished:
                return
            self.finished = True
            self.outcome = outcome
            self.issue_class = issue_class

        def observe_stream(
            self,
            source,
            *,
            success_when,
            failure_when,
            failure_class='provider_error',
            missing_success_class='empty_answer',
        ):
            async def observed():
                success_observed = False
                async for item in source:
                    if not self.finished:
                        if failure_when(item):
                            self.finish('failure', issue_class=failure_class)
                        elif success_when(item):
                            success_observed = True
                    yield item
                if not self.finished:
                    if success_observed:
                        self.finish('success')
                    else:
                        self.finish('failure', issue_class=missing_success_class)

            return observed()

    journey_observability.JourneyAttempt = JourneyAttempt
    journey_observability.ClientJourneyAttempt = ClientJourneyAttempt
    transcription_observability = install(
        'utils.observability.transcription', ModuleType('utils.observability.transcription')
    )
    transcription_observability.TranscriptionAttempt = MagicMock

    fallback_observability = install('utils.observability.fallback', ModuleType('utils.observability.fallback'))
    fallback_observability.record_fallback = MagicMock()

    rate_limit = install('utils.rate_limit_config', ModuleType('utils.rate_limit_config'))
    rate_limit.get_effective_limit = MagicMock(return_value=(100, 60))
    rate_limit.RATE_LIMIT_SHADOW = False
    subscription = install('utils.subscription', ModuleType('utils.subscription'))
    subscription.enforce_chat_quota = MagicMock()

    auth = install('utils.other.endpoints', ModuleType('utils.other.endpoints'))

    def get_current_user_uid():
        return 'test-uid'

    def with_rate_limit(func, _policy):
        return func

    auth.get_current_user_uid = get_current_user_uid
    auth.get_current_user_uid_ws_listen = get_current_user_uid
    auth.with_rate_limit = with_rate_limit
    # routers.chat's import chain reaches modules decorated with @timeit.
    auth.timeit = lambda f: f
    storage = install('utils.other.storage', ModuleType('utils.other.storage'))
    storage.get_syncing_file_temporal_signed_url = MagicMock(return_value='https://example.test/audio.wav')
    storage.get_syncing_file_temporal_signed_url_with_receipt = MagicMock(
        return_value=('https://example.test/audio.wav', 'receipt')
    )
    storage.schedule_syncing_temporal_file_deletion = MagicMock()
    chat_file_thumbnails = install('utils.other.chat_file_thumbnails', ModuleType('utils.other.chat_file_thumbnails'))
    chat_file_thumbnails.sign_chat_file_dict = MagicMock(side_effect=lambda _uid, item: item)
    chat_file_thumbnails.sign_message_chat_thumbnails = MagicMock(side_effect=lambda _uid, messages: messages)
    chat_file = install('utils.other.chat_file', ModuleType('utils.other.chat_file'))
    chat_file.FileChatTool = MagicMock()
    chat_file.delete_session_files = MagicMock()
    # routers.chat imports this name; these suites never exercise the file branch (their
    # file_ids are empty), so a stub that returns nothing keeps the module importable.
    chat_file.safe_file_chats = MagicMock(return_value=[])
    chat_file.stored_file_row = MagicMock()
    # routers.chat imports this name; the stub must carry it or the module fails to load. A local
    # subclass keeps the real module (PIL, openai, database) out of these suites' import graph.
    chat_file.UnsupportedChatFileError = type('UnsupportedChatFileError', (Exception,), {})

    sync_files = install('utils.sync.files', ModuleType('utils.sync.files'))
    sync_files.retrieve_file_paths = MagicMock(return_value=[])
    sync_files.decode_files_to_wav = MagicMock(return_value=[])
    stt_streaming = install('utils.stt.streaming', ModuleType('utils.stt.streaming'))
    stt_streaming.process_audio_dg = MagicMock()
    stt_streaming.get_stt_service_for_language = MagicMock()
    stt_streaming.STTService = MagicMock()
    stt_streaming.connect_stt_socket_with_fallback = MagicMock()
    stt_streaming.drain_stt_socket = AsyncMock()
    stt_streaming.process_audio_modulate = MagicMock()
    stt_streaming.process_audio_parakeet = MagicMock()
    # These chat suites do not exercise prerecorded STT. Loading the real module
    # would import NumPy after a suite restores sys.modules between cases, which
    # native extension modules cannot safely do in one process.
    prerecorded = install('utils.stt.pre_recorded', ModuleType('utils.stt.pre_recorded'))
    prerecorded.PrerecordedSTTConfigurationError = type('PrerecordedSTTConfigurationError', (Exception,), {})
    prerecorded.get_prerecorded_service = MagicMock(return_value=('parakeet', 'en', 'parakeet'))

    usage_tracker = install('utils.llm.usage_tracker', ModuleType('utils.llm.usage_tracker'))
    usage_tracker.set_usage_context = MagicMock(return_value='usage-token')
    usage_tracker.reset_usage_context = MagicMock()
    usage_tracker.get_current_context = MagicMock(return_value=None)
    usage_tracker.track_usage = MagicMock()

    class Features:
        CHAT = 'chat'

    usage_tracker.Features = Features

    limiter = install('utils.voice_duration_limiter', ModuleType('utils.voice_duration_limiter'))
    limiter.MAX_SESSION_DURATION_S = 120
    limiter.compute_pcm_duration_ms = MagicMock(return_value=1000)
    limiter.read_wav_duration_ms = MagicMock(return_value=1000)
    limiter.try_consume_budget = MagicMock(return_value=(True, 1000, 7199000))
    limiter.check_budget = MagicMock(return_value=(True, 0, 7200000))
    limiter.try_reserve_session_budget = MagicMock(return_value=(True, 120000, 120000, 7080000))
    limiter.settle_reserved_duration = MagicMock()
    limiter.MAX_SESSION_DURATION_S = 120

    multipart = install('multipart', ModuleType('multipart'))
    multipart.__version__ = '0.0.20'
    multipart_sub = install('multipart.multipart', ModuleType('multipart.multipart'))
    multipart_sub.shutil = shutil

    return SimpleNamespace(
        chat_db=chat_db,
        llm_usage_db=llm_usage_db,
        apps_db=apps_db,
        usage_tracker=usage_tracker,
        auth=auth,
    )
