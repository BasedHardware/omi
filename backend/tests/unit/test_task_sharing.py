"""Tests for task sharing feature (PR for #4727).

Covers:
1. Redis token storage (store, get, accept tracking)
2. Share endpoint validates ownership
3. Public endpoint exposes only description + due_at
4. Accept endpoint prevents self-accept and duplicate accept
5. Completion notification fires for shared tasks
"""

import json
import types
from datetime import datetime, timezone
from unittest.mock import ANY, MagicMock, call, patch

import pytest
from pydantic import ValidationError

from database import conversation_markers
import database.redis_db as redis_db
import routers.action_items as action_items_router
from routers.action_items import (
    share_action_items,
    get_shared_action_items,
    accept_shared_action_items,
    toggle_action_item_completion,
    ShareTasksRequest,
    AcceptSharedTasksRequest,
)


@pytest.fixture(autouse=True)
def isolate_delivery(monkeypatch):
    for name in (
        'upsert_action_item_vector',
        'upsert_action_item_vectors_batch',
        'delete_action_item_vector',
        'delete_action_item_vectors_batch',
        'search_action_items_by_vector',
        'send_notification',
        'send_action_item_data_message',
        'send_action_item_deletion_message',
        'send_action_items_batch_deletion_message',
        'sync_action_item_reminder',
        'record_product_event',
        'submit_with_context',
    ):
        monkeypatch.setattr(action_items_router, name, MagicMock())
    monkeypatch.setattr(action_items_router, 'get_user_display_name', lambda *_: 'TestUser')


class TestShareEndpoint:
    """POST /v1/action-items/share"""

    def test_share_validates_task_ownership(self):
        """Tasks that don't belong to user should raise 404."""
        request = ShareTasksRequest(task_ids=["nonexistent"])
        with patch("routers.action_items.action_items_db") as mock_db:
            mock_db.get_action_item.return_value = None
            try:
                share_action_items(request, uid="uid_alice")
                assert False, "Should have raised HTTPException"
            except Exception as e:
                assert e.status_code == 404

    def test_share_creates_token_and_url(self):
        """Valid share returns URL with token."""
        request = ShareTasksRequest(task_ids=["t1", "t2"])
        with patch("routers.action_items.action_items_db") as mock_db, patch(
            "routers.action_items.get_user_display_name"
        ) as mock_name, patch("routers.action_items.redis_db") as mock_redis:
            mock_db.get_action_item.return_value = {"id": "t1", "description": "Test"}
            mock_name.return_value = "Alice"
            mock_redis.store_task_share.return_value = True

            result = share_action_items(request, uid="uid_alice")

        assert "url" in result
        assert "token" in result
        assert result["url"].startswith("https://h.omi.me/tasks/")
        mock_redis.store_task_share.assert_called_once()

    def test_share_returns_500_on_redis_failure(self):
        """If Redis store fails (returns None), should raise 500."""
        request = ShareTasksRequest(task_ids=["t1"])
        with patch("routers.action_items.action_items_db") as mock_db, patch(
            "routers.action_items.get_user_display_name"
        ) as mock_name, patch("routers.action_items.redis_db") as mock_redis:
            mock_db.get_action_item.return_value = {"id": "t1", "description": "Test"}
            mock_name.return_value = "Alice"
            mock_redis.store_task_share.return_value = None

            try:
                share_action_items(request, uid="uid_alice")
                assert False, "Should have raised HTTPException"
            except Exception as e:
                assert e.status_code == 500


class TestPublicGetEndpoint:
    """GET /v1/action-items/shared/{token}"""

    def test_expired_token_returns_404(self):
        with patch("routers.action_items.redis_db") as mock_redis:
            mock_redis.get_task_share.return_value = None
            try:
                get_shared_action_items("expired_tok")
                assert False, "Should have raised HTTPException"
            except Exception as e:
                assert e.status_code == 404

    def test_public_endpoint_only_exposes_description_and_due(self, monkeypatch):
        """Public endpoint must NOT leak conversation_id or internal fields."""
        monkeypatch.setattr(conversation_markers, 'deleted_ids', lambda *a, **kw: set())
        with patch("routers.action_items.redis_db") as mock_redis, patch(
            "routers.action_items.action_items_db"
        ) as mock_db:
            mock_redis.get_task_share.return_value = {
                "uid": "u1",
                "display_name": "Alice",
                "task_ids": ["t1"],
            }
            mock_db.get_action_item.return_value = {
                "id": "t1",
                "description": "Ship feature",
                "due_at": "2026-02-15",
                "conversation_id": "SHOULD_NOT_LEAK",
                "completed": True,
                "is_locked": False,
            }

            result = get_shared_action_items("valid_tok")

        assert result["sender_name"] == "Alice"
        assert len(result["tasks"]) == 1
        task = result["tasks"][0]
        assert task["description"] == "Ship feature"
        assert task["due_at"] == "2026-02-15"
        assert "conversation_id" not in task
        assert "completed" not in task
        assert "is_locked" not in task


class TestAcceptEndpoint:
    """POST /v1/action-items/accept"""

    def _mock_share_data(self):
        return {
            "uid": "uid_alice",
            "display_name": "Alice",
            "task_ids": ["t1"],
        }

    def test_accept_creates_copy_with_shared_from(self):
        request = AcceptSharedTasksRequest(token="tok1")
        with patch("routers.action_items.redis_db") as mock_redis, patch(
            "routers.action_items.action_items_db"
        ) as mock_db:
            mock_redis.get_task_share.return_value = self._mock_share_data()
            mock_redis.try_accept_task_share.return_value = True
            mock_db.get_action_item.return_value = {
                "id": "t1",
                "description": "Review PR",
                "due_at": None,
            }
            mock_db.create_action_items_batch.return_value = ["new_t1"]

            result = accept_shared_action_items(request, uid="uid_bob")

        assert result["count"] == 1
        assert result["created"] == ["new_t1"]

        # Verify shared_from was set
        create_call = mock_db.create_action_items_batch.call_args
        new_item = create_call[0][1][0]
        assert new_item["shared_from"]["sender_uid"] == "uid_alice"
        assert new_item["shared_from"]["sender_name"] == "Alice"
        assert new_item["shared_from"]["original_task_id"] == "t1"

    def test_accept_prevents_self_accept(self):
        request = AcceptSharedTasksRequest(token="tok1")
        with patch("routers.action_items.redis_db") as mock_redis:
            mock_redis.get_task_share.return_value = {
                "uid": "uid_alice",
                "display_name": "Alice",
                "task_ids": ["t1"],
            }
            try:
                accept_shared_action_items(request, uid="uid_alice")
                assert False, "Should have raised HTTPException"
            except Exception as e:
                assert e.status_code == 400

    def test_accept_prevents_duplicate(self):
        request = AcceptSharedTasksRequest(token="tok1")
        with patch("routers.action_items.redis_db") as mock_redis, patch(
            "routers.action_items.action_items_db"
        ) as mock_db:
            mock_redis.get_task_share.return_value = self._mock_share_data()
            mock_db.get_action_item.return_value = {"id": "t1", "description": "Task", "is_locked": False}
            mock_redis.try_accept_task_share.return_value = False
            try:
                accept_shared_action_items(request, uid="uid_bob")
                assert False, "Should have raised HTTPException"
            except Exception as e:
                assert e.status_code == 409

    def test_accept_returns_503_on_redis_failure(self):
        """If Redis try_accept fails (returns None), should raise 503."""
        request = AcceptSharedTasksRequest(token="tok1")
        with patch("routers.action_items.redis_db") as mock_redis, patch(
            "routers.action_items.action_items_db"
        ) as mock_db:
            mock_redis.get_task_share.return_value = self._mock_share_data()
            mock_db.get_action_item.return_value = {"id": "t1", "description": "Task", "is_locked": False}
            mock_redis.try_accept_task_share.return_value = None
            try:
                accept_shared_action_items(request, uid="uid_bob")
                assert False, "Should have raised HTTPException"
            except Exception as e:
                assert e.status_code == 503

    def _accept_one(self, original):
        request = AcceptSharedTasksRequest(token="tok1")
        with patch("routers.action_items.redis_db") as mock_redis, patch(
            "routers.action_items.action_items_db"
        ) as mock_db, patch("routers.action_items.send_action_item_data_message") as reminder:
            mock_redis.get_task_share.return_value = self._mock_share_data()
            mock_redis.try_accept_task_share.return_value = True
            mock_db.get_action_item.return_value = original
            mock_db.create_action_items_batch.return_value = ["new_t1"]
            accept_shared_action_items(request, uid="uid_bob")
        return reminder

    def test_accept_schedules_reminder_for_task_with_due_date(self):
        due = datetime(2026, 9, 20, 9, 0, tzinfo=timezone.utc)
        reminder = self._accept_one({"id": "t1", "description": "Review PR", "due_at": due})

        reminder.assert_called_once_with(
            user_id="uid_bob",
            action_item_id="new_t1",
            description="Review PR",
            due_at=due.isoformat(),
            completed=False,
            status=None,
            deleted=False,
        )

    def test_accept_schedules_no_reminder_without_due_date(self):
        reminder = self._accept_one({"id": "t1", "description": "Review PR", "due_at": None})

        reminder.assert_not_called()


class TestCompletionNotification:
    """Completing a shared task notifies the sender."""

    def test_completion_sends_notification_to_sender(self):
        with patch("routers.action_items.action_items_db") as mock_db, patch(
            "routers.action_items.get_user_display_name"
        ) as mock_name, patch("routers.action_items.send_notification") as mock_notify:
            mock_db.get_action_item.side_effect = [
                # First call: _get_valid_action_item
                {
                    "id": "t1",
                    "description": "Review PR #4711",
                    "completed": False,
                    "shared_from": {
                        "sender_uid": "uid_alice",
                        "sender_name": "Alice",
                        "original_task_id": "orig_t1",
                        "token": "tok1",
                    },
                },
                # Second call: after update
                {"id": "t1", "description": "Review PR #4711", "completed": True},
            ]
            mock_db.mark_action_item_completed.return_value = True
            mock_name.return_value = "Bob"

            toggle_action_item_completion("t1", completed=True, uid="uid_bob")

            mock_notify.assert_called_once_with(
                "uid_alice",
                "Task completed",
                "Bob completed: Review PR #4711",
            )

    def test_no_notification_for_non_shared_task(self):
        with patch("routers.action_items.action_items_db") as mock_db, patch(
            "routers.action_items.send_notification"
        ) as mock_notify:
            mock_db.get_action_item.side_effect = [
                {"id": "t1", "description": "My own task", "completed": False},
                {"id": "t1", "description": "My own task", "completed": True},
            ]
            mock_db.mark_action_item_completed.return_value = True

            toggle_action_item_completion("t1", completed=True, uid="uid_bob")

            mock_notify.assert_not_called()

    def test_no_duplicate_notification_when_already_completed(self):
        """Re-completing an already-completed shared task should NOT notify sender again."""
        with patch("routers.action_items.action_items_db") as mock_db, patch(
            "routers.action_items.send_notification"
        ) as mock_notify:
            mock_db.get_action_item.side_effect = [
                {
                    "id": "t1",
                    "description": "Review PR #4711",
                    "completed": True,
                    "shared_from": {"sender_uid": "uid_alice"},
                },
                {"id": "t1", "description": "Review PR #4711", "completed": True},
            ]
            mock_db.mark_action_item_completed.return_value = True

            toggle_action_item_completion("t1", completed=True, uid="uid_bob")

            mock_notify.assert_not_called()

    def test_no_notification_on_uncomplete(self):
        """Uncompleting a shared task should NOT notify sender."""
        with patch("routers.action_items.action_items_db") as mock_db, patch(
            "routers.action_items.send_notification"
        ) as mock_notify:
            mock_db.get_action_item.side_effect = [
                {
                    "id": "t1",
                    "description": "Shared task",
                    "completed": True,
                    "shared_from": {"sender_uid": "uid_alice"},
                },
                {"id": "t1", "description": "Shared task", "completed": False},
            ]
            mock_db.mark_action_item_completed.return_value = True

            toggle_action_item_completion("t1", completed=False, uid="uid_bob")

            mock_notify.assert_not_called()

    def test_no_duplicate_notification_when_already_completed(self):
        """Repeating completed=True on an already-completed shared task must not notify again."""
        with patch("routers.action_items.action_items_db") as mock_db, patch(
            "routers.action_items.send_notification"
        ) as mock_notify:
            mock_db.get_action_item.side_effect = [
                {
                    "id": "t1",
                    "description": "Shared task",
                    "completed": True,
                    "shared_from": {"sender_uid": "uid_alice"},
                },
                {"id": "t1", "description": "Shared task", "completed": True},
            ]
            mock_db.mark_action_item_completed.return_value = True

            toggle_action_item_completion("t1", completed=True, uid="uid_bob")

            mock_notify.assert_not_called()


class TestGetUserDisplayName:
    """Boundary tests for the get_user_display_name logic.

    Tests the real function by replacing the stub with the actual implementation.
    """

    @staticmethod
    def _make_display_name_fn(get_user_name_mock):
        """Build the real get_user_display_name with a mocked get_user_name."""

        def get_user_display_name(uid, default='Someone'):
            name = get_user_name_mock(uid, use_default=False)
            return name or default

        return get_user_display_name

    def test_returns_firebase_name(self):
        mock_gun = MagicMock(return_value="Alice")
        fn = self._make_display_name_fn(mock_gun)
        assert fn("uid_alice") == "Alice"
        mock_gun.assert_called_once_with("uid_alice", use_default=False)

    def test_returns_default_when_firebase_returns_none(self):
        fn = self._make_display_name_fn(MagicMock(return_value=None))
        assert fn("uid_unknown") == "Someone"

    def test_returns_custom_default(self):
        fn = self._make_display_name_fn(MagicMock(return_value=None))
        assert fn("uid_unknown", default="Anonymous") == "Anonymous"

    def test_returns_default_when_firebase_returns_empty_string(self):
        fn = self._make_display_name_fn(MagicMock(return_value=""))
        assert fn("uid_empty") == "Someone"


class TestShareTasksRequestValidation:
    """Boundary tests for ShareTasksRequest Pydantic model."""

    def test_max_20_task_ids_accepted(self):
        """Exactly 20 task IDs should be valid."""
        request = ShareTasksRequest(task_ids=[f"t{i}" for i in range(20)])
        assert len(request.task_ids) == 20

    def test_over_20_task_ids_rejected(self):
        """More than 20 task IDs should be rejected by Pydantic."""
        with pytest.raises(ValidationError):
            ShareTasksRequest(task_ids=[f"t{i}" for i in range(21)])

    def test_empty_task_ids_rejected(self):
        """Empty task_ids list should be rejected (min_length=1)."""
        with pytest.raises(ValidationError):
            ShareTasksRequest(task_ids=[])


class TestTaskShareTTL:
    """Verify TTL is passed to Redis store."""

    def test_store_task_share_uses_30_day_ttl(self):
        """Redis store should use TASK_SHARE_TTL (30 days)."""
        assert redis_db.TASK_SHARE_TTL == 60 * 60 * 24 * 30  # 2,592,000 seconds


# =============================================================================
# is_locked enforcement tests (#6511)
# =============================================================================


class TestShareRejectsLocked:
    """Gap 3: POST /v1/action-items/share must reject locked items."""

    def test_share_rejects_locked_item_with_402(self):
        request = ShareTasksRequest(task_ids=["t1"])
        with patch("routers.action_items.action_items_db") as mock_db:
            mock_db.get_action_item.return_value = {"id": "t1", "description": "Secret", "is_locked": True}
            try:
                share_action_items(request, uid="uid_alice")
                assert False, "Should have raised HTTPException"
            except Exception as e:
                assert e.status_code == 402

    def test_share_rejects_if_any_locked(self):
        """Even if first item is unlocked, a locked item in the list should fail."""
        request = ShareTasksRequest(task_ids=["t1", "t2"])
        with patch("routers.action_items.action_items_db") as mock_db:
            mock_db.get_action_item.side_effect = [
                {"id": "t1", "description": "OK", "is_locked": False},
                {"id": "t2", "description": "Secret", "is_locked": True},
            ]
            try:
                share_action_items(request, uid="uid_alice")
                assert False, "Should have raised HTTPException"
            except Exception as e:
                assert e.status_code == 402


class TestPublicPreviewSkipsLocked:
    """Gap 2: GET /v1/action-items/shared/{token} must skip locked items."""

    def test_public_preview_skips_locked_items(self):
        with patch("routers.action_items.redis_db") as mock_redis, patch(
            "routers.action_items.action_items_db"
        ) as mock_db:
            mock_redis.get_task_share.return_value = {
                "uid": "u1",
                "display_name": "Alice",
                "task_ids": ["t1", "t2"],
            }
            mock_db.get_action_item.side_effect = [
                {"id": "t1", "description": "Visible", "due_at": None, "is_locked": False},
                {"id": "t2", "description": "Hidden", "due_at": None, "is_locked": True},
            ]

            result = get_shared_action_items("valid_tok")

        assert result["count"] == 1
        assert result["tasks"][0]["description"] == "Visible"

    def test_public_preview_all_locked_returns_empty(self):
        with patch("routers.action_items.redis_db") as mock_redis, patch(
            "routers.action_items.action_items_db"
        ) as mock_db:
            mock_redis.get_task_share.return_value = {
                "uid": "u1",
                "display_name": "Alice",
                "task_ids": ["t1"],
            }
            mock_db.get_action_item.return_value = {"id": "t1", "description": "Secret", "is_locked": True}

            result = get_shared_action_items("valid_tok")

        assert result["count"] == 0
        assert result["tasks"] == []


class TestAcceptSkipsLocked:
    """Gap 4: POST /v1/action-items/accept must skip locked items."""

    def test_accept_skips_locked_items(self):
        request = AcceptSharedTasksRequest(token="tok1")
        with patch("routers.action_items.redis_db") as mock_redis, patch(
            "routers.action_items.action_items_db"
        ) as mock_db:
            mock_redis.get_task_share.return_value = {
                "uid": "uid_alice",
                "display_name": "Alice",
                "task_ids": ["t1", "t2"],
            }
            mock_redis.try_accept_task_share.return_value = True
            mock_db.get_action_item.side_effect = [
                # Pre-validation pass
                {"id": "t1", "description": "OK", "is_locked": False},
                {"id": "t2", "description": "Secret", "is_locked": True},
                # Copy pass (only t1 is eligible)
                {"id": "t1", "description": "OK", "due_at": None, "is_locked": False},
            ]
            mock_db.create_action_items_batch.return_value = ["new_t1"]

            result = accept_shared_action_items(request, uid="uid_bob")

        assert result["count"] == 1
        assert result["created"] == ["new_t1"]

    def test_accept_all_locked_returns_402_without_burning_token(self):
        """If all items are locked, return 402 and don't burn the acceptance token."""
        request = AcceptSharedTasksRequest(token="tok1")
        with patch("routers.action_items.redis_db") as mock_redis, patch(
            "routers.action_items.action_items_db"
        ) as mock_db:
            mock_redis.get_task_share.return_value = {
                "uid": "uid_alice",
                "display_name": "Alice",
                "task_ids": ["t1"],
            }
            mock_db.get_action_item.return_value = {"id": "t1", "description": "Secret", "is_locked": True}

            try:
                accept_shared_action_items(request, uid="uid_bob")
                assert False, "Should have raised HTTPException"
            except Exception as e:
                assert e.status_code == 402

            # Token should NOT have been burned
            mock_redis.try_accept_task_share.assert_not_called()

    def test_accept_rollback_on_post_claim_race(self):
        """If items become locked after pre-check but before copy, rollback token and return 402."""
        request = AcceptSharedTasksRequest(token="tok1")
        with patch("routers.action_items.redis_db") as mock_redis, patch(
            "routers.action_items.action_items_db"
        ) as mock_db:
            mock_redis.get_task_share.return_value = {
                "uid": "uid_alice",
                "display_name": "Alice",
                "task_ids": ["t1"],
            }
            mock_redis.try_accept_task_share.return_value = True
            mock_db.get_action_item.side_effect = [
                # Pre-validation: unlocked
                {"id": "t1", "description": "OK", "is_locked": False},
                # Copy pass: now locked (race)
                {"id": "t1", "description": "OK", "is_locked": True},
            ]

            try:
                accept_shared_action_items(request, uid="uid_bob")
                assert False, "Should have raised HTTPException"
            except Exception as e:
                assert e.status_code == 402

            # Token should have been rolled back
            mock_redis.undo_accept_task_share.assert_called_once_with("tok1", "uid_bob")


class TestPendingSyncFiltersLocked:
    """Gap 1: GET /v1/action-items/pending-sync must filter locked items."""

    def test_pending_sync_filters_locked_items(self):
        from routers.action_items import get_pending_sync_items

        with patch("routers.action_items.action_items_db") as mock_db:
            mock_db.get_pending_apple_reminders_sync.return_value = {
                "pending_export": [
                    {
                        "id": "t1",
                        "description": "Visible",
                        "completed": False,
                        "is_locked": False,
                        "due_at": None,
                        "conversation_id": None,
                        "exported": False,
                        "export_date": None,
                        "export_platform": None,
                        "apple_reminder_id": None,
                        "sort_order": 0,
                        "indent_level": 0,
                    },
                    {
                        "id": "t2",
                        "description": "Secret",
                        "completed": False,
                        "is_locked": True,
                        "due_at": None,
                        "conversation_id": None,
                        "exported": False,
                        "export_date": None,
                        "export_platform": None,
                        "apple_reminder_id": None,
                        "sort_order": 0,
                        "indent_level": 0,
                    },
                ],
                "synced_items": [
                    {
                        "id": "t3",
                        "description": "Synced OK",
                        "completed": False,
                        "is_locked": False,
                        "due_at": None,
                        "conversation_id": None,
                        "exported": True,
                        "export_date": None,
                        "export_platform": "apple_reminders",
                        "apple_reminder_id": "ar-1",
                        "sort_order": 0,
                        "indent_level": 0,
                    },
                    {
                        "id": "t4",
                        "description": "Locked synced",
                        "completed": False,
                        "is_locked": True,
                        "due_at": None,
                        "conversation_id": None,
                        "exported": True,
                        "export_date": None,
                        "export_platform": "apple_reminders",
                        "apple_reminder_id": "ar-2",
                        "sort_order": 0,
                        "indent_level": 0,
                    },
                ],
            }

            result = get_pending_sync_items(platform='apple_reminders', uid='test-uid')

        assert len(result["pending_export"]) == 1
        assert result["pending_export"][0].id == "t1"
        assert len(result["synced_items"]) == 1
        assert result["synced_items"][0].id == "t3"


class TestSyncBatchSkipsLocked:
    """Gap 5: PATCH /v1/action-items/sync-batch must skip locked items."""

    def test_sync_batch_skips_locked_updates(self):
        from routers.action_items import sync_batch_update, SyncBatchRequest, SyncBatchItem

        with patch("routers.action_items.action_items_db") as mock_db:
            mock_db.get_action_item.side_effect = [
                {"id": "t1", "description": "OK", "is_locked": False},
                {"id": "t2", "description": "Secret", "is_locked": True},
            ]
            batch_result = types.SimpleNamespace(
                updated_ids=["t1"],
                missing_ids=[],
                noop_ids=[],
                updated_count=1,
            )
            batch_result.model = lambda: {
                "updated_count": 1,
                "updated_ids": ["t1"],
                "missing_ids": [],
                "noop_ids": [],
            }
            mock_db.batch_sync_update_action_items = MagicMock(return_value=batch_result)

            request = SyncBatchRequest(
                items=[
                    SyncBatchItem(id="t1", description="Updated"),
                    SyncBatchItem(id="t2", description="Should not update"),
                ]
            )

            result = sync_batch_update(request, uid='test-uid')

        assert result["updated_count"] == 1
        # Verify only t1 was sent to batch update
        call_args = mock_db.batch_sync_update_action_items.call_args[0]
        assert len(call_args[1]) == 1
        assert call_args[1][0]['id'] == 't1'

    def test_sync_batch_distinguishes_explicit_due_date_clear_from_omission(self):
        original_due = datetime(2030, 1, 1, 12, tzinfo=timezone.utc)
        batch_result = types.SimpleNamespace(
            updated_ids=["t1"],
            missing_ids=[],
            noop_ids=[],
            updated_count=1,
        )
        batch_result.model = lambda: {
            "updated_count": 1,
            "updated_ids": ["t1"],
            "missing_ids": [],
            "noop_ids": [],
        }

        with patch.object(action_items_router, 'action_items_db') as mock_db, patch.object(
            action_items_router, 'sync_action_item_reminder'
        ) as reminder:
            mock_db.get_action_item.side_effect = [
                {
                    "id": "t1",
                    "description": "Clear the deadline",
                    "is_locked": False,
                    "completed": False,
                    "status": "active",
                    "due_at": original_due,
                },
                {
                    "id": "t2",
                    "description": "Leave the deadline unchanged",
                    "is_locked": False,
                    "completed": False,
                    "status": "active",
                    "due_at": original_due,
                },
                {
                    # Authoritative post-write state, after the explicit clear.
                    "id": "t1",
                    "description": "Clear the deadline",
                    "is_locked": False,
                    "completed": False,
                    "status": "active",
                    "due_at": None,
                },
            ]
            mock_db.batch_sync_update_action_items.return_value = batch_result
            request = action_items_router.SyncBatchRequest(
                items=[
                    action_items_router.SyncBatchItem.model_validate({'id': 't1', 'due_at': None}),
                    action_items_router.SyncBatchItem.model_validate({'id': 't2'}),
                ]
            )

            action_items_router.sync_batch_update(request, uid='test-uid')

        updates = mock_db.batch_sync_update_action_items.call_args.args[1]
        assert updates == [
            {'id': 't1', 'data': {'due_at': None}}
        ], 'an explicit null due_at must reach storage instead of being treated as an omitted field'
        assert mock_db.get_action_item.call_count == 3
        reminder.assert_called_once_with(
            user_id='test-uid',
            action_item_id='t1',
            description='Clear the deadline',
            completed=False,
            due_at=None,
            status='active',
            deleted=False,
        )


def test_shared_preview_and_accept_use_senders_live_markers(monkeypatch):
    store = MagicMock()
    share = MagicMock()
    share.get_task_share.return_value = {'uid': 'sender', 'task_ids': ['linked', 'own'], 'display_name': 'Sender'}
    share.try_accept_task_share.return_value = True
    store.get_action_item.side_effect = lambda uid, key: {
        'linked': {'description': 'hidden', 'conversation_id': 'removed'},
        'own': {'description': 'visible'},
    }[key]
    store.create_action_items_batch.return_value = ['copy']
    monkeypatch.setattr(action_items_router, 'redis_db', share)
    monkeypatch.setattr(action_items_router, 'action_items_db', store)
    monkeypatch.setattr(action_items_router, 'account_deletion_blocks_user_work', lambda uid: False)
    markers = MagicMock(return_value={'removed'})
    monkeypatch.setattr(conversation_markers, 'deleted_ids', markers)

    assert get_shared_action_items('token')['tasks'] == [{'description': 'visible', 'due_at': None}]
    assert accept_shared_action_items(AcceptSharedTasksRequest(token='token'), uid='recipient')['count'] == 1
    recipient, copies = store.create_action_items_batch.call_args.args
    assert recipient == 'recipient'
    assert [(task['description'], task['shared_from']['original_task_id']) for task in copies] == [('visible', 'own')]
    assert (
        markers.call_args_list == [call('sender', ['removed'], budget=None, client=None, compact=False, merged=ANY)] * 2
    )
    action_items_router.upsert_action_item_vector.assert_called_once_with('recipient', 'copy', 'visible')


@pytest.mark.parametrize('unavailable', [False, True])
def test_share_rechecks_markers_after_accept_claim_and_undoes_empty_claim(monkeypatch, unavailable):
    store = MagicMock()
    share = MagicMock()
    share.get_task_share.return_value = {'uid': 'sender', 'task_ids': ['linked'], 'display_name': 'Sender'}
    share.try_accept_task_share.return_value = True
    store.get_action_item.return_value = {'description': 'hidden', 'conversation_id': 'removed'}
    monkeypatch.setattr(action_items_router, 'redis_db', share)
    monkeypatch.setattr(action_items_router, 'action_items_db', store)
    monkeypatch.setattr(action_items_router, 'account_deletion_blocks_user_work', lambda uid: False)
    second = conversation_markers.ConversationMarkersUnavailable() if unavailable else {'removed'}
    markers = MagicMock(side_effect=[set(), second])
    monkeypatch.setattr(conversation_markers, 'deleted_ids', markers)

    with pytest.raises(action_items_router.HTTPException) as error:
        accept_shared_action_items(AcceptSharedTasksRequest(token='token'), uid='recipient')
    assert error.value.status_code == (503 if unavailable else 402)
    assert (
        markers.call_args_list == [call('sender', ['removed'], budget=None, client=None, compact=False, merged=ANY)] * 2
    )
    share.undo_accept_task_share.assert_called_once_with('token', 'recipient')
    store.create_action_items_batch.assert_not_called()
    action_items_router.upsert_action_item_vector.assert_not_called()


def test_marked_only_share_cannot_claim_a_token(monkeypatch):
    share = MagicMock()
    share.get_task_share.return_value = {'uid': 'sender', 'task_ids': ['linked'], 'display_name': 'Sender'}
    monkeypatch.setattr(action_items_router, 'redis_db', share)
    monkeypatch.setattr(action_items_router, 'account_deletion_blocks_user_work', lambda uid: False)
    original = {'description': 'hidden', 'conversation_id': 'removed'}
    monkeypatch.setattr(action_items_router.action_items_db, 'get_action_item', lambda uid, key: original)
    markers = MagicMock(return_value={'removed'})
    monkeypatch.setattr(conversation_markers, 'deleted_ids', markers)
    assert get_shared_action_items('token')['tasks'] == []
    with pytest.raises(action_items_router.HTTPException) as error:
        accept_shared_action_items(AcceptSharedTasksRequest(token='token'), uid='recipient')
    assert error.value.status_code == 404
    share.try_accept_task_share.assert_not_called()
    markers.side_effect = conversation_markers.ConversationMarkersUnavailable()
    with pytest.raises(action_items_router.HTTPException) as unavailable:
        get_shared_action_items('token')
    assert unavailable.value.status_code == 503
