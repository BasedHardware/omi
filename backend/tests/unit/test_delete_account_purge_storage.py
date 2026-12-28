"""Regression test for issue #5088 — account deletion must purge derived data outside Firestore.

Before the fix, _background_wipe_user_data only cleaned Twilio + Firestore, leaving the user's
Pinecone vectors and GCS conversation recordings behind. The wipe now enumerates IDs (before the
Firestore delete removes them) and purges Pinecone (conversations/memories/action-items/screen-
activity) + recordings, each backend isolated so a failure never blocks the Firestore wipe.

services.users.account_deletion binds its database/utils collaborators at import time
(``from database.X import Y``), so the fakes must be active before the module is exec'd. This is
the sanctioned Tier-2 "fake must precede import" case: see backend/docs/test_isolation.md and
testing/import_isolation.load_module_fresh.
"""

import os
from pathlib import Path
from unittest.mock import patch

import pytest
from testing.import_isolation import AutoMockModule, load_module_fresh, stub_modules
from tests.support.account_deletion_import_stubs import (
    account_deletion_holds_stub,
    account_deletion_plugin_holdback_stub,
    account_deletion_policy_stub,
)

_BACKEND = Path(__file__).resolve().parents[2]


def _pkg(name: str) -> AutoMockModule:
    m = AutoMockModule(name)
    m.__path__ = []  # behave as a package so dotted imports resolve against sys.modules stubs
    return m


@pytest.fixture(scope="module")
def users_service():
    """Load a fresh services.users.account_deletion against stubbed database/utils namespaces."""
    fakes = {
        "database": _pkg("database"),
        "database.directory": _pkg("database.directory"),
        "database.directory.wipe": AutoMockModule("database.directory.wipe"),
        "database.sync_jobs": AutoMockModule("database.sync_jobs"),
        "database.users": AutoMockModule("database.users"),
        "database.action_items": AutoMockModule("database.action_items"),
        "database.conversations": AutoMockModule("database.conversations"),
        "database.memories": AutoMockModule("database.memories"),
        "database.screen_activity": AutoMockModule("database.screen_activity"),
        "database.frame_requests": AutoMockModule("database.frame_requests"),
        "database.vector_db": AutoMockModule("database.vector_db"),
        "database.legal_holds": AutoMockModule("database.legal_holds"),
        "database.dev_api_key": AutoMockModule("database.dev_api_key"),
        "database.mcp_api_key": AutoMockModule("database.mcp_api_key"),
        "database.mcp_oauth": AutoMockModule("database.mcp_oauth"),
        "database.messaging": AutoMockModule("database.messaging"),
        "database.account_deletion_policy": account_deletion_policy_stub(),
        "database.account_deletion_operational_holds": account_deletion_holds_stub(),
        "database.account_deletion_plugin_holdback": account_deletion_plugin_holdback_stub(),
        "database.guarded_scan": AutoMockModule("database.guarded_scan"),
        "services.users.account_deletion_recheck": AutoMockModule("services.users.account_deletion_recheck"),
        "services.users.agent_vm_account_cleanup": AutoMockModule("services.users.agent_vm_account_cleanup"),
        "utils": _pkg("utils"),
        "utils.batch_pipeline": _pkg("utils.batch_pipeline"),
        "utils.batch_pipeline.deletion_restart": AutoMockModule("utils.batch_pipeline.deletion_restart"),
        "utils.sync": _pkg("utils.sync"),
        "utils.sync.cap_hold": AutoMockModule("utils.sync.cap_hold"),
        "utils.cloud_tasks": AutoMockModule("utils.cloud_tasks"),
        "utils.stripe": AutoMockModule("utils.stripe"),
        "utils.executors": AutoMockModule("utils.executors"),
        "utils.log_sanitizer": AutoMockModule("utils.log_sanitizer"),
        "utils.observability": _pkg("utils.observability"),
        "utils.observability.fallback": AutoMockModule("utils.observability.fallback"),
        "utils.integration_telemetry": AutoMockModule("utils.integration_telemetry"),
        "utils.other": _pkg("utils.other"),
        "utils.other.chat_file": AutoMockModule("utils.other.chat_file"),
        "utils.other.endpoints": AutoMockModule("utils.other.endpoints"),
        "utils.other.lake_wipe": AutoMockModule("utils.other.lake_wipe"),
        "utils.other.storage": AutoMockModule("utils.other.storage"),
        "utils.memory": _pkg("utils.memory"),
        "utils.memory.canonical_memory_adapter": AutoMockModule("utils.memory.canonical_memory_adapter"),
        "utils.memory.memory_service": AutoMockModule("utils.memory.memory_service"),
        "utils.memory.memory_system": AutoMockModule("utils.memory.memory_system"),
        "utils.retrieval": _pkg("utils.retrieval"),
        "utils.retrieval.frame_request_storage": AutoMockModule("utils.retrieval.frame_request_storage"),
        "utils.twilio_service": AutoMockModule("utils.twilio_service"),
    }
    with stub_modules(fakes):
        module = load_module_fresh(
            "services.users.account_deletion",
            os.path.join(str(_BACKEND), "services", "users", "account_deletion.py"),
        )
        yield module


def _purge_patches(users_service, **overrides):
    """Patch every purge collaborator on the users service. overrides set return_value/side_effect."""
    enumerators = {
        "get_conversation_ids": ["c1", "c2"],
        "_historical_memory_ids": ["m1"],
        "get_action_item_ids": ["a1", "a2"],
        "get_screen_activity_ids": ["s1"],
    }
    patchers = {}
    # create=True: some collaborators are pulled into account_deletion.py via `from database.users import *`,
    # which doesn't bind names on the stubbed module, so the attribute may not pre-exist here.
    for name, ids in enumerators.items():
        patchers[name] = patch.object(
            users_service, name, create=True, **(overrides.get(name) or {"return_value": ids})
        )
    for name in (
        "delete_conversation_vectors_batch",
        "delete_transcript_chunk_vectors_batch",
        "delete_memory_vectors_batch",
        "delete_action_item_vectors_batch",
        "delete_screen_activity_vectors",
        "delete_all_conversation_recordings",
        "delete_user_caller_ids",
    ):
        patchers[name] = patch.object(users_service, name, create=True, **(overrides.get(name) or {}))
    patchers['purge_user_conversation_index'] = patch.object(
        users_service,
        'purge_user_conversation_index',
        create=True,
        **(overrides.get('purge_user_conversation_index') or {}),
    )
    patchers["delete_user_data"] = patch.object(
        users_service.users_db,
        "delete_user_data",
        create=True,
        **(overrides.get("delete_user_data") or {"return_value": {"status": "ok"}}),
    )
    patchers['cancel_subscription_for_account_deletion'] = patch.object(
        users_service,
        '_cancel_subscription_for_account_deletion',
        **(overrides.get('cancel_subscription_for_account_deletion') or {}),
    )
    patchers['mark_user_deletion_wipe_completed'] = patch.object(
        users_service.users_db,
        'mark_user_deletion_wipe_completed',
        create=True,
        **(overrides.get('mark_user_deletion_wipe_completed') or {}),
    )
    started = {name: p.start() for name, p in patchers.items()}
    return patchers, started


def _stop(patchers):
    for p in patchers.values():
        p.stop()


def test_purge_runs_all_backends_before_firestore_wipe(users_service):
    patchers, m = _purge_patches(users_service)
    try:
        users_service.background_wipe_user_data("uid1")
    finally:
        _stop(patchers)

    # Pinecone: one batched call per namespace (no per-item loop to abandon on a transient failure)
    m["delete_conversation_vectors_batch"].assert_called_once_with("uid1", ["c1", "c2"], bypass_kill_switch=True)
    m["delete_memory_vectors_batch"].assert_called_once_with("uid1", ["m1"], bypass_kill_switch=True)
    m["delete_action_item_vectors_batch"].assert_called_once_with("uid1", ["a1", "a2"], bypass_kill_switch=True)
    m["delete_screen_activity_vectors"].assert_called_once_with("uid1", ["s1"], bypass_kill_switch=True)
    # GCS + Firestore
    m["delete_all_conversation_recordings"].assert_called_once_with("uid1")
    m["delete_user_data"].assert_called_once_with("uid1", preserved_plugin_app_ids=frozenset())
    m['purge_user_conversation_index'].assert_called_once_with('uid1')
    m['cancel_subscription_for_account_deletion'].assert_called_once_with('uid1')


def test_grace_admission_receipt_does_not_skip_final_billing_verification(users_service):
    users_service.deletion_marker_db.read_account_deletion_marker.return_value = {'grace_actions_complete': True}
    patchers, m = _purge_patches(users_service)
    try:
        users_service.background_wipe_user_data('uid1')
    finally:
        _stop(patchers)

    users_service.deletion_marker_db.read_account_deletion_marker.assert_not_called()
    m['cancel_subscription_for_account_deletion'].assert_called_once_with('uid1')


def test_typesense_failure_keeps_wipe_incomplete_and_retryable(users_service):
    patchers, m = _purge_patches(
        users_service, purge_user_conversation_index={'side_effect': RuntimeError('typesense down')}
    )
    try:
        result = users_service.background_wipe_user_data('uid1')
    finally:
        _stop(patchers)

    assert result is False
    m['delete_user_data'].assert_called_once_with('uid1', preserved_plugin_app_ids=frozenset())
    users_service.users_db.mark_user_deletion_wipe_completed.assert_not_called()
    users_service.users_db.mark_user_deletion_wipe_failed.assert_called_once_with('uid1')


def test_typesense_wrapper_requires_verified_purge(users_service, monkeypatch):
    calls = []

    def fail_if_unverified(uid, *, raise_on_failure=False):
        calls.append((uid, raise_on_failure))
        if raise_on_failure:
            raise RuntimeError('typesense down')
        return 0

    fake_typesense = AutoMockModule('utils.conversations.typesense_index')
    fake_typesense.purge_user_conversation_index = fail_if_unverified
    with stub_modules(
        {
            'utils.conversations': _pkg('utils.conversations'),
            'utils.conversations.typesense_index': fake_typesense,
        }
    ):
        with pytest.raises(RuntimeError, match='typesense down'):
            users_service.purge_user_conversation_index('uid1')

    assert calls == [('uid1', True)]


def test_id_enumeration_happens_before_firestore_wipe(users_service):
    # Enumerators must run before delete_user_data removes the docs that hold the IDs.
    order = []
    patchers, m = _purge_patches(
        users_service,
        get_conversation_ids={"side_effect": lambda uid: order.append("enumerate") or ["c1"]},
        delete_user_data={"side_effect": lambda uid, **_kw: order.append("wipe")},
    )
    try:
        users_service.background_wipe_user_data("uid1")
    finally:
        _stop(patchers)
    # Conversation IDs feed the conversation-vector, transcript-vector, and
    # permanent-photo pixel inventories. All three snapshots must finish
    # before the recursive Firestore wipe removes their source documents.
    assert order == ["enumerate", "enumerate", "enumerate", "wipe"], order


def test_pinecone_failure_does_not_block_recordings_or_firestore_wipe(users_service):
    patchers, m = _purge_patches(
        users_service, delete_conversation_vectors_batch={"side_effect": Exception("pinecone down")}
    )
    try:
        users_service.background_wipe_user_data("uid1")
    finally:
        _stop(patchers)
    # required vector purge failures must block the irreversible Firestore wipe.
    m["delete_memory_vectors_batch"].assert_called_once()
    m["delete_all_conversation_recordings"].assert_called_once_with("uid1")
    m["delete_user_data"].assert_not_called()


def test_gcs_failure_blocks_firestore_wipe(users_service):
    patchers, m = _purge_patches(
        users_service, delete_all_conversation_recordings={"side_effect": Exception("gcs down")}
    )
    try:
        users_service.background_wipe_user_data("uid1")
    finally:
        _stop(patchers)
    m["delete_all_conversation_recordings"].assert_called_once_with("uid1")  # purge was wired + attempted
    m["delete_user_data"].assert_not_called()


def test_speech_profile_duration_failure_blocks_wipe_completion(users_service):
    patchers, collaborators = _purge_patches(users_service)
    try:
        with patch.object(
            users_service.redis_db, 'delete_speech_profile_duration', side_effect=RuntimeError('cache unavailable')
        ) as delete_duration:
            assert users_service.background_wipe_user_data('uid1') is False
            delete_duration.assert_called_once_with('uid1')
        collaborators['delete_user_data'].assert_not_called()
        collaborators['mark_user_deletion_wipe_completed'].assert_not_called()
    finally:
        _stop(patchers)


def test_account_redis_key_failure_blocks_wipe_completion(users_service):
    patchers, collaborators = _purge_patches(users_service)
    try:
        with patch.object(
            users_service.account_redis_keys, 'delete_account_keys', side_effect=RuntimeError('cache unavailable')
        ) as delete_keys:
            assert users_service.background_wipe_user_data('uid1') is False
            delete_keys.assert_called_once()
        collaborators['delete_user_data'].assert_not_called()
    finally:
        _stop(patchers)


def test_enumeration_failure_is_isolated(users_service):
    patchers, m = _purge_patches(users_service, get_conversation_ids={"side_effect": Exception("firestore read error")})
    try:
        users_service.background_wipe_user_data("uid1")
    finally:
        _stop(patchers)
    # conversation enumeration is a required purge input, so it blocks the irreversible wipe.
    m["delete_memory_vectors_batch"].assert_called_once_with("uid1", ["m1"], bypass_kill_switch=True)
    m["delete_all_conversation_recordings"].assert_called_once_with("uid1")
    m["delete_user_data"].assert_not_called()
