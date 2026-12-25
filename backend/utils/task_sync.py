from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

import httpx

import database.users as users_db
import database.action_items as action_items_db
import database.task_app_sync as task_app_sync_db
from utils.executors import db_executor, run_blocking
from utils.notifications import send_apple_reminders_sync_push_async
from utils.observability.fallback import record_fallback
from utils.task_app_compare import created_link
from utils.task_integrations_ops import create_task_internal
import logging
from utils.observability.delivery import observe_action_export, record_task_app_failure, task_app_status_reason
from utils.observability.reasons import TaskAppFailureReason

logger = logging.getLogger(__name__)

_AUTO_SYNC_ERROR = 'Auto-sync failed'

# Closed outcomes for a single cloud create. The sweeper retries only the first two.
# ``in_doubt`` means the provider may already have the task (timeout after POST, or
# the create succeeded and the local ``exported`` write failed).
_PROVIDER_NOT_SENT = frozenset(
    {
        "no_access_token",
        "token_refresh_failed",
        "no_workspace",
        "no_list",
        "unsupported",
        "not_sent",
    }
)


_FAILURE_REASONS = {
    'no_access_token': TaskAppFailureReason.SIGN_IN_EXPIRED,
    'token_refresh_failed': TaskAppFailureReason.SIGN_IN_EXPIRED,
    'no_workspace': TaskAppFailureReason.NO_LIST,
    'no_list': TaskAppFailureReason.NO_LIST,
    'unsupported': TaskAppFailureReason.REJECTED,
    'in_doubt': TaskAppFailureReason.NO_ANSWER,
}


def _create_failure_reason(result: Dict[str, Any]) -> TaskAppFailureReason:
    code = result.get('error_code')
    if code == 'api_error':
        return task_app_status_reason(result.get('status_code'))
    return _FAILURE_REASONS.get(str(code), TaskAppFailureReason.INTERNAL)


def _provider_attempt_outcome(result: Dict[str, Any]) -> str:
    if result.get("success"):
        return "accepted"
    code = result.get("error_code")
    if code == "api_error":
        # A 5xx (or a gateway 504) can arrive after the provider committed the create.
        status = result.get("status_code")
        if isinstance(status, int) and status < 500:
            return "definite_error"
        return "in_doubt"
    if code in _PROVIDER_NOT_SENT:
        return "not_sent"
    return "in_doubt"


def _external_task_id(result: Dict[str, Any]) -> Optional[str]:
    external_id = result.get("external_task_id")
    if isinstance(external_id, str) and external_id:
        return external_id
    return None


class _CloudAttempt:
    """Candidate-only record of one cloud create. Absent on the public batch path."""

    def __init__(self, on_provider_attempt: Optional[Callable[[str], bool]] = None) -> None:
        self.outcome = "not_sent"
        self.external_task_id: Optional[str] = None
        self.export_platform: Optional[str] = None
        self._on_provider_attempt = on_provider_attempt

    def note(self, outcome: str, external_task_id: Optional[str] = None) -> None:
        self.outcome = outcome
        if external_task_id is not None:
            self.external_task_id = external_task_id

    def begin_provider(self, app_key: str) -> bool:
        """Remember the app key and let the caller persist it before the POST."""
        self.export_platform = app_key
        if self._on_provider_attempt is None:
            return True
        return self._on_provider_attempt(app_key)


async def auto_sync_action_item(
    uid: str, action_item: Dict[str, Any], skip_apple_reminders: bool = False
) -> Dict[str, Any]:
    """
    Auto-sync a single action item to user's default integration.

    Args:
        uid: User ID
        action_item: Dict containing at minimum 'id' and 'description'
        skip_apple_reminders: If True, skip Apple Reminders sync (app handles it directly)

    Returns:
        dict: {"synced": bool, "platform": str, "external_task_id": str, "error": str}
    """
    result, _outcome, _external_task_id = await auto_sync_action_item_with_outcome(
        uid, action_item, skip_apple_reminders=skip_apple_reminders
    )
    return result


@observe_action_export
async def auto_sync_action_item_with_outcome(
    uid: str,
    action_item: Dict[str, Any],
    skip_apple_reminders: bool = False,
    *,
    on_provider_attempt: Optional[Callable[[str], bool]] = None,
) -> tuple[Dict[str, Any], str, Optional[str]]:
    """Run auto-sync and report the provider attempt without changing the public dict.

    The dict is the origin/main ``auto_sync_action_item`` result. The outcome and
    recorded provider id are for candidate integration dispatch only. A failed
    export-marker write stays ``in_doubt`` and still carries the provider id,
    which the public error dict does not. ``on_provider_attempt`` runs with the
    app key immediately before a cloud create so the outbox can store
    ``export_platform``.
    """
    attempt = _CloudAttempt(on_provider_attempt)
    default_app = None
    try:
        default_app = await run_blocking(db_executor, users_db.get_default_task_integration, uid)
        if not default_app:
            return {"synced": False, "reason": "no_default_integration"}, "not_sent", None

        integration = await run_blocking(db_executor, users_db.get_task_integration, uid, default_app)
        if not integration:
            record_task_app_failure(default_app, TaskAppFailureReason.NOT_CONNECTED)
            return {"synced": False, "reason": "integration_not_found"}, "not_sent", None

        if not integration.get("connected"):
            record_task_app_failure(default_app, TaskAppFailureReason.NOT_CONNECTED)
            return {"synced": False, "reason": "integration_not_connected"}, "not_sent", None

        # Route to appropriate handler
        if default_app == "apple_reminders":
            if skip_apple_reminders:
                return {"synced": False, "reason": "client_handles_sync"}, "not_sent", None
            result = await _sync_to_apple_reminders(uid, [action_item])
            return result, "not_sent", None
        else:
            result = await _sync_to_cloud_service(uid, default_app, integration, action_item, attempt=attempt)
            return result, attempt.outcome, attempt.external_task_id

    except Exception as e:
        logger.error('Auto-sync failed for user %s error_type=%s', uid, type(e).__name__)
        record_task_app_failure(default_app, TaskAppFailureReason.INTERNAL)
        return {"synced": False, "error": _AUTO_SYNC_ERROR}, attempt.outcome, attempt.external_task_id


async def _sync_to_cloud_service(
    uid: str,
    app_key: str,
    integration: Dict[str, Any],
    action_item: Dict[str, Any],
    *,
    attempt: Optional[_CloudAttempt] = None,
) -> Dict[str, Any]:
    """Create task in external service using shared task integration ops.

    The returned dict matches the public auto-sync contract. Exceptions propagate
    so a batch can keep the per-item ``Auto-sync failed`` result. ``attempt`` is
    set only by the candidate dispatch path.
    """
    # A retried POST /v1/action-items dedups the Firestore document by idempotency key but still
    # submits auto-sync, and create_task_internal has no idempotency key of its own. Re-read the
    # persisted export state and skip the external call when the item was already exported, so a
    # retry does not create a second task in the user's Todoist/Asana/ClickUp/Google Tasks.
    item_id = action_item.get("id")
    existing: Optional[Dict[str, Any]] = None
    if item_id:
        existing = await run_blocking(db_executor, action_items_db.get_action_item, uid, item_id)
        if existing and existing.get("exported"):
            if attempt is not None:
                attempt.note("not_sent")
            return {"synced": True, "platform": app_key, "reason": "already_exported"}

    if attempt is not None and not attempt.begin_provider(app_key):
        return {"synced": False, "reason": "lease_lost"}

    async with httpx.AsyncClient(timeout=10.0) as client:
        result = await create_task_internal(
            uid=uid,
            app_key=app_key,
            integration=integration,
            title=action_item["description"],
            due_date=action_item.get("due_at"),
            client=client,
        )

    if result.get("success"):
        external_id = _external_task_id(result)
        exported = {
            "exported": True,
            "export_platform": app_key,
            "export_date": datetime.now(timezone.utc),
        }
        if external_id is not None:
            exported["external_task_id"] = external_id
            exported.update(created_link(app_key, result, {**(existing or {}), **action_item}))
        # The provider may already have the task. If the local write fails, the
        # candidate path must keep in_doubt plus the provider id.
        if attempt is not None:
            attempt.note("in_doubt", external_id)
        try:
            await run_blocking(
                db_executor,
                action_items_db.update_action_item,
                uid,
                action_item["id"],
                exported,
            )
        except Exception:
            logger.error("Auto-sync export marker write failed user=%s app=%s", uid, app_key)
            raise
        if attempt is not None:
            attempt.note("accepted", external_id)
        if not integration.get("pull_at"):
            await run_blocking(db_executor, task_app_sync_db.start_following, uid, app_key)
        return {"synced": True, "platform": app_key, "external_task_id": result.get("external_task_id")}

    record_task_app_failure(app_key, _create_failure_reason(result))
    if attempt is not None:
        attempt.note(_provider_attempt_outcome(result))
    return {"synced": False, "platform": app_key, "error": result.get("error")}


async def _sync_to_apple_reminders(uid: str, action_items: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Mark items as sync_requested and send a single silent push for Apple Reminders."""
    item_ids: List[Any] = [item['id'] for item in action_items]
    await run_blocking(db_executor, action_items_db.batch_set_sync_requested, uid, item_ids)
    success = await send_apple_reminders_sync_push_async(user_id=uid, action_items=action_items)
    if not success:
        for _ in action_items:
            record_task_app_failure("apple_reminders", TaskAppFailureReason.NOT_DELIVERED)
    return {"synced": success, "platform": "apple_reminders", "pending_device": True}


@observe_action_export
async def auto_sync_action_items_batch(uid: str, action_items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Batch sync multiple action items. For Apple Reminders, sends a single
    silent push with all items to avoid iOS throttling.

    Args:
        uid: User ID
        action_items: List of action item dicts, each containing at minimum 'id' and 'description'

    Returns:
        list: Results for each action item
    """
    if not action_items:
        return []

    default_app = None
    try:
        default_app = await run_blocking(db_executor, users_db.get_default_task_integration, uid)
        if not default_app:
            return [{"synced": False, "reason": "no_default_integration"}] * len(action_items)

        integration = await run_blocking(db_executor, users_db.get_task_integration, uid, default_app)
        if not integration or not integration.get("connected"):
            for _ in action_items:
                record_task_app_failure(default_app, TaskAppFailureReason.NOT_CONNECTED)

        if not integration:
            return [{"synced": False, "reason": "integration_not_found"}] * len(action_items)

        if not integration.get("connected"):
            return [{"synced": False, "reason": "integration_not_connected"}] * len(action_items)

        # Apple Reminders: send all items in a single push
        if default_app == "apple_reminders":
            result = await _sync_to_apple_reminders(uid, action_items)
            return [result] * len(action_items)

        # Cloud exports are independent. Preserve earlier outcomes and attempt the
        # tail even if a read, OAuth refresh, or export-marker write raises. Do not
        # retry here: the provider may have accepted a task before a local failure.
        results: List[Dict[str, Any]] = []
        for item in action_items:
            try:
                result = await _sync_to_cloud_service(uid, default_app, integration, item)
            except Exception as e:
                logger.error(
                    'Auto-sync item %s failed for user %s (%s): %s', item.get('id'), uid, default_app, type(e).__name__
                )
                record_task_app_failure(default_app, TaskAppFailureReason.INTERNAL)
                record_fallback(
                    component='other',
                    from_mode='task_sync_batch',
                    to_mode='remaining_items',
                    reason='other',
                    outcome='degraded',
                )
                result = {'synced': False, 'platform': default_app, 'error': _AUTO_SYNC_ERROR}
            results.append(result)
        return results

    except Exception as e:
        logger.error('Auto-sync batch failed for user %s error_type=%s', uid, type(e).__name__)
        for _ in action_items:
            record_task_app_failure(default_app, TaskAppFailureReason.INTERNAL)
        return [{"synced": False, "error": _AUTO_SYNC_ERROR}] * len(action_items)
