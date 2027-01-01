"""
Unit tests for usage tracking context in conversation processing.

Verifies that sub-feature tracking is applied per LLM call (no umbrella tracking)
and that each sub-feature gets the correct Features constant.

The module under test (``utils.conversations.process_conversation``) and its dependency
``utils.llm.usage_tracker`` pull in the ``database.*`` / ``firebase`` / ``langchain`` chains
which construct clients at import time. To keep these tests hermetic in a single pytest
process, both modules are loaded fresh inside a module-scoped fixture via the sanctioned
``stub_modules`` + ``load_module_fresh`` seam (see ``backend/docs/test_isolation.md`` and
``testing/import_isolation.py``), against stubbed heavy dependencies. Everything loaded
inside the ``with`` block is evicted on teardown so no stub-fed module leaks to other files.
"""

import sys
import re
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import MagicMock, patch

from fastapi import HTTPException
import httpx
import openai
import pytest

from llm_gateway.gateway.errors import GatewayCredentialFailureError, GatewayProviderFailureError
from llm_gateway.gateway.schemas import FailureClass
from models.conversation import Conversation, CreateConversation
from models.conversation_enums import ConversationProcessingState, ConversationSource, ConversationStatus
from models.structured import Structured
from models.transcript_segment import TranscriptSegment
from database import _client as firestore_client
from tests.support.isolated_prometheus import isolated_prometheus
from testing.import_isolation import AutoMockModule, load_module_fresh, stub_modules

BACKEND_DIR = Path(__file__).resolve().parent.parent.parent

# Populated by the autouse ``_load_modules`` fixture before any test runs.
usage_tracker = None
process_conversation = None
llm_conv = None


def _build_fakes() -> dict[str, ModuleType]:
    """Build the stub-module mapping reproducing the original module-scope stubs.

    ``database.*`` is stubbed to avoid the firebase/firestore client construction at import;
    ``langchain_core`` is stubbed minimally (only what ``usage_tracker`` needs); the heavy
    ``utils.llm.*`` / ``utils.conversations.*`` / ``utils.memory.*`` dependencies are stubbed
    because they are not exercised by the tracking-context logic under test. ``models.*`` and
    ``fastapi`` stay real (they are import-pure Pydantic schemas / the framework).
    """
    fakes: dict[str, ModuleType] = {}

    def add(name: str, mod: ModuleType) -> ModuleType:
        fakes[name] = mod
        return mod

    # --- database package + submodules -------------------------------------
    refresh = ModuleType('utils.conversations.action_item_refresh')
    refresh.preserve = lambda *a, **k: False
    refresh.count_left_alone = lambda *a, **k: None
    refresh.drop_known = lambda *a, **k: None
    add('utils.conversations.action_item_refresh', refresh)

    vector_db = add("database.vector_db", AutoMockModule("database.vector_db"))
    for attr in [
        "find_similar_memories",
        "delete_memory_vector",
        "upsert_vector2",
        "update_vector_metadata",
        "upsert_action_item_vectors_batch",
        "delete_action_item_vectors_batch",
        "find_similar_action_items",
        "upsert_transcript_chunk_vectors",
        "upsert_memory_vectors_batch",
        "delete_memory_vectors_batch",
        "query_vectors",
    ]:
        setattr(vector_db, attr, MagicMock())

    apps = add("database.apps", AutoMockModule("database.apps"))
    for attr in ["record_app_usage", "get_omi_personas_by_uid_db", "get_app_by_id_db"]:
        setattr(apps, attr, MagicMock())

    llm_usage = ModuleType("database.llm_usage")
    llm_usage.record_llm_usage = MagicMock()
    add("database.llm_usage", llm_usage)

    users = add("database.users", AutoMockModule("database.users"))
    users.get_user_language_preference = MagicMock(return_value=None)
    users.get_people_by_ids = MagicMock(return_value=None)
    users.get_data_protection_level = MagicMock(return_value="enhanced")
    screen_activity = add("database.screen_activity", AutoMockModule("database.screen_activity"))
    screen_activity.get_screen_activity = MagicMock(return_value=[])

    auth = add("database.auth", AutoMockModule("database.auth"))
    auth.get_user_name = MagicMock(return_value="Test User")
    auth.get_current_user_uid = MagicMock()
    auth.with_rate_limit = MagicMock(side_effect=lambda fn, *a, **k: fn)

    entities = ModuleType("database.entities")
    entities.USER_ENTITY_ID = "entity:user"
    entities.person_entity_id = MagicMock(side_effect=lambda pid: f"entity:person:{pid}")
    add("database.entities", entities)

    memories = add("database.memories", AutoMockModule("database.memories"))
    memories.save_memories = MagicMock()
    memories.get_memories = MagicMock(return_value=[])
    memories.get_memory = MagicMock(return_value=None)
    memories.set_memory_kg_extracted = MagicMock()

    for name in [
        "database.redis_db",
        "database.conversations",
        "database.notifications",
        "database.trends",
        "database.action_items",
        "database.folders",
        "database.calendar_meetings",
        "database.short_term_memories",
        "database.review_queue",
    ]:
        add(name, AutoMockModule(name))

    task_intelligence = ModuleType("utils.task_intelligence")
    # Keep pure policy modules importable while persistence adapters stay stubbed.
    task_intelligence.__path__ = [str(BACKEND_DIR / 'utils' / 'task_intelligence')]  # type: ignore[attr-defined]
    add("utils.task_intelligence", task_intelligence)
    conversation_capture = AutoMockModule("utils.task_intelligence.conversation_capture")
    conversation_capture.capture_enabled = MagicMock(return_value=False)
    conversation_capture.process_conversation_before_legacy = MagicMock(return_value=False)
    conversation_capture.canonical_conversation_fields = MagicMock(return_value={})
    conversation_capture.legacy_document_ids = MagicMock(return_value=None)
    conversation_capture.reconcile_after_legacy = MagicMock()
    add("utils.task_intelligence.conversation_capture", conversation_capture)
    task_intelligence.conversation_capture = conversation_capture
    workstream_association = AutoMockModule("utils.task_intelligence.workstream_association")
    workstream_association.associate_canonical_evidence = MagicMock()
    add("utils.task_intelligence.workstream_association", workstream_association)

    # Speaker providers/custody are outside this usage/persistence fixture.
    # Stub the processing boundary, including its on_persist keyword, rather
    # than importing diarization against the deliberately fake Firebase SDK.
    speakers = AutoMockModule("utils.conversations.processing_speakers")
    speakers.resolve_speakers_for_processing = MagicMock(return_value=False)
    add("utils.conversations.processing_speakers", speakers)

    # --- firebase / pinecone / typesense / anthropic / stripe --------------
    firebase_admin = ModuleType("firebase_admin")
    firebase_admin.auth = MagicMock()
    add("firebase_admin", firebase_admin)

    pinecone = ModuleType("pinecone")
    pinecone.Pinecone = MagicMock()
    add("pinecone", pinecone)

    typesense = ModuleType("typesense")
    typesense.Client = MagicMock()
    add("typesense", typesense)

    add("anthropic", ModuleType("anthropic"))

    stripe = ModuleType("stripe")
    add("stripe", stripe)

    # --- langchain_core (minimal: only what usage_tracker imports) ---------
    langchain_core = ModuleType("langchain_core")
    langchain_core.__path__ = []  # type: ignore[attr-defined]
    callbacks = ModuleType("langchain_core.callbacks")
    callbacks.BaseCallbackHandler = object
    outputs = ModuleType("langchain_core.outputs")
    outputs.LLMResult = object
    langchain_core.callbacks = callbacks
    langchain_core.outputs = outputs
    langchain_core.output_parsers = ModuleType("langchain_core.output_parsers")
    langchain_core.output_parsers.PydanticOutputParser = MagicMock()
    langchain_core.prompts = ModuleType("langchain_core.prompts")
    langchain_core.prompts.ChatPromptTemplate = MagicMock()
    langchain_core.runnables = ModuleType("langchain_core.runnables")
    langchain_core.runnables.RunnableConfig = dict
    add("langchain_core", langchain_core)
    add("langchain_core.callbacks", callbacks)
    add("langchain_core.outputs", outputs)
    add("langchain_core.output_parsers", langchain_core.output_parsers)
    add("langchain_core.prompts", langchain_core.prompts)
    add("langchain_core.runnables", langchain_core.runnables)

    langchain = ModuleType("langchain")
    langchain.__path__ = []  # type: ignore[attr-defined]
    langchain_prompts = ModuleType("langchain.prompts")
    langchain_prompts.PromptTemplate = MagicMock()
    langchain_prompts.ChatPromptTemplate = MagicMock()
    langchain.prompts = langchain_prompts
    add("langchain", langchain)
    add("langchain.prompts", langchain_prompts)

    # --- utils package + submodules ----------------------------------------
    utils_pkg = ModuleType("utils")
    utils_pkg.__path__ = [str(BACKEND_DIR / "utils")]  # type: ignore[attr-defined]
    add("utils", utils_pkg)

    utils_llm_pkg = ModuleType("utils.llm")
    utils_llm_pkg.__path__ = [str(BACKEND_DIR / "utils" / "llm")]  # type: ignore[attr-defined]
    add("utils.llm", utils_llm_pkg)

    utils_conv_pkg = ModuleType("utils.conversations")
    utils_conv_pkg.__path__ = [str(BACKEND_DIR / "utils" / "conversations")]  # type: ignore[attr-defined]
    add("utils.conversations", utils_conv_pkg)

    # utils.llm.conversation_processing — stub with the names process_conversation imports.
    conv_proc = ModuleType("utils.llm.conversation_processing")
    for attr in [
        "get_app_result",
        "should_discard_conversation",
        "assign_conversation_to_folder",
        "get_conversation_notes",
        "conversation_notes_steps",
        "validate_structured_source_segment_ids",
    ]:
        setattr(conv_proc, attr, MagicMock())
    add("utils.llm.conversation_processing", conv_proc)
    prompt_prefix = add("utils.llm.conversation_prompt_prefix", AutoMockModule("utils.llm.conversation_prompt_prefix"))
    prompt_prefix.ConversationPromptPrefix = MagicMock
    prompt_prefix.build_conversation_prompt_prefix = MagicMock()

    utils_apps = add("utils.apps", AutoMockModule("utils.apps"))
    for attr in ["get_available_apps", "update_personas_async", "update_persona_prompt"]:
        setattr(utils_apps, attr, MagicMock())

    utils_analytics = add("utils.analytics", AutoMockModule("utils.analytics"))
    utils_analytics.record_usage = MagicMock()

    transcript_chunks = add(
        "utils.conversations.transcript_chunks", AutoMockModule("utils.conversations.transcript_chunks")
    )
    transcript_chunks.build_transcript_chunks = MagicMock(return_value=[])

    calendar_linking = add(
        "utils.conversations.calendar_linking", AutoMockModule("utils.conversations.calendar_linking")
    )
    calendar_linking.get_overlapping_calendar_event = MagicMock(return_value=None)
    calendar_linking.write_conversation_link_to_calendar_event = MagicMock()
    meeting_context = add("utils.conversations.meeting_context", AutoMockModule("utils.conversations.meeting_context"))
    meeting_context.MAX_SCREEN_CONTEXT_ROWS = 80
    meeting_context.context_from_calendar_link = MagicMock()
    meeting_context.context_from_screen_activity = MagicMock()
    meeting_context.merge_meeting_contexts = MagicMock(side_effect=lambda primary, fallback: primary or fallback)

    add("utils.conversations.factory", AutoMockModule("utils.conversations.factory"))
    lifecycle_service = add("utils.conversations.lifecycle", AutoMockModule("utils.conversations.lifecycle"))
    lifecycle_service.persist_processed_conversation = MagicMock(return_value=True)
    lifecycle_service.create_completed_conversation = MagicMock(return_value=True)
    lifecycle_service.create_processing_conversation = MagicMock(return_value=True)
    subjects = add("utils.conversations.subjects", AutoMockModule("utils.conversations.subjects"))
    subjects.infer_subject_from_segments = lambda segments: (None, None)

    subscription = add("utils.subscription", AutoMockModule("utils.subscription"))
    subscription.should_defer_desktop_processing = MagicMock(return_value=False)
    subscription.should_skip_omi_paid_postprocessing = MagicMock(return_value=False)

    executors = add("utils.executors", AutoMockModule("utils.executors"))
    executors.db_executor = MagicMock()
    executors.llm_executor = MagicMock()
    executors.postprocess_executor = MagicMock()

    class _ImmediateFuture:
        def __init__(self, fn, *args, **kwargs):
            try:
                self._result = fn(*args, **kwargs)
                self._exception = None
            except Exception as e:
                self._result = None
                self._exception = e

        def result(self):
            if self._exception:
                raise self._exception
            return self._result

    executors.submit_with_context = MagicMock(
        side_effect=lambda _executor, fn, *args, **kwargs: _ImmediateFuture(fn, *args, **kwargs)
    )

    llm_memories = add("utils.llm.memories", AutoMockModule("utils.llm.memories"))
    for attr in [
        "extract_canonical_l1_memory_candidates",
        "extract_memories_from_text",
        "new_memories_extractor",
    ]:
        setattr(llm_memories, attr, MagicMock())

    llm_external = add("utils.llm.external_integrations", AutoMockModule("utils.llm.external_integrations"))
    for attr in ["summarize_experience_text", "get_message_structure"]:
        setattr(llm_external, attr, MagicMock())

    llm_trends = add("utils.llm.trends", AutoMockModule("utils.llm.trends"))
    llm_trends.trends_extractor = MagicMock()

    llm_goals = add("utils.llm.goals", AutoMockModule("utils.llm.goals"))
    llm_goals.extract_and_update_goal_progress = MagicMock()

    llm_chat = add("utils.llm.chat", AutoMockModule("utils.llm.chat"))
    for attr in [
        "retrieve_metadata_from_text",
        "retrieve_metadata_from_message",
        "retrieve_metadata_fields_from_transcript",
    ]:
        setattr(llm_chat, attr, MagicMock())

    llm_clients = add("utils.llm.clients", AutoMockModule("utils.llm.clients"))
    llm_clients.generate_embedding = MagicMock()

    utils_notifications = add("utils.notifications", AutoMockModule("utils.notifications"))
    for attr in ["send_notification", "send_action_item_data_message"]:
        setattr(utils_notifications, attr, MagicMock())

    utils_webhooks = add("utils.webhooks", AutoMockModule("utils.webhooks"))
    utils_webhooks.conversation_created_webhook = MagicMock()

    utils_task_sync = add("utils.task_sync", AutoMockModule("utils.task_sync"))
    utils_task_sync.auto_sync_action_items_batch = MagicMock()

    utils_storage = add("utils.other.storage", AutoMockModule("utils.other.storage"))
    utils_storage.precache_conversation_audio = MagicMock()

    # utils.memory.* — the canonical memory chain is huge and not exercised by the
    # tracking-context logic under test; stub the five names process_conversation imports.
    canonical_activation = ModuleType("utils.memory.canonical_activation")
    canonical_activation.canonical_write_enabled = MagicMock(return_value=False)
    add("utils.memory.canonical_activation", canonical_activation)

    memory_service = ModuleType("utils.memory.memory_service")
    memory_service.MemoryService = MagicMock()
    add("utils.memory.memory_service", memory_service)

    class _MemorySystem:
        LEGACY = "legacy"
        CANONICAL = "canonical"

    memory_system = ModuleType("utils.memory.memory_system")
    memory_system.MemorySystem = _MemorySystem
    add("utils.memory.memory_system", memory_system)

    canonical_memory_adapter = ModuleType("utils.memory.canonical_memory_adapter")
    canonical_memory_adapter.extraction_memory_id = MagicMock()
    add("utils.memory.canonical_memory_adapter", canonical_memory_adapter)

    return fakes


@pytest.fixture(scope="module", autouse=True)
def _load_modules(request):
    """Load usage_tracker + process_conversation fresh against stubbed deps.

    Injects the loaded modules (plus the ``utils.llm.conversation_processing`` stub) as
    module-level globals so the existing test bodies and helpers resolve them unchanged.
    ``stub_modules`` restores ``sys.modules`` and evicts the freshly-exec'd modules on
    teardown, keeping the suite hermetic.
    """
    fakes = _build_fakes()
    with pytest.MonkeyPatch.context() as patch, isolated_prometheus(), stub_modules(fakes):
        client = MagicMock()
        patch.setattr(firestore_client, '_firestore_client', client)
        patch.setattr(firestore_client, '_customer_firestore_client', client)
        patch.setattr(firestore_client, '_data_plane_firestore_client', client)
        patch.setattr(firestore_client, 'run_transactional', MagicMock())
        ut = load_module_fresh(
            "utils.llm.usage_tracker",
            str(BACKEND_DIR / "utils" / "llm" / "usage_tracker.py"),
        )
        pc = load_module_fresh(
            "utils.conversations.process_conversation",
            str(BACKEND_DIR / "utils" / "conversations" / "process_conversation.py"),
        )
        conv_stub = fakes["utils.llm.conversation_processing"]
        request.module.usage_tracker = ut
        request.module.process_conversation = pc
        request.module.llm_conv = conv_stub
        yield


def test_sub_feature_constants_exist():
    """Verify all sub-feature tracking constants are defined."""
    assert hasattr(usage_tracker.Features, 'CONVERSATION_DISCARD')
    assert hasattr(usage_tracker.Features, 'CONVERSATION_STRUCTURE')
    assert hasattr(usage_tracker.Features, 'CONVERSATION_ACTION_ITEMS')
    assert hasattr(usage_tracker.Features, 'CONVERSATION_FOLDER')
    assert hasattr(usage_tracker.Features, 'CONVERSATION_APPS')
    assert hasattr(usage_tracker.Features, 'WAKE_WORD_ADJUDICATION')
    # Verify they're distinct from the umbrella
    assert usage_tracker.Features.CONVERSATION_DISCARD != usage_tracker.Features.CONVERSATION_PROCESSING
    assert usage_tracker.Features.CONVERSATION_STRUCTURE != usage_tracker.Features.CONVERSATION_PROCESSING


@pytest.mark.parametrize(
    'discarded, structured, deleted',
    [(False, True, False), (True, True, False), (False, False, False), (False, True, True)],
)
def test_fenced_completion_submits_nothing(monkeypatch, discarded, structured, deleted):
    input_conversation = MagicMock()
    input_conversation.source = "omi"
    input_conversation.get_person_ids.return_value = []

    completed_conversation = MagicMock()
    completed_conversation.discarded = discarded
    completed_conversation.deleted = deleted
    completed_conversation.structured = MagicMock() if structured else None
    completed_conversation.id = "conversation-fenced"
    completed_conversation.dict.return_value = {"id": "conversation-fenced", "status": "completed"}

    persistence = MagicMock(return_value=False)
    submit = MagicMock()
    trigger_apps = MagicMock()
    create_audio_files = MagicMock()
    rebuild_playback_list = MagicMock()
    update_conversation = MagicMock()
    observed_persistence: list[bool] = []
    monkeypatch.setattr(process_conversation, "_get_structured", lambda *args, **kwargs: (MagicMock(), discarded))
    monkeypatch.setattr(process_conversation, "_get_conversation_obj", lambda *args, **kwargs: completed_conversation)
    monkeypatch.setattr(process_conversation.lifecycle_service, "persist_processed_conversation", persistence)
    monkeypatch.setattr(process_conversation, "submit_with_context", submit)
    monkeypatch.setattr(process_conversation, "trigger_conversation_apps", trigger_apps)
    monkeypatch.setattr(process_conversation.conversations_db, "create_audio_files_from_chunks", create_audio_files)
    monkeypatch.setattr(process_conversation.conversations_db, "rebuild_playback_list", rebuild_playback_list)
    monkeypatch.setattr(process_conversation.conversations_db, "update_conversation", update_conversation)

    result = process_conversation.process_conversation(
        "uid",
        "en",
        input_conversation,
        persistence_observer=observed_persistence.append,
    )

    assert result is completed_conversation
    persistence.assert_called_once()
    submit.assert_not_called()
    trigger_apps.assert_not_called()
    create_audio_files.assert_not_called()
    rebuild_playback_list.assert_not_called()
    update_conversation.assert_not_called()
    assert observed_persistence == [False]


def test_deferred_derived_effects_emit_nothing_until_runner_invoked(monkeypatch):
    """#10468 r5: with defer_derived_effects=True, process_conversation persists
    the result and hands back the entire derived-effect bundle as a deferred
    runner, emitting zero side effects inline.  Only invoking the runner (after
    the durable finalizer has transactionally claimed ownership) emits calendar,
    usage/app, action/goal, audio, webhook, and memory work. The finalizer
    writes the vector independently behind that same claim.  A losing
    claim that never invokes the runner is a no-side-effect outcome."""
    input_conversation = MagicMock()
    input_conversation.source = "omi"
    input_conversation.get_person_ids.return_value = []

    completed_conversation = MagicMock()
    completed_conversation.id = "conversation-deferred"
    completed_conversation.dict.return_value = {"id": "conversation-deferred", "status": "completed"}
    completed_conversation.structured = None  # skip analytics counting
    completed_conversation.apps_results = []
    completed_conversation.suggested_summarization_apps = []
    completed_conversation.private_cloud_sync_enabled = False
    completed_conversation.folder_id = "existing-folder"  # skip folder assignment

    persistence = MagicMock(return_value=True)
    submit = MagicMock()
    trigger_apps = MagicMock()
    create_audio_files = MagicMock()
    rebuild_playback_list = MagicMock()
    update_conversation = MagicMock()
    extract_memories = MagicMock()
    captured: list = []
    monkeypatch.setattr(process_conversation, "_get_structured", lambda *args, **kwargs: (MagicMock(), False))
    monkeypatch.setattr(process_conversation, "_get_conversation_obj", lambda *args, **kwargs: completed_conversation)
    monkeypatch.setattr(process_conversation.lifecycle_service, "persist_processed_conversation", persistence)
    monkeypatch.setattr(process_conversation, "submit_with_context", submit)
    monkeypatch.setattr(process_conversation, "trigger_conversation_apps", trigger_apps)
    monkeypatch.setattr(process_conversation.conversations_db, "create_audio_files_from_chunks", create_audio_files)
    monkeypatch.setattr(process_conversation.conversations_db, "rebuild_playback_list", rebuild_playback_list)
    monkeypatch.setattr(process_conversation.conversations_db, "update_conversation", update_conversation)
    monkeypatch.setattr(process_conversation, "_extract_memories", extract_memories)

    result = process_conversation.process_conversation(
        "uid",
        "en",
        input_conversation,
        defer_derived_effects=True,
        derived_effects_observer=captured.append,
    )

    assert result is completed_conversation
    persistence.assert_called_once()
    # ZERO side effects emitted inline — the entire bundle is deferred.
    submit.assert_not_called()
    trigger_apps.assert_not_called()
    create_audio_files.assert_not_called()
    rebuild_playback_list.assert_not_called()
    update_conversation.assert_not_called()
    extract_memories.assert_not_called()
    assert len(captured) == 1, "exactly one derived-effects runner must be captured"

    # Invoking the runner (ownership proven) emits every derived effect.
    captured[0]()
    trigger_apps.assert_called_once()
    assert submit.call_count >= 3  # action items, goals, webhook; vector belongs to finalizer
    assert all(call.args[1] is not process_conversation.save_structured_vector for call in submit.call_args_list)


def _run_merge_created_webhook_flow(monkeypatch, **process_kwargs):
    """Process a MERGE run with every submitted job run inline; return (result, delivered webhooks)."""
    input_conversation = MagicMock()
    input_conversation.source = "omi"
    input_conversation.get_person_ids.return_value = []

    completed_conversation = MagicMock()
    completed_conversation.id = "conversation-merged"
    completed_conversation.dict.return_value = {"id": "conversation-merged", "status": "completed"}
    completed_conversation.structured = None  # skip analytics counting
    completed_conversation.apps_results = []
    completed_conversation.suggested_summarization_apps = []
    completed_conversation.private_cloud_sync_enabled = False
    completed_conversation.folder_id = "existing-folder"  # skip folder assignment

    delivered: list = []

    async def created_webhook(uid, conversation):
        delivered.append((uid, conversation))

    monkeypatch.setattr(process_conversation, "_get_structured", lambda *args, **kwargs: (MagicMock(), False))
    monkeypatch.setattr(process_conversation, "_get_conversation_obj", lambda *args, **kwargs: completed_conversation)
    monkeypatch.setattr(
        process_conversation.lifecycle_service, "persist_processed_conversation", MagicMock(return_value=True)
    )
    monkeypatch.setattr(
        process_conversation,
        "submit_with_context",
        MagicMock(side_effect=lambda _executor, fn, *args, **kwargs: fn(*args, **kwargs)),
    )
    monkeypatch.setattr(process_conversation, "conversation_created_webhook", created_webhook)
    monkeypatch.setattr(process_conversation, "trigger_conversation_apps", MagicMock())
    monkeypatch.setattr(process_conversation, "_extract_memories", MagicMock())
    monkeypatch.setattr(process_conversation, "save_structured_vector", MagicMock())
    monkeypatch.setattr(process_conversation, "_save_action_items", MagicMock())
    monkeypatch.setattr(process_conversation, "update_goal_progress", MagicMock())
    monkeypatch.setattr(process_conversation.conversations_db, "update_conversation", MagicMock())

    result = process_conversation.process_conversation(
        "uid",
        "en",
        input_conversation,
        trigger=process_conversation.ProcessingTrigger.MERGE,
        **process_kwargs,
    )
    assert result is completed_conversation
    return result, delivered


def test_created_webhook_is_sent_during_processing_without_an_observer(monkeypatch):
    result, delivered = _run_merge_created_webhook_flow(monkeypatch)

    assert delivered == [("uid", result)]


def test_agents_hear_about_a_new_conversation_once_its_record_is_permanent(monkeypatch):
    announce = MagicMock()
    monkeypatch.setattr(process_conversation, "announce_conversation_ready", announce)
    held: list = []
    result, _ = _run_merge_created_webhook_flow(monkeypatch, when_permanent=held.append)
    announce.assert_not_called()
    for start in held:
        start()
    announce.assert_called_once_with("uid", result)


def test_a_v3_conversation_is_not_announced_before_its_notes_are_settled(monkeypatch):
    announce = MagicMock()
    monkeypatch.setattr(process_conversation, "announce_conversation_ready", announce)
    flag = process_conversation.v3_policy.flag

    def finished_is_v3(row, name):
        return flag(row, name) or (name == "v3_derived" and getattr(row, "id", None) == "conversation-merged")

    monkeypatch.setattr(process_conversation.v3_policy, "flag", finished_is_v3)
    _run_merge_created_webhook_flow(monkeypatch)
    announce.assert_not_called()


def test_a_merge_holds_its_tasks_goals_and_webhook_until_the_record_is_permanent(monkeypatch):
    """A merge can still delete its target after processing: a failed step or a transfer conflict
    rolls it back. Nothing that outlives the record may start before the caller says it stays."""
    held: list = []

    result, delivered = _run_merge_created_webhook_flow(monkeypatch, when_permanent=held.append)

    save_tasks, count_goals = process_conversation._save_action_items, process_conversation.update_goal_progress
    assert delivered == []
    save_tasks.assert_not_called()
    count_goals.assert_not_called()
    for start in held:
        start()
    assert delivered == [("uid", result)]
    save_tasks.assert_called_once()
    count_goals.assert_called_once()


def _explicit_selection_flow_conversation():
    completed = MagicMock()
    completed._pending_task_capture = None
    completed.id = "conversation-explicit-selection"
    completed.dict.return_value = {"id": "conversation-explicit-selection", "status": "completed"}
    completed.structured = None  # skip analytics counting
    completed.apps_results = []
    completed.suggested_summarization_apps = []
    completed.private_cloud_sync_enabled = False
    completed.folder_id = "existing-folder"  # skip folder assignment
    return completed


def _run_explicit_selection_flow(monkeypatch, trigger_apps, update_calls, **process_kwargs):
    """Drive process_conversation for an explicit app selection; appends each write to update_calls."""
    input_conversation = MagicMock()
    input_conversation.source = "omi"
    input_conversation.get_person_ids.return_value = []
    completed = _explicit_selection_flow_conversation()

    def structured(*args, output_language_observer, **kwargs):
        output_language_observer('es-mx')
        return MagicMock(), False

    monkeypatch.setattr(process_conversation, "_get_structured", structured)
    monkeypatch.setattr(process_conversation, "_get_conversation_obj", lambda *args, **kwargs: completed)
    monkeypatch.setattr(
        process_conversation.lifecycle_service, "persist_processed_conversation", MagicMock(return_value=True)
    )
    monkeypatch.setattr(process_conversation, "submit_with_context", MagicMock())
    monkeypatch.setattr(process_conversation, "trigger_conversation_apps", trigger_apps)
    monkeypatch.setattr(process_conversation, "_extract_memories", MagicMock())
    monkeypatch.setattr(process_conversation, "_save_action_items", MagicMock())
    monkeypatch.setattr(
        process_conversation.conversations_db,
        "update_conversation",
        lambda uid, cid, updates: update_calls.append(updates),
    )

    return process_conversation.process_conversation(
        "uid",
        "en",
        input_conversation,
        trigger=process_conversation.ProcessingTrigger.USER_REPROCESS,
        **{"app_id": "selected-app", "explicit_app": SimpleNamespace(id="selected-app"), **process_kwargs},
    )


def test_explicit_selection_success_persists_that_apps_result(monkeypatch):
    """SCA-359: opt-in + explicit app_id persists the selected app's non-empty result."""

    def _successful_trigger_apps(uid, conversation, **kwargs):
        assert kwargs['output_language_code'] == 'es-mx'
        conversation.apps_results.append(process_conversation.AppResult(app_id='selected-app', content='APP SUMMARY'))

    update_calls: list = []
    result = _run_explicit_selection_flow(monkeypatch, _successful_trigger_apps, update_calls)

    assert result.apps_results == [process_conversation.AppResult(app_id='selected-app', content='APP SUMMARY')]
    assert {
        'apps_results': [{'app_id': 'selected-app', 'content': 'APP SUMMARY'}],
        'suggested_summarization_apps': [],
    } in (update_calls)


def test_explicit_selection_failure_surfaces_a_real_error_and_persists_as_today(monkeypatch):
    """SCA-359 contract: reprocess with app_id returns the app's result or a real error.

    Never a 200 whose payload quietly substitutes first-party notes for the selected
    app's summary. The persist-as-today write-back still runs (the ed2ba41c5b opt-in
    empty persist that clears a stale selection) so the failure contract changes the
    response, not the durable shape."""

    def _failing_trigger_apps(uid, conversation, **kwargs):
        conversation.apps_results = []  # execution failed: nothing appended
        raise process_conversation.ExplicitAppSelectionFailedError('selected-app produced no summary content')

    update_calls: list = []
    with pytest.raises(HTTPException) as exc_info:
        _run_explicit_selection_flow(monkeypatch, _failing_trigger_apps, update_calls)

    assert exc_info.value.status_code == 500
    assert exc_info.value.detail == 'Error processing conversation, please try again later'
    assert {'apps_results': [], 'suggested_summarization_apps': []} in update_calls


def test_fresh_creation_uses_the_explicit_completed_lifecycle_owner(monkeypatch):
    new_request = CreateConversation(
        started_at=datetime(2026, 7, 14, tzinfo=timezone.utc),
        finished_at=datetime(2026, 7, 14, 0, 1, tzinfo=timezone.utc),
        transcript_segments=[],
        source=ConversationSource.omi,
    )
    completed_conversation = Conversation(
        id='fresh-conversation',
        created_at=datetime(2026, 7, 14, tzinfo=timezone.utc),
        started_at=new_request.started_at,
        finished_at=new_request.finished_at,
        source=ConversationSource.omi,
        structured=Structured(title=''),
        transcript_segments=[],
        status=ConversationStatus.completed,
        discarded=True,
    )
    created = MagicMock(return_value=True)
    persisted = MagicMock()
    monkeypatch.setattr(process_conversation, '_get_structured', lambda *args, **kwargs: (MagicMock(), True))
    monkeypatch.setattr(process_conversation, '_get_conversation_obj', lambda *args, **kwargs: completed_conversation)
    monkeypatch.setattr(process_conversation.lifecycle_service, 'create_completed_conversation', created)
    monkeypatch.setattr(process_conversation.lifecycle_service, 'persist_processed_conversation', persisted)

    result = process_conversation.process_conversation('uid', 'en', new_request)

    assert result is completed_conversation
    # Imported here, not at module scope: sibling suites stub utils.conversations.
    from utils.conversations.projection_payload import (
        omit_null_processing_state,
        strip_client_processing,
    )

    # The create path strips the untrusted client projection before persisting:
    # a projection is display, so it must not reach a stored conversation payload.
    # A null modeled processing_state is omitted too (flip-review F-1): persist is
    # merge=True, so a dumped None is a real Firestore key.
    # The server-only member context is explicitly null on create so reprocessing
    # can clear it after a later group separation.
    expected_payload = completed_conversation.dict()
    expected_payload['capture_group_member_context'] = None
    created.assert_called_once_with(
        'uid',
        omit_null_processing_state(strip_client_processing(expected_payload)),
        idempotent=True,
    )
    assert 'client_processing' not in created.call_args.args[1]
    assert 'processing_state' not in created.call_args.args[1]
    assert created.call_args.args[1]['capture_group_member_context'] is None
    persisted.assert_not_called()


@pytest.mark.parametrize('enabled', [True, False])
def test_deferred_fresh_creation_uses_the_matching_lifecycle_owner(monkeypatch, enabled):
    monkeypatch.setenv('CONVERSATION_PARKED_TERMINAL_STATUS_ENABLED', str(enabled))
    expected_status = ConversationStatus.completed if enabled else ConversationStatus.processing
    new_request = CreateConversation(
        started_at=datetime(2026, 7, 14, tzinfo=timezone.utc),
        finished_at=datetime(2026, 7, 14, 0, 1, tzinfo=timezone.utc),
        transcript_segments=[],
        source=ConversationSource.desktop,
    )
    deferred_conversation = MagicMock()
    deferred_conversation.id = 'deferred-conversation'
    deferred_conversation.record_lane_owner = None
    deferred_conversation.recording = False
    deferred_conversation.dict.return_value = {'id': 'deferred-conversation', 'status': expected_status}
    completed = MagicMock(return_value=True)
    processing = MagicMock(return_value=True)
    persisted = MagicMock()
    monkeypatch.setattr(process_conversation, 'build_deferred_structured', lambda *args: MagicMock())
    monkeypatch.setattr(process_conversation, '_get_conversation_obj', lambda *args, **kwargs: deferred_conversation)
    monkeypatch.setattr(process_conversation.lifecycle_service, 'create_completed_conversation', completed)
    monkeypatch.setattr(process_conversation.lifecycle_service, 'create_processing_conversation', processing)
    monkeypatch.setattr(process_conversation.lifecycle_service, 'persist_processed_conversation', persisted)

    result = process_conversation._store_deferred_conversation('uid', new_request)

    assert result is deferred_conversation
    assert deferred_conversation.deferred is True
    assert deferred_conversation.status is expected_status
    used, unused = (completed, processing) if enabled else (processing, completed)
    used.assert_called_once_with('uid', deferred_conversation.dict(), idempotent=True)
    unused.assert_not_called()
    persisted.assert_not_called()


def test_deferred_desktop_filler_is_discarded_by_the_free_rules(monkeypatch):
    """Free-tier desktop never reaches the model, but the rules still run."""
    from models.transcript_segment import TranscriptSegment

    monkeypatch.setenv('CONVERSATION_PARKED_TERMINAL_STATUS_ENABLED', 'on')
    new_request = CreateConversation(
        started_at=datetime(2026, 7, 14, tzinfo=timezone.utc),
        finished_at=datetime(2026, 7, 14, 0, 1, tzinfo=timezone.utc),
        transcript_segments=[TranscriptSegment(text='Mm-hmm.', speaker='SPEAKER_00', is_user=False, start=0, end=1)],
        source=ConversationSource.desktop,
    )
    deferred_conversation = MagicMock()
    deferred_conversation.id = 'deferred-filler'
    deferred_conversation.record_lane_owner = None
    deferred_conversation.recording = False
    deferred_conversation.dict.return_value = {'id': 'deferred-filler', 'status': 'completed'}
    created = MagicMock(return_value=True)
    monkeypatch.setattr(process_conversation, 'build_deferred_structured', lambda *args: MagicMock())
    monkeypatch.setattr(process_conversation, '_get_conversation_obj', lambda *args, **kwargs: deferred_conversation)
    monkeypatch.setattr(process_conversation, 'calendar_overlap_retains_conversation', lambda *args: False)
    monkeypatch.setattr(process_conversation.lifecycle_service, 'create_completed_conversation', created)

    process_conversation._store_deferred_conversation('uid', new_request)

    payload = created.call_args.args[1]
    assert payload['discarded'] is True
    assert deferred_conversation.discarded is True
    assert payload[process_conversation.RELEVANCE_DECISION_FIELD]['reason'] == 'filler_only'


def _segments_saying(text):
    """Segments for a mocked conversation: the relevance rules read segment text."""
    return [MagicMock(text=text, start=0.0, end=5.0)]


def test_wake_word_marker_reaches_discard_adjudication_without_bypassing_it(monkeypatch):
    conversation = CreateConversation(
        started_at=datetime(2026, 8, 20, tzinfo=timezone.utc),
        finished_at=datetime(2026, 8, 20, 0, 0, 5, tzinfo=timezone.utc),
        transcript_segments=[
            TranscriptSegment(
                id='wake-segment',
                text="Hey Omi, don't forget to send the budget.",
                speaker='SPEAKER_00',
                is_user=True,
                start=0,
                end=5,
            )
        ],
        source=ConversationSource.phone,
    )
    captured: dict[str, object] = {}

    def fake_discard(transcript, photos, duration_seconds, *, trusted_wake_word_markers=False, **_kwargs: object):
        captured.update(
            transcript=transcript,
            photos=photos,
            duration_seconds=duration_seconds,
            trusted_wake_word_markers=trusted_wake_word_markers,
        )
        return True

    monkeypatch.setattr(
        process_conversation,
        'conversation_transcripts_for_llm',
        lambda *_args, **_kwargs: (
            "Test User: Hey Omi, don't forget to send the budget.",
            "[wake-segment 0] <omi-wake-word-invocation/> Hey Omi, don't forget to send the budget.",
            {0: 'Test User'},
        ),
    )
    monkeypatch.setattr(process_conversation, 'should_discard_conversation', fake_discard)

    structured, discarded = process_conversation._get_structured('uid', 'multi', conversation)

    assert discarded is True
    assert structured.action_items == []
    assert isinstance(captured['transcript'], str)
    assert '<omi-wake-word-invocation/>' in captured['transcript']
    assert captured['trusted_wake_word_markers'] is True
    assert captured['duration_seconds'] == 5


@pytest.mark.parametrize('param', ['conversation_cap', 'messages'])
def test_summary_cap_settles_background_without_overwriting_notes(monkeypatch, param):
    from utils.conversations import llm_input_dedupe

    pc = process_conversation
    conversation = _ledger_gate_conversation('summary')
    conversation.structured = Structured(title='Prior notes')
    original_status = conversation.status
    rejection = openai.BadRequestError(
        'denied',
        response=httpx.Response(400, request=httpx.Request('POST', 'http://gateway/v1')),
        body={'param': param},
    )

    def generate(*args, **kwargs):
        raise rejection

    def steps(uid, language, row):
        yield
        return llm_input_dedupe.notes(uid, row, None, generate, None)

    monkeypatch.setattr(pc, '_process_conversation_steps', steps)
    with pc.v3_service.models.notes_mode('uid'):
        if param == 'messages':
            with pytest.raises(openai.BadRequestError) as caught:
                pc.process_conversation('uid', 'en', conversation)
            assert caught.value is rejection
        else:
            result = pc.process_conversation('uid', 'en', conversation)
            assert result.status == ConversationStatus.failed
            assert result.structured.title == 'Prior notes'
    assert conversation.status == original_status


def test_track_usage_context_resets_after_call():
    """Verify context is properly reset after each sub-feature tracking block."""
    assert usage_tracker.get_current_context() is None

    with usage_tracker.track_usage("user-test", usage_tracker.Features.CONVERSATION_STRUCTURE):
        ctx = usage_tracker.get_current_context()
        assert ctx.feature == usage_tracker.Features.CONVERSATION_STRUCTURE

    # Context should be reset after exiting
    assert usage_tracker.get_current_context() is None


def test_track_usage_context_resets_on_exception():
    """Verify context is properly reset even when an exception occurs."""
    assert usage_tracker.get_current_context() is None

    with pytest.raises(RuntimeError):
        with usage_tracker.track_usage("user-err", usage_tracker.Features.CONVERSATION_DISCARD):
            raise RuntimeError("boom")

    assert usage_tracker.get_current_context() is None


def test_no_umbrella_conversation_processing_tracking():
    """Verify _get_structured no longer wraps everything in CONVERSATION_PROCESSING."""
    import sys

    captured_contexts = []

    # Patch track_usage on the process_conversation module (where it's imported)
    original_track = process_conversation.track_usage

    @contextmanager
    def spy_track_usage(uid, feature):
        captured_contexts.append(feature)
        with original_track(uid, feature):
            yield

    conversation = MagicMock()
    conversation.source = "phone"
    conversation.get_transcript.return_value = "short transcript"
    conversation.transcript_segments = _segments_saying("short transcript")
    conversation.photos = []
    conversation.get_person_ids.return_value = []
    conversation.external_data = None
    conversation.started_at = None
    conversation.finished_at = None

    notifications_mod = sys.modules["database.notifications"]
    notifications_mod.get_user_time_zone = MagicMock(return_value="UTC")

    action_items_mod = sys.modules["database.action_items"]
    action_items_mod.get_action_items = MagicMock(return_value=[])

    llm_conv.should_discard_conversation = MagicMock(return_value=False)

    with patch.object(process_conversation, "track_usage", spy_track_usage):
        try:
            process_conversation._get_structured("user-2", "en", conversation)
        except Exception:
            pass

    # The umbrella CONVERSATION_PROCESSING should NOT appear
    assert usage_tracker.Features.CONVERSATION_PROCESSING not in captured_contexts
    # Sub-features should appear
    assert (
        usage_tracker.Features.CONVERSATION_DISCARD in captured_contexts
        or usage_tracker.Features.CONVERSATION_STRUCTURE in captured_contexts
    )


def test_conversation_action_items_never_fall_back_to_a_task_writer(monkeypatch):
    """A proposing surface stays proposing when its capture path is unavailable.

    Desktop conversations propose Candidates. Even when the canonical capture
    path reports itself unavailable (``process_conversation_before_legacy`` ->
    False, e.g. rollout control unreadable), `_save_action_items` must NOT fall
    back to writing action items — the previous bugs were all in that fallback.
    """
    action_item = MagicMock()
    action_item.description = 'Send the forecast'
    action_item.completed = False
    action_item.created_at = None
    action_item.updated_at = None
    action_item.due_at = None
    action_item.completed_at = None

    conversation = MagicMock()
    conversation.id = 'conversation-1'
    conversation.is_locked = False
    conversation.source = ConversationSource.desktop
    conversation.transcript_segments = []
    conversation.structured.action_items = [action_item]

    monkeypatch.setattr(
        process_conversation.conversation_capture, 'process_conversation_before_legacy', lambda *args: False
    )
    for store, writer in (
        (process_conversation.action_items_db, 'create_action_item'),
        (process_conversation.action_items_db, 'create_action_items_batch'),
        (process_conversation.action_item_refresh_db, 'replace'),
    ):
        # Bind `writer` per iteration; a late-bound closure would name the wrong
        # function in the failure message for the test that pins the invariant.
        monkeypatch.setattr(
            store,
            writer,
            lambda *args, _writer=writer, **kwargs: pytest.fail(f'{_writer} must never be called by extraction'),
        )
    emitted = []
    monkeypatch.setattr(process_conversation, 'emit_product_event', lambda **kwargs: emitted.append(kwargs))

    process_conversation._save_action_items('user-1', conversation)

    assert emitted and emitted[0]['properties']['persistence_path'] == 'canonical_candidate'


def test_no_direct_llm_instance_usage_in_wired_files():
    """Verify wired files don't invoke direct llm_mini/llm_medium_experiment/llm_high instances in function bodies."""
    backend_dir = Path(__file__).resolve().parent.parent.parent
    for filename in ["conversation_processing.py", "knowledge_graph.py", "memories.py"]:
        filepath = backend_dir / "utils" / "llm" / filename
        source = filepath.read_text(encoding="utf-8")
        # Check for actual invocations, not just imports
        for usage_pattern in [
            'llm_medium_experiment.invoke',
            'llm_medium_experiment |',
            'llm_mini.invoke',
            'llm_mini |',
            'llm_mini.with_structured_output',
            'llm_high |',
            'llm_high.invoke',
        ]:
            assert usage_pattern not in source, f"{filename} still invokes {usage_pattern} instead of get_llm()"


def test_threaded_tracking_context_isolation():
    """Verify track_usage context works correctly with threading (context isolation)."""
    results = {}

    def thread_fn(uid, feature, key):
        with usage_tracker.track_usage(uid, feature):
            ctx = usage_tracker.get_current_context()
            results[key] = ctx

    t1 = threading.Thread(target=thread_fn, args=("u1", usage_tracker.Features.MEMORIES, "t1"))
    t2 = threading.Thread(target=thread_fn, args=("u2", usage_tracker.Features.TRENDS, "t2"))

    t1.start()
    t2.start()
    t1.join()
    t2.join()

    # Each thread should have had its own context
    assert results["t1"].feature == usage_tracker.Features.MEMORIES
    assert results["t1"].uid == "u1"
    assert results["t2"].feature == usage_tracker.Features.TRENDS
    assert results["t2"].uid == "u2"

    # Main thread should have no context set
    assert usage_tracker.get_current_context() is None


# ---------------------------------------------------------------------------
# Tests for trigger_conversation_apps preferred-app shortcut (PR #4683, issue #4639)
# ---------------------------------------------------------------------------


def _make_mock_app(app_id, name="TestApp"):
    """Create a minimal App-like mock for trigger_conversation_apps tests."""
    app = MagicMock()
    app.id = app_id
    app.name = name
    app.works_with_memories.return_value = True
    app.enabled = True
    return app


def _setup_trigger_apps_mocks(preferred_app_id=None, available_apps=None):
    """Set up the module-level mocks needed by trigger_conversation_apps."""
    import sys

    redis_mod = sys.modules["database.redis_db"]
    redis_mod.get_user_preferred_app = MagicMock(return_value=preferred_app_id)

    apps_mod = sys.modules["database.apps"]
    apps_mod.record_app_usage = MagicMock()

    utils_apps_mod = sys.modules["utils.apps"]
    utils_apps_mod.get_available_apps = MagicMock(return_value=available_apps or [])

    llm_conv_mod = llm_conv
    llm_conv_mod.get_app_result = MagicMock(return_value="App result content")

    return llm_conv_mod


def _make_trigger_conversation(suggested_apps=None):
    """Create a minimal conversation mock for trigger_conversation_apps tests."""
    conv = MagicMock()
    conv.id = "conv-trigger-test"
    conv.get_transcript.return_value = "Speaker 0: Hello"
    conv.photos = []
    conv.apps_results = []
    conv.suggested_summarization_apps = suggested_apps
    return conv


def _trigger_apps_context(availability_app=None):
    """Context managers that patch the external dependencies of trigger_conversation_apps.

    `availability_app` stands in for `get_available_app_model_by_id` — the
    set-preferred route's availability authority (#10074): None models a
    deleted/inaccessible app; an app object models one the setter admitted even
    though it is outside the enabled-installed slice.
    """
    app_result_mock = MagicMock(return_value="App result content")
    record_mock = MagicMock()
    return (
        app_result_mock,
        patch.object(process_conversation, "get_available_apps", return_value=[]),
        patch.object(process_conversation, "get_app_result", app_result_mock),
        patch.object(process_conversation, "record_app_usage", record_mock),
        patch.object(process_conversation, "get_available_app_model_by_id", return_value=availability_app),
    )


def test_trigger_apps_uses_preferred_app():
    """When the user has a valid preferred app, it runs."""
    preferred = _make_mock_app("preferred-app-1", "PreferredApp")
    _setup_trigger_apps_mocks(preferred_app_id="preferred-app-1", available_apps=[preferred])
    conv = _make_trigger_conversation()

    app_result_mock, p2, p4, p5, p6 = _trigger_apps_context()
    # Override get_available_apps to return the preferred app
    p2 = patch.object(process_conversation, "get_available_apps", return_value=[preferred])

    with p2, p4, p5, p6:
        process_conversation.trigger_conversation_apps("user-preferred", conv)

    # The preferred app should have been executed
    app_result_mock.assert_called_once()
    # The app result should be stored on the conversation
    assert len(conv.apps_results) == 1


@pytest.mark.parametrize('started', [None, datetime(2026, 12, 28, tzinfo=timezone.utc)])
def test_selected_summary_uses_notes_language_without_relabeling_capture(started):
    app = _make_mock_app("selected")
    _setup_trigger_apps_mocks()
    conv = _make_trigger_conversation()
    conv.language = 'en'
    conv.started_at = started
    result, apps, call, usage, available = _trigger_apps_context()
    with apps, call, usage, available, patch.object(process_conversation, 'build_conversation_prompt_prefix') as prefix:
        process_conversation.trigger_conversation_apps(
            'owner', conv, app_id=app.id, explicit_app=app, output_language_code='es-MX'
        )
    assert result.call_args.kwargs['language_code'] == 'es-mx'
    if started:
        assert prefix.call_args.kwargs['language_code'] == 'en'
    assert conv.language == 'en'


def test_trigger_apps_without_preferred_app_runs_nothing(monkeypatch):
    """Summarization apps are opt-in: with no preferred app, nothing runs automatically."""
    _setup_trigger_apps_mocks(preferred_app_id=None)
    conv = _make_trigger_conversation()

    app_result_mock, p2, p4, p5, p6 = _trigger_apps_context()
    with p2, p4, p5, p6:
        process_conversation.trigger_conversation_apps('user-opt-in-only', conv)

    app_result_mock.assert_not_called()
    assert conv.apps_results == []


def test_trigger_apps_counts_a_successful_explicit_reprocess_selection(monkeypatch):
    selected = _make_mock_app('selected-app', 'SelectedApp')
    _setup_trigger_apps_mocks(preferred_app_id=None)
    conv = _make_trigger_conversation()

    app_result_mock, p2, p4, p5, p6 = _trigger_apps_context()
    with p2, p4, p5 as record_usage, p6:
        process_conversation.trigger_conversation_apps(
            'user-explicit',
            conv,
            is_reprocess=True,
            app_id=selected.id,
            explicit_app=selected,
            usage_attribution=process_conversation.AppUsageAttribution.EXPLICIT_SELECTION,
        )

    app_result_mock.assert_called_once()
    record_usage.assert_called_once_with(
        'user-explicit',
        selected.id,
        process_conversation.UsageHistoryType.memory_created_prompt,
        conversation_id=conv.id,
    )


@pytest.mark.parametrize('is_reprocess', [True, False], ids=['plain-regenerate', 'lazy-enrichment'])
def test_trigger_apps_does_not_count_non_user_reprocessing(is_reprocess):
    preferred = _make_mock_app('preferred-app', 'PreferredApp')
    _setup_trigger_apps_mocks(preferred_app_id=preferred.id, available_apps=[preferred])
    conv = _make_trigger_conversation()

    app_result_mock, p2, p4, p5, p6 = _trigger_apps_context()
    p2 = patch.object(process_conversation, 'get_available_apps', return_value=[preferred])
    with p2, p4, p5 as record_usage, p6:
        process_conversation.trigger_conversation_apps(
            'user-non-selection',
            conv,
            is_reprocess=is_reprocess,
            usage_attribution=process_conversation.AppUsageAttribution.NON_USER_REPROCESS,
        )

    app_result_mock.assert_called_once()
    record_usage.assert_not_called()


def test_trigger_apps_opt_in_preferred_app_still_auto_runs(monkeypatch):
    """SCA-359: under notes v2 the Redis preferred app remains the one automatic app run."""
    preferred = _make_mock_app('preferred-app', 'PreferredApp')
    _setup_trigger_apps_mocks(preferred_app_id='preferred-app', available_apps=[preferred])
    conv = _make_trigger_conversation()

    app_result_mock, p2, p4, p5, p6 = _trigger_apps_context()
    p2 = patch.object(process_conversation, 'get_available_apps', return_value=[preferred])
    with p2, p4, p5, p6:
        process_conversation.trigger_conversation_apps('user-preferred-opt-in', conv)

    app_result_mock.assert_called_once()
    assert len(conv.apps_results) == 1


def test_trigger_apps_explicit_selection_execution_failure_is_fail_closed(monkeypatch):
    """SCA-359: an explicitly selected app whose execution fails must not read as success."""
    selected = _make_mock_app('selected-app', 'SelectedApp')
    _setup_trigger_apps_mocks(preferred_app_id=None)
    conv = _make_trigger_conversation()

    app_result_mock, p2, p4, p5, p6 = _trigger_apps_context()
    app_result_mock.side_effect = RuntimeError('LLM unavailable')
    with p2, p4, p5, p6:
        with pytest.raises(process_conversation.ExplicitAppSelectionFailedError):
            process_conversation.trigger_conversation_apps(
                'user-explicit',
                conv,
                is_reprocess=True,
                app_id=selected.id,
                explicit_app=selected,
                usage_attribution=process_conversation.AppUsageAttribution.EXPLICIT_SELECTION,
            )

    assert conv.apps_results == []


def test_trigger_apps_preserves_explicit_selection_request_deadline(monkeypatch):
    """An expired request budget must escape before app failure becomes a generic selection error."""
    selected = _make_mock_app('selected-app', 'SelectedApp')
    _setup_trigger_apps_mocks(preferred_app_id=None)
    conv = _make_trigger_conversation()

    app_result_mock, p2, p4, p5, p6 = _trigger_apps_context()
    app_result_mock.side_effect = TimeoutError('provider request timed out')

    def expired_budget():
        raise process_conversation.RequestDeadlineExceeded('request budget spent during app execution')

    monkeypatch.setattr(process_conversation, 'require_request_budget', expired_budget)
    with p2, p4, p5, p6:
        with pytest.raises(process_conversation.RequestDeadlineExceeded):
            process_conversation.trigger_conversation_apps(
                'user-explicit',
                conv,
                is_reprocess=True,
                app_id=selected.id,
                explicit_app=selected,
                usage_attribution=process_conversation.AppUsageAttribution.EXPLICIT_SELECTION,
            )


def test_trigger_apps_explicit_selection_empty_content_is_fail_closed(monkeypatch):
    """SCA-359: empty model output is a failed selection, not a silent notes fallback."""
    selected = _make_mock_app('selected-app', 'SelectedApp')
    _setup_trigger_apps_mocks(preferred_app_id=None)
    conv = _make_trigger_conversation()

    app_result_mock, p2, p4, p5, p6 = _trigger_apps_context()
    app_result_mock.return_value = '   '
    with p2, p4, p5, p6:
        with pytest.raises(process_conversation.ExplicitAppSelectionFailedError):
            process_conversation.trigger_conversation_apps(
                'user-explicit',
                conv,
                is_reprocess=True,
                app_id=selected.id,
                explicit_app=selected,
                usage_attribution=process_conversation.AppUsageAttribution.EXPLICIT_SELECTION,
            )

    # Persist-as-today shape: the whitespace result is still appended for the
    # write-back; the failure contract is about the response, not the persist.
    assert [(r.app_id, r.content) for r in conv.apps_results] == [('selected-app', '')]


# ---------------------------------------------------------------------------
# User-reprocess result contract (CONVERSATION_REPROCESS_RESULT_CONTRACT_ENABLED):
# replace only the selected app's result, keep the others behind it.
# ---------------------------------------------------------------------------


def _prior_results():
    return [
        process_conversation.AppResult(app_id='other-app', content='OTHER TEMPLATE'),
        process_conversation.AppResult(app_id='selected-app', content='OLD SELECTED'),
    ]


def _run_explicit_replace(conv, selected):
    process_conversation.trigger_conversation_apps(
        'user-explicit',
        conv,
        is_reprocess=True,
        app_id=selected.id,
        explicit_app=selected,
        usage_attribution=process_conversation.AppUsageAttribution.EXPLICIT_SELECTION,
        replace_selected_result=True,
    )


def test_replace_mode_keeps_other_apps_and_puts_the_selected_result_first():
    """Released clients display the first non-empty result, so the fresh selection leads."""
    selected = _make_mock_app('selected-app', 'SelectedApp')
    _setup_trigger_apps_mocks(preferred_app_id=None)
    conv = _make_trigger_conversation()
    conv.apps_results = _prior_results()

    app_result_mock, p2, p4, p5, p6 = _trigger_apps_context()
    with p2, p4, p5, p6:
        _run_explicit_replace(conv, selected)

    app_result_mock.assert_called_once()
    assert [(r.app_id, r.content) for r in conv.apps_results] == [
        ('selected-app', 'App result content'),
        ('other-app', 'OTHER TEMPLATE'),
    ]


def test_legacy_mode_still_wipes_other_apps_results():
    selected = _make_mock_app('selected-app', 'SelectedApp')
    _setup_trigger_apps_mocks(preferred_app_id=None)
    conv = _make_trigger_conversation()
    conv.apps_results = _prior_results()

    _app_result, p2, p4, p5, p6 = _trigger_apps_context()
    with p2, p4, p5, p6:
        process_conversation.trigger_conversation_apps(
            'user-explicit',
            conv,
            is_reprocess=True,
            app_id=selected.id,
            explicit_app=selected,
            usage_attribution=process_conversation.AppUsageAttribution.EXPLICIT_SELECTION,
        )

    assert [(r.app_id, r.content) for r in conv.apps_results] == [('selected-app', 'App result content')]


@pytest.mark.parametrize('failure', ['raises', 'empty'])
def test_replace_mode_failure_keeps_every_prior_result_and_fails_closed(failure):
    """A failed or empty run must not count the stale result as success nor evict it."""
    selected = _make_mock_app('selected-app', 'SelectedApp')
    _setup_trigger_apps_mocks(preferred_app_id=None)
    conv = _make_trigger_conversation()
    conv.apps_results = _prior_results()

    app_result_mock, p2, p4, p5, p6 = _trigger_apps_context()
    if failure == 'raises':
        app_result_mock.side_effect = RuntimeError('LLM unavailable')
    else:
        app_result_mock.return_value = '   '
    with p2, p4, p5, p6:
        with pytest.raises(process_conversation.ExplicitAppSelectionFailedError):
            _run_explicit_replace(conv, selected)

    assert conv.apps_results == _prior_results()


def test_replace_mode_without_any_app_clears_results_so_the_omi_summary_shows():
    """A plain regenerate asked for the Omi summary; a kept template would shadow it."""
    _setup_trigger_apps_mocks(preferred_app_id=None)
    conv = _make_trigger_conversation()
    conv.apps_results = _prior_results()

    app_result_mock, p2, p4, p5, p6 = _trigger_apps_context()
    with p2, p4, p5, p6:
        process_conversation.trigger_conversation_apps(
            'user-plain', conv, is_reprocess=True, replace_selected_result=True
        )

    app_result_mock.assert_not_called()
    assert conv.apps_results == []


def test_replace_mode_preferred_app_leads_and_keeps_other_results():
    preferred = _make_mock_app('preferred-app', 'PreferredApp')
    _setup_trigger_apps_mocks(preferred_app_id='preferred-app', available_apps=[preferred])
    conv = _make_trigger_conversation()
    conv.apps_results = [
        process_conversation.AppResult(app_id='other-app', content='OTHER TEMPLATE'),
        process_conversation.AppResult(app_id='preferred-app', content='OLD PREFERRED'),
    ]

    _app_result, p2, p4, p5, p6 = _trigger_apps_context()
    p2 = patch.object(process_conversation, 'get_available_apps', return_value=[preferred])
    with p2, p4, p5, p6:
        process_conversation.trigger_conversation_apps(
            'user-preferred', conv, is_reprocess=True, replace_selected_result=True
        )

    assert [(r.app_id, r.content) for r in conv.apps_results] == [
        ('preferred-app', 'App result content'),
        ('other-app', 'OTHER TEMPLATE'),
    ]


def test_user_reprocess_preserves_results_and_returns_generic_app_failure(monkeypatch):
    seen_kwargs: list = []

    def _failing_trigger_apps(uid, conversation, **kwargs):
        seen_kwargs.append(kwargs)
        raise process_conversation.ExplicitAppSelectionFailedError('selected-app produced no summary content')

    with pytest.raises(HTTPException) as exc_info:
        _run_explicit_selection_flow(monkeypatch, _failing_trigger_apps, [])

    # Keep-until-replaced is the default for every user reprocess.
    assert seen_kwargs[0]['replace_selected_result'] is True
    assert exc_info.value.status_code == 500


@pytest.mark.parametrize(
    'preferred,answer,expected',
    [
        # No default template: an automatic refresh asked for nothing, so nothing is cleared.
        (False, 'unused', [('other-app', 'OTHER TEMPLATE'), ('selected-app', 'OLD SELECTED')]),
        (True, RuntimeError('synthetic outage'), [('other-app', 'OTHER TEMPLATE'), ('selected-app', 'OLD SELECTED')]),
        (True, '  ', [('other-app', 'OTHER TEMPLATE'), ('selected-app', 'OLD SELECTED')]),
        (True, 'NEW SELECTED', [('selected-app', 'NEW SELECTED'), ('other-app', 'OTHER TEMPLATE')]),
    ],
)
def test_automatic_refresh_keeps_template_summaries_until_new_text_replaces_them(preferred, answer, expected):
    selected = _make_mock_app('selected-app', 'SelectedApp')
    _setup_trigger_apps_mocks(preferred_app_id=selected.id if preferred else None, available_apps=[selected])
    conv = _make_trigger_conversation()
    conv.apps_results = _prior_results()

    app_result_mock, p2, p4, p5, p6 = _trigger_apps_context()
    app_result_mock.side_effect = answer if isinstance(answer, Exception) else [answer]
    p2 = patch.object(process_conversation, 'get_available_apps', return_value=[selected])
    with p2, p4, p5, p6:
        process_conversation.trigger_conversation_apps('user-automatic', conv, is_reprocess=True)

    assert [(r.app_id, r.content) for r in conv.apps_results] == expected


def test_first_party_only_never_runs_or_reads_the_preferred_app():
    """summary-v2 F3: "Summarize with Omi" must not run the Redis preferred template."""
    import sys

    preferred = _make_mock_app('preferred-app', 'PreferredApp')
    _setup_trigger_apps_mocks(preferred_app_id='preferred-app', available_apps=[preferred])
    conv = _make_trigger_conversation()
    conv.apps_results = _prior_results()

    app_result_mock, p2, p4, p5, p6 = _trigger_apps_context()
    p2 = patch.object(process_conversation, 'get_available_apps', return_value=[preferred])
    with p2, p4, p5, p6:
        process_conversation.trigger_conversation_apps(
            'user-omi', conv, is_reprocess=True, replace_selected_result=True, first_party_only=True
        )

    app_result_mock.assert_not_called()
    sys.modules["database.redis_db"].get_user_preferred_app.assert_not_called()
    # Omi becomes the canonical summary for released clients (first non-empty app result wins).
    assert conv.apps_results == []


def test_first_party_only_rejects_an_explicit_app():
    selected = _make_mock_app('selected-app', 'SelectedApp')
    _setup_trigger_apps_mocks(preferred_app_id=None)
    conv = _make_trigger_conversation()
    _app_result, p2, p4, p5, p6 = _trigger_apps_context()
    with p2, p4, p5, p6:
        with pytest.raises(ValueError):
            process_conversation.trigger_conversation_apps(
                'user-omi', conv, app_id=selected.id, explicit_app=selected, first_party_only=True
            )


def test_user_reprocess_forwards_first_party_only(monkeypatch):
    seen_kwargs: list = []

    def _trigger(uid, conversation, **kwargs):
        seen_kwargs.append(kwargs)

    _run_explicit_selection_flow(monkeypatch, _trigger, [], app_id=None, explicit_app=None, first_party_only=True)

    assert seen_kwargs[0]['first_party_only'] is True
    assert seen_kwargs[0]['replace_selected_result'] is True


def _goal_submissions():
    return [
        call
        for call in process_conversation.submit_with_context.call_args_list
        if process_conversation.update_goal_progress in call.args
    ]


def _successful_selected_app(uid, conversation, **kwargs):
    conversation.apps_results.append(process_conversation.AppResult(app_id='selected-app', content='APP SUMMARY'))


def _unchanged_digest():
    # The flow's completed conversation is a MagicMock whose transcript iterates empty.
    return process_conversation.derived_effects_transcript_digest([])


def test_template_only_reprocess_keeps_memories_tasks_and_goals(monkeypatch):
    """summary-v2 F4: another template on an unchanged transcript re-derives nothing."""
    update_calls: list = []
    _run_explicit_selection_flow(
        monkeypatch,
        _successful_selected_app,
        update_calls,
        derived_effects_transcript_sha256=_unchanged_digest(),
    )

    process_conversation._extract_memories.assert_not_called()
    process_conversation._save_action_items.assert_not_called()
    assert _goal_submissions() == []
    assert not any(process_conversation.DERIVED_EFFECTS_TRANSCRIPT_FIELD in call for call in update_calls)


def test_changed_transcript_reprocess_rederives_and_records_the_transcript(monkeypatch):
    update_calls: list = []
    _run_explicit_selection_flow(
        monkeypatch,
        _successful_selected_app,
        update_calls,
        derived_effects_transcript_sha256='digest-of-an-older-transcript',
    )

    process_conversation._extract_memories.assert_called_once()
    process_conversation._save_action_items.assert_called_once()
    assert len(_goal_submissions()) == 1
    assert {process_conversation.DERIVED_EFFECTS_TRANSCRIPT_FIELD: _unchanged_digest()} in update_calls


def test_failed_selected_app_never_runs_reprocess_derived_effects(monkeypatch):
    """A failed template leaves derived effects to a successful retry."""

    def _failing_trigger_apps(uid, conversation, **kwargs):
        raise process_conversation.ExplicitAppSelectionFailedError('selected-app produced no summary content')

    update_calls: list = []
    with pytest.raises(HTTPException):
        _run_explicit_selection_flow(monkeypatch, _failing_trigger_apps, update_calls)

    process_conversation._extract_memories.assert_not_called()
    process_conversation._save_action_items.assert_not_called()
    assert _goal_submissions() == []
    assert not any(process_conversation.DERIVED_EFFECTS_TRANSCRIPT_FIELD in call for call in update_calls)


def test_trigger_apps_automatic_app_failure_stays_fail_open(monkeypatch):
    """Only explicit selections fail closed; automatic runs keep log-and-continue."""
    preferred = _make_mock_app('preferred-app', 'PreferredApp')
    _setup_trigger_apps_mocks(preferred_app_id='preferred-app', available_apps=[preferred])
    conv = _make_trigger_conversation()

    app_result_mock, p2, p4, p5, p6 = _trigger_apps_context()
    app_result_mock.side_effect = RuntimeError('LLM unavailable')
    p2 = patch.object(process_conversation, 'get_available_apps', return_value=[preferred])
    with p2, p4, p5, p6:
        process_conversation.trigger_conversation_apps('user-automatic', conv)

    app_result_mock.assert_called_once()
    assert conv.apps_results == []


def test_trigger_apps_preferred_app_outside_installed_slice_is_still_used():
    """#10074: the set-preferred route admits apps the enabled-installed slice
    does not contain (e.g. a template whose enable call failed). The reader must
    honor the setter's availability authority instead of silently ignoring it."""
    preferred = _make_mock_app("template-app-1", "MyTemplate")
    _setup_trigger_apps_mocks(preferred_app_id="template-app-1")
    conv = _make_trigger_conversation()

    app_result_mock, p2, p4, p5, p6 = _trigger_apps_context(availability_app=preferred)

    with p2, p4, p5, p6:
        process_conversation.trigger_conversation_apps("user-template", conv)

    app_result_mock.assert_called_once()
    assert len(conv.apps_results) == 1


# Regression: the durable write happens before trigger_conversation_apps runs, so its app summary
# must be written back explicitly (like calendar_event / folder_id / audio_files already are).
# Without that write-back the LLM output is computed and discarded: the detail view falls back to
# structured.overview, a preferred summarization app never takes effect, the suggested-apps
# endpoint stays empty, and PATCH /v1/conversations/{id}/summary has no entry to update.


class _FakeAppResult:
    """Mirrors the AppResult shape the persistence path consumes."""

    def __init__(self, app_id, content):
        self.app_id = app_id
        self.content = content

    def dict(self):
        return {'app_id': self.app_id, 'content': self.content}


def test_app_summary_results_reach_the_database(monkeypatch):
    completed_conversation = Conversation(
        id='conversation-apps',
        created_at=datetime(2026, 7, 21, tzinfo=timezone.utc),
        started_at=datetime(2026, 7, 21, tzinfo=timezone.utc),
        finished_at=datetime(2026, 7, 21, 0, 1, tzinfo=timezone.utc),
        source=ConversationSource.omi,
        structured=Structured(title='Title', overview='Overview'),
        transcript_segments=[],
        status=ConversationStatus.completed,
        discarded=False,
    )

    persisted_payloads = []
    updates = []

    def persisted(_uid, payload, **_kwargs):
        persisted_payloads.append(payload)
        return True

    def update_conversation(_uid, _conversation_id, data):
        updates.append(data)

    def fake_trigger_apps(_uid, conversation, **_kwargs):
        # The real trigger_conversation_apps only mutates the in-memory conversation.
        conversation.suggested_summarization_apps = ['app-1']
        conversation.apps_results = [_FakeAppResult('app-1', 'APP SUMMARY')]

    input_conversation = MagicMock()
    input_conversation.source = 'omi'
    input_conversation.get_person_ids.return_value = []

    monkeypatch.setattr(process_conversation, '_get_structured', lambda *a, **k: (MagicMock(), False))
    monkeypatch.setattr(process_conversation, '_get_conversation_obj', lambda *a, **k: completed_conversation)
    monkeypatch.setattr(process_conversation.lifecycle_service, 'persist_processed_conversation', persisted)
    monkeypatch.setattr(process_conversation.lifecycle_service, 'create_completed_conversation', persisted)
    monkeypatch.setattr(process_conversation, 'trigger_conversation_apps', fake_trigger_apps)
    monkeypatch.setattr(process_conversation, 'submit_with_context', MagicMock())
    monkeypatch.setattr(process_conversation.conversations_db, 'update_conversation', update_conversation)
    monkeypatch.setattr(
        process_conversation.conversations_db, 'create_audio_files_from_chunks', MagicMock(return_value=[])
    )

    process_conversation.process_conversation('uid', 'en', input_conversation)

    # Everything that actually reached the database: the durable payload plus every write-back.
    written = {}
    for payload in persisted_payloads:
        if isinstance(payload, dict):
            written.update(payload)
    for update in updates:
        written.update(update)

    results = written.get('apps_results')
    assert results, 'app summary results never reached the database'
    assert results[0]['app_id'] == 'app-1'
    assert results[0]['content'] == 'APP SUMMARY'
    assert written.get('suggested_summarization_apps') == ['app-1']


def test_finalization_survives_an_extraction_run_with_no_grounded_candidates(monkeypatch):
    """Regression: when every L1 candidate failed grounding, canonical extraction
    raised and took the rest of finalization with it — action items, goal
    progress, audio files and the created webhook never ran, and the caller
    (developer conversation intake, sync enrichment) returned 500. Grounding is
    a verdict on the memories only: the replacement is skipped, finalization
    continues."""
    from models.transcript_segment import TranscriptSegment

    completed_conversation = Conversation(
        id='conversation-ungrounded',
        created_at=datetime(2026, 7, 21, tzinfo=timezone.utc),
        started_at=datetime(2026, 7, 21, tzinfo=timezone.utc),
        finished_at=datetime(2026, 7, 21, 0, 1, tzinfo=timezone.utc),
        source=ConversationSource.omi,
        structured=Structured(title='Title', overview='Overview'),
        transcript_segments=[
            TranscriptSegment(
                text='We discussed ordinary weekend plans and a grocery list.',
                speaker='SPEAKER_00',
                is_user=True,
                start=0.0,
                end=4.0,
            )
        ],
        status=ConversationStatus.completed,
        discarded=False,
    )

    memory_service = MagicMock()
    submitted = MagicMock()

    input_conversation = MagicMock()
    input_conversation.source = 'omi'
    input_conversation.get_person_ids.return_value = []

    monkeypatch.setattr(process_conversation, '_get_structured', lambda *a, **k: (MagicMock(), False))
    monkeypatch.setattr(process_conversation, '_get_conversation_obj', lambda *a, **k: completed_conversation)
    monkeypatch.setattr(process_conversation.lifecycle_service, 'persist_processed_conversation', lambda *a, **k: True)
    monkeypatch.setattr(process_conversation.lifecycle_service, 'create_completed_conversation', lambda *a, **k: True)
    monkeypatch.setattr(process_conversation, 'trigger_conversation_apps', lambda *a, **k: None)
    monkeypatch.setattr(process_conversation, 'submit_with_context', submitted)
    monkeypatch.setattr(process_conversation.conversations_db, 'update_conversation', lambda *a, **k: None)
    monkeypatch.setattr(process_conversation, 'MemoryService', lambda db_client: memory_service)
    monkeypatch.setattr(process_conversation.users_db, 'get_user_language_preference', lambda uid: 'en')
    monkeypatch.setattr(
        process_conversation,
        'extract_canonical_l1_memory_candidates',
        MagicMock(
            return_value=[
                SimpleNamespace(
                    content='The user was diagnosed with condition X.',
                    evidence_quotes=['I was diagnosed with condition X'],
                    speaker_label='SPEAKER_00',
                    speaker_scope='session-local',
                    about='the user',
                    risk_flags=[],
                    archive_class='general',
                )
            ]
        ),
    )

    process_conversation.process_conversation('uid', 'en', input_conversation)

    # Nothing is written or retracted for the source ...
    memory_service.replace_conversation_memories.assert_not_called()
    # ... and the effects sequenced after extraction still ran.
    assert '_save_action_items' in {getattr(call.args[1], '__name__', '') for call in submitted.call_args_list}


def test_finalization_survives_an_unavailable_memory_extractor(monkeypatch):
    """Regression: an LLM invoke failure inside canonical extraction (prod:
    openai.APITimeoutError -> WorkingObservationExtractionError) propagated out
    of finalization, so the conversation also lost its action items, goal
    progress, audio files and created webhook and the caller returned 500. A
    provider that did not answer is a verdict on the memories only."""
    from models.transcript_segment import TranscriptSegment
    from models.memory_contracts import WorkingObservationExtractionError

    completed_conversation = Conversation(
        id='conversation-extractor-unavailable',
        created_at=datetime(2026, 7, 21, tzinfo=timezone.utc),
        started_at=datetime(2026, 7, 21, tzinfo=timezone.utc),
        finished_at=datetime(2026, 7, 21, 0, 1, tzinfo=timezone.utc),
        source=ConversationSource.omi,
        structured=Structured(title='Title', overview='Overview'),
        transcript_segments=[
            TranscriptSegment(
                text='We discussed ordinary weekend plans and a grocery list.',
                speaker='SPEAKER_00',
                is_user=True,
                start=0.0,
                end=4.0,
            )
        ],
        status=ConversationStatus.completed,
        discarded=False,
    )

    memory_service = MagicMock()
    submitted = MagicMock()

    input_conversation = MagicMock()
    input_conversation.source = 'omi'
    input_conversation.get_person_ids.return_value = []

    monkeypatch.setattr(process_conversation, '_get_structured', lambda *a, **k: (MagicMock(), False))
    monkeypatch.setattr(process_conversation, '_get_conversation_obj', lambda *a, **k: completed_conversation)
    monkeypatch.setattr(process_conversation.lifecycle_service, 'persist_processed_conversation', lambda *a, **k: True)
    monkeypatch.setattr(process_conversation.lifecycle_service, 'create_completed_conversation', lambda *a, **k: True)
    monkeypatch.setattr(process_conversation, 'trigger_conversation_apps', lambda *a, **k: None)
    monkeypatch.setattr(process_conversation, 'submit_with_context', submitted)
    monkeypatch.setattr(process_conversation.conversations_db, 'update_conversation', lambda *a, **k: None)
    monkeypatch.setattr(process_conversation, 'MemoryService', lambda db_client: memory_service)
    monkeypatch.setattr(process_conversation.users_db, 'get_user_language_preference', lambda uid: 'en')
    monkeypatch.setattr(
        process_conversation,
        'extract_canonical_l1_memory_candidates',
        MagicMock(side_effect=WorkingObservationExtractionError("invoke")),
    )

    process_conversation.process_conversation('uid', 'en', input_conversation)

    # Prior memories are neither replaced nor retracted ...
    memory_service.replace_conversation_memories.assert_not_called()
    # ... and the effects sequenced after extraction still ran.
    assert '_save_action_items' in {getattr(call.args[1], '__name__', '') for call in submitted.call_args_list}


def test_custom_stt_conversation_without_llm_byok_key_runs_llm_work(monkeypatch):
    """Regression for #7690's revert: custom-STT users transcribe on their own
    provider, but their conversations must still get Omi summaries. The gate
    that skipped all LLM post-processing for a custom-STT conversation with no
    LLM BYOK key left those users with no title, overview, or memories."""
    completed_conversation = Conversation(
        id='conversation-custom-stt',
        created_at=datetime(2026, 7, 21, tzinfo=timezone.utc),
        started_at=datetime(2026, 7, 21, tzinfo=timezone.utc),
        finished_at=datetime(2026, 7, 21, 0, 1, tzinfo=timezone.utc),
        source=ConversationSource.omi,
        structured=Structured(title='Title', overview='Overview'),
        transcript_segments=[],
        status=ConversationStatus.completed,
        discarded=False,
        uses_custom_stt=True,
    )

    structured_calls = []
    monkeypatch.setattr(
        process_conversation, '_get_structured', lambda *a, **k: structured_calls.append(1) or (MagicMock(), False)
    )
    monkeypatch.setattr(process_conversation, '_get_conversation_obj', lambda *a, **k: completed_conversation)
    monkeypatch.setattr(process_conversation, 'trigger_conversation_apps', lambda *a, **k: None)
    monkeypatch.setattr(process_conversation, 'submit_with_context', MagicMock())
    # No LLM BYOK key: enrichment must run anyway, on Omi's bill.
    monkeypatch.setattr(process_conversation.users_db, 'is_byok_active', lambda _uid: False)

    process_conversation.process_conversation('uid', 'en', completed_conversation)

    assert structured_calls, 'LLM structuring was skipped for a custom-STT conversation'
    process_conversation.should_skip_omi_paid_postprocessing.assert_called()
    _, kwargs = process_conversation.should_skip_omi_paid_postprocessing.call_args
    assert kwargs.get('uses_custom_stt') is True


def test_custom_stt_conversation_with_llm_byok_key_runs_llm_work(monkeypatch):
    """A custom-STT user who brings their own LLM key keeps full enrichment."""
    completed_conversation = Conversation(
        id='conversation-custom-stt-byok',
        created_at=datetime(2026, 7, 21, tzinfo=timezone.utc),
        started_at=datetime(2026, 7, 21, tzinfo=timezone.utc),
        finished_at=datetime(2026, 7, 21, 0, 1, tzinfo=timezone.utc),
        source=ConversationSource.omi,
        structured=Structured(title='Title', overview='Overview'),
        transcript_segments=[],
        status=ConversationStatus.completed,
        discarded=False,
        uses_custom_stt=True,
    )

    input_conversation = MagicMock()
    input_conversation.source = 'omi'
    input_conversation.get_person_ids.return_value = []
    input_conversation.uses_custom_stt = True

    structured_calls = []
    monkeypatch.setattr(
        process_conversation, '_get_structured', lambda *a, **k: structured_calls.append(1) or (MagicMock(), False)
    )
    monkeypatch.setattr(process_conversation, '_get_conversation_obj', lambda *a, **k: completed_conversation)
    monkeypatch.setattr(process_conversation, 'trigger_conversation_apps', lambda *a, **k: None)
    monkeypatch.setattr(process_conversation, 'submit_with_context', MagicMock())
    monkeypatch.setattr(process_conversation.users_db, 'is_byok_active', lambda _uid: True)

    process_conversation.process_conversation('uid', 'en', input_conversation)

    assert structured_calls, 'LLM structuring was skipped despite an LLM BYOK key'


def test_custom_stt_exhausted_processing_budget_skips_llm_work(monkeypatch):
    """#7690 residual: custom-STT still hits the LLM processing gate. When that
    budget is exhausted, Omi-paid structuring must not run — without the
    #10962 blanket skip that removed summaries for every custom-STT user."""
    completed_conversation = Conversation(
        id='conversation-custom-stt-exhausted',
        created_at=datetime(2026, 7, 21, tzinfo=timezone.utc),
        started_at=datetime(2026, 7, 21, tzinfo=timezone.utc),
        finished_at=datetime(2026, 7, 21, 0, 1, tzinfo=timezone.utc),
        source=ConversationSource.omi,
        structured=Structured(title='Title', overview='Overview'),
        transcript_segments=[],
        status=ConversationStatus.processing,
        discarded=False,
        uses_custom_stt=True,
    )

    structured_calls = []
    monkeypatch.setattr(
        process_conversation, '_get_structured', lambda *a, **k: structured_calls.append(1) or (MagicMock(), False)
    )
    monkeypatch.setattr(process_conversation, 'should_skip_omi_paid_postprocessing', lambda *a, **k: True)

    persist = MagicMock(return_value=True)
    monkeypatch.setattr(process_conversation.lifecycle_service, 'persist_processed_conversation', persist)

    result = process_conversation.process_conversation('uid', 'en', completed_conversation)

    assert not structured_calls, 'LLM structuring ran after the processing budget was exhausted'
    assert result.status == ConversationStatus.completed
    persist.assert_called_once()


def test_custom_stt_exhausted_processing_budget_persists_live_capture(monkeypatch):
    """#23923: live /v4/listen?custom_stt=enabled captures enter processing with an
    empty Structured(). Exhausted monthly credits must durably persist a completed
    deterministic conversation and report owned persistence."""
    live_capture = Conversation(
        id='conv-custom-stt-live-23923',
        created_at=datetime(2026, 10, 30, tzinfo=timezone.utc),
        started_at=datetime(2026, 10, 30, tzinfo=timezone.utc),
        finished_at=datetime(2026, 10, 30, 0, 2, tzinfo=timezone.utc),
        source=ConversationSource.phone,
        structured=Structured(),
        transcript_segments=[
            TranscriptSegment(
                id='seg-1',
                text='Testing my own Deepgram key on exhausted free tier account',
                speaker='SPEAKER_00',
                speaker_id=0,
                is_user=True,
                start=0.0,
                end=4.0,
            )
        ],
        status=ConversationStatus.processing,
        discarded=False,
        deferred=True,
        summary_retryable=True,
        uses_custom_stt=True,
    )
    monkeypatch.setattr(process_conversation.funded_processing, 'enabled', lambda *_a, **_k: False)
    monkeypatch.setattr(process_conversation, 'should_skip_omi_paid_postprocessing', lambda *_a, **_k: True)
    monkeypatch.setattr(
        process_conversation,
        '_get_structured',
        MagicMock(side_effect=AssertionError('LLM structuring must not run')),
    )
    persist_mock = MagicMock(return_value=True)
    monkeypatch.setattr(process_conversation.lifecycle_service, 'persist_processed_conversation', persist_mock)

    owned: list[bool] = []
    dispositions = []
    result = process_conversation.process_conversation(
        'uid-live-23923',
        'en',
        live_capture,
        persistence_observer=owned.append,
        derived_effects_disposition_observer=dispositions.append,
    )

    assert result.status == ConversationStatus.completed
    assert result.discarded is False
    assert result.deferred is False
    assert result.summary_retryable is None
    assert result.structured.title == 'Testing my own Deepgram key on exhausted free'
    persist_mock.assert_called_once()
    payload = persist_mock.call_args.args[1]
    assert payload['status'] == ConversationStatus.completed
    assert payload['discarded'] is False
    assert payload['deferred'] is False
    assert payload['summary_retryable'] is None
    assert payload[process_conversation.TERMINAL_NO_DERIVED_EFFECTS_FIELD] is True
    assert payload['structured']['title'] == 'Testing my own Deepgram key on exhausted free'
    assert payload['transcript_segments'][0]['text'].startswith('Testing my own Deepgram key')
    assert owned == [True]
    assert dispositions == [process_conversation.DerivedEffectsDisposition.TERMINAL_NO_DERIVED_EFFECTS]


@pytest.mark.parametrize('initial_state', [ConversationProcessingState.local_pending, None])
def test_custom_stt_exhausted_processing_budget_clears_stale_processing_state_explicitly(monkeypatch, initial_state):
    """Clearing a real deserialized processing_state must write explicit None for merge=True,
    while an already-None processing_state remains omitted."""
    live_capture = Conversation(
        id='conv-custom-stt-processing-state',
        created_at=datetime(2026, 10, 30, tzinfo=timezone.utc),
        started_at=datetime(2026, 10, 30, tzinfo=timezone.utc),
        finished_at=datetime(2026, 10, 30, 0, 2, tzinfo=timezone.utc),
        source=ConversationSource.phone,
        structured=Structured(),
        transcript_segments=[
            TranscriptSegment(
                id='seg-ps-1',
                text='Clearing stale local pending processing state on custom STT completion',
                speaker='SPEAKER_00',
                speaker_id=0,
                is_user=True,
                start=0.0,
                end=3.0,
            )
        ],
        status=ConversationStatus.processing,
        processing_state=initial_state,
        discarded=False,
        uses_custom_stt=True,
    )
    monkeypatch.setattr(process_conversation.funded_processing, 'enabled', lambda *_a, **_k: False)
    monkeypatch.setattr(process_conversation, 'should_skip_omi_paid_postprocessing', lambda *_a, **_k: True)
    persist_mock = MagicMock(return_value=True)
    monkeypatch.setattr(process_conversation.lifecycle_service, 'persist_processed_conversation', persist_mock)

    result = process_conversation.process_conversation('uid-ps-23923', 'en', live_capture)

    assert result.processing_state is None
    persist_mock.assert_called_once()
    payload = persist_mock.call_args.args[1]
    if initial_state is not None:
        assert 'processing_state' in payload
        assert payload['processing_state'] is None
    else:
        assert 'processing_state' not in payload


def test_custom_stt_exhausted_processing_budget_persistence_failure_reports_false_and_skips_effects(monkeypatch):
    """When persist_processed_conversation returns False on the exhausted custom-STT path,
    persistence_observer receives False, derived_effects_disposition_observer receives
    TERMINAL_NO_DERIVED_EFFECTS, and no LLM, vector, or integration calls execute."""
    live_capture = Conversation(
        id='conv-custom-stt-persist-fail',
        created_at=datetime(2026, 10, 30, tzinfo=timezone.utc),
        started_at=datetime(2026, 10, 30, tzinfo=timezone.utc),
        finished_at=datetime(2026, 10, 30, 0, 2, tzinfo=timezone.utc),
        source=ConversationSource.phone,
        structured=Structured(),
        transcript_segments=[
            TranscriptSegment(
                id='seg-fail-1',
                text='Persistence lost during custom STT exhausted budget completion',
                speaker='SPEAKER_00',
                speaker_id=0,
                is_user=True,
                start=0.0,
                end=3.0,
            )
        ],
        status=ConversationStatus.processing,
        discarded=False,
        uses_custom_stt=True,
    )
    monkeypatch.setattr(process_conversation.funded_processing, 'enabled', lambda *_a, **_k: False)
    monkeypatch.setattr(process_conversation, 'should_skip_omi_paid_postprocessing', lambda *_a, **_k: True)
    persist_mock = MagicMock(return_value=False)
    monkeypatch.setattr(process_conversation.lifecycle_service, 'persist_processed_conversation', persist_mock)

    forbidden_llm = MagicMock(side_effect=AssertionError('LLM structuring must not run'))
    forbidden_vector = MagicMock(side_effect=AssertionError('vector upsert must not run'))
    forbidden_embedding = MagicMock(side_effect=AssertionError('embedding call must not run'))
    forbidden_integrations = MagicMock(side_effect=AssertionError('integration/app triggers must not run'))
    forbidden_memories = MagicMock(side_effect=AssertionError('memory extraction must not run'))
    monkeypatch.setattr(process_conversation, '_get_structured', forbidden_llm)
    monkeypatch.setattr(process_conversation, 'save_structured_vector', forbidden_vector)
    monkeypatch.setattr(process_conversation, 'generate_embedding', forbidden_embedding)
    monkeypatch.setattr(process_conversation, 'trigger_conversation_apps', forbidden_integrations)
    monkeypatch.setattr(process_conversation, 'extract_memories', forbidden_memories)

    owned: list[bool] = []
    dispositions = []
    process_conversation.process_conversation(
        'uid-fail-23923',
        'en',
        live_capture,
        persistence_observer=owned.append,
        derived_effects_disposition_observer=dispositions.append,
    )

    persist_mock.assert_called_once()
    assert owned == [False]
    assert dispositions == [process_conversation.DerivedEffectsDisposition.TERMINAL_NO_DERIVED_EFFECTS]
    forbidden_llm.assert_not_called()
    forbidden_vector.assert_not_called()
    forbidden_embedding.assert_not_called()
    forbidden_integrations.assert_not_called()
    forbidden_memories.assert_not_called()


def test_custom_stt_exhausted_processing_budget_reprocess_preserves_completed_summary(monkeypatch):
    """Reprocessing an already-completed enriched custom-STT conversation after
    monthly credits run out must not overwrite its stored summary with a placeholder."""
    from utils.conversations.processing_trigger import ProcessingTrigger
    from utils.conversations.summary_delivery import PROCESS_CONTEXT

    enriched = Conversation(
        id='conv-custom-stt-enriched',
        created_at=datetime(2026, 10, 30, tzinfo=timezone.utc),
        started_at=datetime(2026, 10, 30, tzinfo=timezone.utc),
        finished_at=datetime(2026, 10, 30, 0, 2, tzinfo=timezone.utc),
        source=ConversationSource.omi,
        structured=Structured(title='Sprint retrospective', overview='Detailed notes from earlier funded run'),
        transcript_segments=[],
        status=ConversationStatus.completed,
        discarded=False,
        uses_custom_stt=True,
    )
    monkeypatch.setattr(process_conversation.funded_processing, 'enabled', lambda *_a, **_k: False)
    monkeypatch.setattr(process_conversation, 'should_skip_omi_paid_postprocessing', lambda *_a, **_k: True)
    persist_mock = MagicMock(return_value=True)
    monkeypatch.setattr(process_conversation.lifecycle_service, 'persist_processed_conversation', persist_mock)

    owned: list[bool] = []
    dispositions = []
    context = {'sync_hold': True, 'hold_outcome': 'max_hold'}
    token = PROCESS_CONTEXT.set(context)
    try:
        result = process_conversation.process_conversation(
            'uid-reprocess-23923',
            'en',
            enriched,
            trigger=ProcessingTrigger.USER_REPROCESS,
            persistence_observer=owned.append,
            derived_effects_disposition_observer=dispositions.append,
        )
    finally:
        PROCESS_CONTEXT.reset(token)

    assert result is enriched
    assert result.structured.title == 'Sprint retrospective'
    assert result.structured.overview == 'Detailed notes from earlier funded run'
    assert context['hold_budget_denied_at_max'] is True
    persist_mock.assert_not_called()
    assert owned == [False]
    assert dispositions == [process_conversation.DerivedEffectsDisposition.TERMINAL_NO_DERIVED_EFFECTS]


@pytest.mark.parametrize(
    'fence_kwargs',
    [
        {'smart_merge_refresh': ('merge-1', 1)},
        {'capture_group_refresh_fence': ('group-1', 1, 'res-1')},
    ],
)
def test_custom_stt_exhausted_processing_budget_refresh_fence_skips_persist_and_marks_max_hold(
    monkeypatch, fence_kwargs
):
    """Under smart_merge_refresh or capture_group_refresh_fence, an exhausted custom-STT row
    must not overwrite the fenced refresh with a transcript-only completed row."""
    from utils.conversations.summary_delivery import PROCESS_CONTEXT

    live_capture = Conversation(
        id='conv-custom-stt-refresh-fence',
        created_at=datetime(2026, 10, 30, tzinfo=timezone.utc),
        started_at=datetime(2026, 10, 30, tzinfo=timezone.utc),
        finished_at=datetime(2026, 10, 30, 0, 2, tzinfo=timezone.utc),
        source=ConversationSource.phone,
        structured=Structured(),
        transcript_segments=[],
        status=ConversationStatus.processing,
        discarded=False,
        uses_custom_stt=True,
    )
    monkeypatch.setattr(process_conversation.funded_processing, 'enabled', lambda *_a, **_k: False)
    monkeypatch.setattr(process_conversation, 'should_skip_omi_paid_postprocessing', lambda *_a, **_k: True)
    persist_mock = MagicMock(return_value=True)
    monkeypatch.setattr(process_conversation.lifecycle_service, 'persist_processed_conversation', persist_mock)

    owned: list[bool] = []
    dispositions = []
    context = {'sync_hold': True, 'hold_outcome': 'max_hold'}
    token = PROCESS_CONTEXT.set(context)
    try:
        result = process_conversation.process_conversation(
            'uid-fence-23923',
            'en',
            live_capture,
            persistence_observer=owned.append,
            derived_effects_disposition_observer=dispositions.append,
            **fence_kwargs,
        )
    finally:
        PROCESS_CONTEXT.reset(token)

    assert result is live_capture
    persist_mock.assert_not_called()
    assert owned == [False]
    assert dispositions == [process_conversation.DerivedEffectsDisposition.TERMINAL_NO_DERIVED_EFFECTS]
    assert context['hold_budget_denied_at_max'] is True


@pytest.mark.parametrize('deferred', [False, True])
def test_custom_stt_exhausted_processing_budget_skips_summary_vector_paid_calls(monkeypatch, deferred):
    """#7690/#23923: summary-vector indexing must not invoke Omi-paid embeddings or
    structured metadata extraction on an exhausted custom-STT conversation."""
    from utils.metrics import OMI_CONVERSATION_SUMMARY_VECTOR_UPSERTS_TOTAL as metric

    conversation = Conversation(
        id='conv-custom-stt-vector-skip',
        created_at=datetime(2026, 10, 30, tzinfo=timezone.utc),
        started_at=datetime(2026, 10, 30, tzinfo=timezone.utc),
        finished_at=datetime(2026, 10, 30, 0, 1, tzinfo=timezone.utc),
        source=ConversationSource.phone,
        structured=Structured(title='Recording'),
        transcript_segments=[],
        status=ConversationStatus.completed,
        discarded=False,
        uses_custom_stt=True,
        processing_deferred=deferred,
    )
    monkeypatch.setattr(process_conversation, 'should_skip_omi_paid_postprocessing', lambda *_a, **_k: True)
    forbidden = MagicMock(side_effect=AssertionError('paid vector/LLM metadata call must not run'))
    monkeypatch.setattr(process_conversation, 'generate_embedding', forbidden)
    monkeypatch.setattr(process_conversation, 'retrieve_metadata_fields_from_structured', forbidden)
    monkeypatch.setattr(process_conversation, 'upsert_vector2', forbidden)

    outcomes = ('skipped_processing_deferred', 'skipped_custom_stt_budget_exhausted')
    before = {outcome: metric.labels(outcome=outcome)._value.get() for outcome in outcomes}
    assert process_conversation.save_structured_vector('uid-vec-23923', conversation) is False
    expected = 'skipped_processing_deferred' if deferred else 'skipped_custom_stt_budget_exhausted'
    for outcome in outcomes:
        assert metric.labels(outcome=outcome)._value.get() == before[outcome] + int(outcome == expected)
    forbidden.assert_not_called()


def _ledger_gate_conversation(conversation_id: str) -> Conversation:
    return Conversation(
        id=conversation_id,
        created_at=datetime(2026, 8, 25, tzinfo=timezone.utc),
        started_at=datetime(2026, 8, 25, tzinfo=timezone.utc),
        finished_at=datetime(2026, 8, 25, 0, 1, tzinfo=timezone.utc),
        source=ConversationSource.omi,
        language='en',
        structured=Structured(title='t', overview='o'),
        transcript_segments=[
            TranscriptSegment(
                id='seg-1',
                text=(
                    'hello there, this is a transcript segment with enough owner speech '
                    'to clear the memory admission floor and reach the extraction boundary '
                    'for the writer-mode admission tests that follow it here'
                ),
                speaker='SPEAKER_00',
                speaker_id=0,
                is_user=True,
                start=0.0,
                end=1.0,
            )
        ],
        status=ConversationStatus.processing,
    )


def test_ledger_writer_mode_skips_eager_extraction(monkeypatch):
    """A cut-over (ledger writer mode) user must not pay for per-conversation
    L1 extraction: the compatibility write would be refused by writer admission
    after the model call was already spent, failing finalization. The daily
    sweep owns memory formation for those users, so the public boundary
    returns before parity capture or any model work."""
    import sys

    from models.memory_apply import WriterMode

    memory_system_stub = sys.modules['utils.memory.memory_system']
    monkeypatch.setattr(
        memory_system_stub,
        'ensure_canonical_apply_control_state',
        lambda uid, *, db_client: SimpleNamespace(writer_mode=WriterMode.ledger),
        raising=False,
    )
    inner = MagicMock(side_effect=AssertionError('extraction must not run under ledger writer mode'))
    monkeypatch.setattr(process_conversation, '_extract_memories_inner', inner)
    admitted = []

    class _MemoryService:
        def __init__(self, *, db_client):
            pass

        def ensure_canonical_mutation_ready(self, uid):
            admitted.append(uid)

    monkeypatch.setattr(process_conversation, 'MemoryService', _MemoryService)

    process_conversation.extract_memories('uid-ledger', _ledger_gate_conversation('conv-ledger'))

    assert admitted == ['uid-ledger']
    inner.assert_not_called()


def test_canonical_provider_degradation_emits_bounded_finalization_reason(monkeypatch):
    recorded = []
    monkeypatch.setattr(process_conversation, 'record_finalization_failure', recorded.append)
    monkeypatch.setattr(process_conversation, 'record_fallback', lambda **_fields: None)

    result = process_conversation._canonical_extraction_unavailable(
        SimpleNamespace(id='conversation-1'),
        process_conversation.PATH_CANONICAL,
        RuntimeError('private provider response'),
    )

    assert result.count == 0
    assert recorded == [process_conversation.FinalizationFailureReason.provider]


def test_memory_capability_fence_precedes_sweep_owned_writer_short_circuit(monkeypatch):
    sweep_mode = MagicMock(side_effect=AssertionError('writer mode must not bypass static capability admission'))
    monkeypatch.setattr(process_conversation, '_sweep_owned_writer_mode', sweep_mode)

    class _MemoryService:
        def __init__(self, *, db_client):
            pass

        def ensure_canonical_mutation_ready(self, uid):
            raise RuntimeError('static memory admission failed')

    monkeypatch.setattr(process_conversation, 'MemoryService', _MemoryService)

    with pytest.raises(RuntimeError, match='static memory admission failed'):
        process_conversation.extract_memories('uid-ledger', _ledger_gate_conversation('conv-ledger'))

    sweep_mode.assert_not_called()


def test_compatibility_writer_mode_still_runs_eager_extraction(monkeypatch):
    import sys

    from models.memory_apply import WriterMode

    memory_system_stub = sys.modules['utils.memory.memory_system']
    monkeypatch.setattr(
        memory_system_stub,
        'ensure_canonical_apply_control_state',
        lambda uid, *, db_client: SimpleNamespace(writer_mode=WriterMode.compatibility),
        raising=False,
    )
    inner = MagicMock(
        return_value=process_conversation.ConversationMemoryExtractionResult(
            count=0, source='transcription', path='canonical'
        )
    )
    monkeypatch.setattr(process_conversation, '_extract_memories_inner', inner)

    process_conversation.extract_memories('uid-compat', _ledger_gate_conversation('conv-compat'))

    inner.assert_called_once()


def test_unreadable_writer_mode_preserves_legacy_extraction(monkeypatch):
    import sys

    memory_system_stub = sys.modules['utils.memory.memory_system']

    def unavailable(uid, *, db_client):
        raise RuntimeError('control state unreadable')

    monkeypatch.setattr(memory_system_stub, 'ensure_canonical_apply_control_state', unavailable, raising=False)
    inner = MagicMock(
        return_value=process_conversation.ConversationMemoryExtractionResult(
            count=0, source='transcription', path='canonical'
        )
    )
    monkeypatch.setattr(process_conversation, '_extract_memories_inner', inner)

    process_conversation.extract_memories('uid-err', _ledger_gate_conversation('conv-err'))

    inner.assert_called_once()


@pytest.mark.parametrize(
    'discarded, structured, outcome',
    [(True, True, 'skipped_discarded'), (False, False, 'skipped_no_structured'), (False, True, 'success')],
)
def test_summary_vector_outcomes(monkeypatch, discarded, structured, outcome):
    from utils.metrics import OMI_CONVERSATION_SUMMARY_VECTOR_UPSERTS_TOTAL as metric

    conversation = MagicMock(discarded=discarded, structured=MagicMock() if structured else None)
    embed = MagicMock(return_value=[0.1])
    upsert = MagicMock(return_value=True)
    monkeypatch.setattr(process_conversation, 'generate_embedding', embed)
    monkeypatch.setattr(process_conversation, 'upsert_vector2', upsert)
    before = metric.labels(outcome=outcome)._value.get()
    assert process_conversation.save_structured_vector('uid', conversation) is (outcome == 'success')
    assert metric.labels(outcome=outcome)._value.get() == before + 1
    assert embed.call_count == upsert.call_count == (1 if outcome == 'success' else 0)


@pytest.mark.parametrize('discarded, structured', [(False, True), (True, True), (False, False)])
def test_summary_vector_update_only_keeps_metadata_semantics(monkeypatch, discarded, structured):
    conversation = MagicMock(discarded=discarded, structured=MagicMock() if structured else None)
    embed = MagicMock()
    upsert = MagicMock()
    update = MagicMock()
    monkeypatch.setattr(process_conversation, 'generate_embedding', embed)
    monkeypatch.setattr(process_conversation, 'upsert_vector2', upsert)
    monkeypatch.setattr(process_conversation, 'update_vector_metadata', update)
    assert process_conversation.save_structured_vector('uid', conversation, update_only=True)
    embed.assert_not_called()
    upsert.assert_not_called()
    update.assert_called_once()


def test_lazy_worker_uses_settled_notes_without_regenerating_them(monkeypatch):
    from utils.conversations import lazy_enrichment

    completed = MagicMock()
    completed.get_person_ids.return_value = []
    completed.model_dump.return_value = {'structured': {'title': 'settled'}, 'transcript_segments': []}
    row = {'id': 'c', 'status': 'completed'}
    monkeypatch.setattr(lazy_enrichment, 'deserialize_conversation', lambda _: completed)
    monkeypatch.setattr(lazy_enrichment.conversations_db, 'get_conversation', lambda *a: row)
    monkeypatch.setattr(lazy_enrichment, 'deleted_ids', lambda uid, ids: set())
    memory, tasks, vectors, notes = MagicMock(), MagicMock(), MagicMock(return_value=True), MagicMock()
    monkeypatch.setattr(process_conversation, 'extract_memories', memory)
    monkeypatch.setattr(process_conversation, '_save_action_items', tasks)
    monkeypatch.setattr(process_conversation, 'save_structured_vector', vectors)
    monkeypatch.setattr(process_conversation, '_get_structured', notes)
    monkeypatch.setattr(
        lazy_enrichment.conversations_db,
        'record_demand_enrichment_checkpoint',
        lambda uid, cid, digest: row.update({lazy_enrichment.CHECKPOINT: digest}),
    )
    lazy_enrichment.enrich_settled('uid', 'c', 'en')
    lazy_enrichment.enrich_settled('uid', 'c', 'en')
    memory.assert_called_once()
    assert memory.call_args.args == ('uid', completed)
    assert memory.call_args.kwargs['effect_source'] == process_conversation.UndeletedConversation(completed.id)
    tasks.assert_called_once()
    vectors.assert_called_once()
    notes.assert_not_called()


@pytest.mark.parametrize('late_dispatch', [False, True])
def test_held_budget_denial_never_reports_superseded_persistence(monkeypatch, late_dispatch):
    from utils.conversations.summary_delivery import PROCESS_CONTEXT
    from utils.sync.processing_hold import ProcessingDeferred

    completed = Conversation(
        id='c',
        status=ConversationStatus.completed,
        source=ConversationSource.omi,
        created_at=datetime(2026, 7, 14, tzinfo=timezone.utc),
        started_at=datetime(2026, 7, 14, tzinfo=timezone.utc),
        finished_at=datetime(2026, 7, 14, 0, 1, tzinfo=timezone.utc),
        structured=Structured(title='Prior notes', overview='Previous revision'),
        transcript_segments=[],
    )
    monkeypatch.setattr(process_conversation.funded_processing, 'enabled', lambda *_: True)
    monkeypatch.setattr(process_conversation.funded_processing, 'processing_allowed', lambda *_: False)
    observer = MagicMock()
    token = PROCESS_CONTEXT.set({'sync_hold': True})
    try:
        with pytest.raises(ProcessingDeferred, match='processing_budget'):
            if late_dispatch:

                @process_conversation._preserve_capture_on_budget_denial
                def dispatch(*a, **kw):
                    raise HTTPException(402, detail={'error': 'cloud_admission_refused'})

                dispatch('uid', 'en', completed, persistence_observer=observer)
            else:
                process_conversation.process_conversation('uid', 'en', completed, persistence_observer=observer)
    finally:
        PROCESS_CONTEXT.reset(token)
    observer.assert_not_called()
    assert completed.structured.overview == 'Previous revision'


def test_held_budget_denial_at_max_hold_is_terminal(monkeypatch):
    from utils.conversations.summary_delivery import PROCESS_CONTEXT

    completed = Conversation(
        id='c',
        status=ConversationStatus.completed,
        source=ConversationSource.omi,
        created_at=datetime(2026, 7, 14, tzinfo=timezone.utc),
        started_at=datetime(2026, 7, 14, tzinfo=timezone.utc),
        finished_at=datetime(2026, 7, 14, 0, 1, tzinfo=timezone.utc),
        structured=Structured(title='Prior notes', overview='Previous revision'),
        transcript_segments=[],
    )
    monkeypatch.setattr(process_conversation.funded_processing, 'enabled', lambda *_: True)
    monkeypatch.setattr(process_conversation.funded_processing, 'processing_allowed', lambda *_: False)
    observer = MagicMock()
    context = {'sync_hold': True, 'hold_outcome': 'max_hold'}
    token = PROCESS_CONTEXT.set(context)
    try:
        result = process_conversation.process_conversation('uid', 'en', completed, persistence_observer=observer)
    finally:
        PROCESS_CONTEXT.reset(token)

    assert result is completed
    assert context['hold_budget_denied_at_max']
    observer.assert_called_once_with(False)
    assert completed.structured.overview == 'Previous revision'


@pytest.mark.parametrize('late_dispatch', [False, True])
def test_held_raw_budget_denial_preserves_backlog_choice_authority(monkeypatch, late_dispatch):
    from utils.conversations.summary_delivery import PROCESS_CONTEXT

    raw = Conversation(
        id='c',
        status=ConversationStatus.processing,
        source=ConversationSource.omi,
        created_at=datetime(2026, 7, 14, tzinfo=timezone.utc),
        started_at=datetime(2026, 7, 14, tzinfo=timezone.utc),
        finished_at=datetime(2026, 7, 14, 0, 1, tzinfo=timezone.utc),
        structured=Structured(),
        transcript_segments=[],
    )
    stored = raw.model_copy(update={'processing_deferred': True})
    store = MagicMock(return_value=(stored, True))
    monkeypatch.setattr(process_conversation, '_store_budget_waiting', store)
    monkeypatch.setattr(process_conversation.funded_processing, 'enabled', lambda *_: True)
    monkeypatch.setattr(process_conversation.funded_processing, 'processing_allowed', lambda *_: False)
    observer = MagicMock()
    token = PROCESS_CONTEXT.set({'sync_hold': True})
    try:
        if late_dispatch:

            @process_conversation._preserve_capture_on_budget_denial
            def dispatch(*a, **kw):
                raise HTTPException(402, detail={'error': 'cloud_admission_refused'})

            result = dispatch('uid', 'en', raw, persistence_observer=observer)
        else:
            result = process_conversation.process_conversation('uid', 'en', raw, persistence_observer=observer)
    finally:
        PROCESS_CONTEXT.reset(token)
    assert result.processing_deferred
    store.assert_called_once()
    observer.assert_called_once_with(True)


@pytest.fixture(autouse=True)
def _isolated_relevance_policy(monkeypatch):
    # This legacy model/input fixture has no episode or neighbor database.
    monkeypatch.setenv('CONVERSATION_OCCASION_RELEVANCE_ENABLED', 'false')


def test_builtin_preference_runs_on_new_conversation_without_install_then_clear_stops_it():
    from utils.default_summary_template import DEFAULT_SUMMARY_APP_ID

    _setup_trigger_apps_mocks(preferred_app_id=DEFAULT_SUMMARY_APP_ID)
    first = _make_trigger_conversation()
    result, available, llm, usage, catalog = _trigger_apps_context()
    with available, llm, usage as record_usage, catalog as lookup:
        process_conversation.trigger_conversation_apps('user-builtin', first)
        assert [(item.app_id, item.content) for item in first.apps_results] == [
            (DEFAULT_SUMMARY_APP_ID, 'App result content')
        ]
        assert result.call_args.args[2].id == DEFAULT_SUMMARY_APP_ID
        lookup.assert_not_called()
        record_usage.assert_not_called()

        # A later conversation sees the cleared preference and must not run the default again.
        process_conversation.redis_db.get_user_preferred_app.return_value = None
        second = _make_trigger_conversation()
        process_conversation.trigger_conversation_apps('user-builtin', second)
        assert second.apps_results == []
        result.assert_called_once()
