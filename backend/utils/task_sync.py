from datetime import date, datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Sequence

import httpx
from google.cloud import firestore

import database.users as users_db
import database.action_items as action_items_db
from utils.action_item_visibility import visible_action_items
from utils.executors import db_executor, run_blocking
from utils.notifications import send_apple_reminders_sync_push_async
from utils.observability.fallback import record_fallback
from utils.task_integrations_ops import create_task_internal
import logging
from utils.observability.delivery import observe_action_export

logger = logging.getLogger(__name__)

_AUTO_SYNC_ERROR = 'Auto-sync failed'
SOURCE_UNAVAILABLE = 'source_unavailable'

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


def _still_sourced(uid: str, tasks: Sequence[Optional[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    """The tasks that may still be sent. A failed check raises, so the export is tried again."""
    return visible_action_items(uid, [task for task in tasks if task is not None], include_evidence=True)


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


def _all_day_due(action_item: Dict[str, Any]) -> Optional[date]:
    """The calendar day of a date-only reminder, which is stored with ``due_at`` null on purpose."""
    due = action_item.get("due")
    if action_item.get("due_at") or not isinstance(due, dict) or due.get("kind") != "date":
        return None
    try:
        return date.fromisoformat(due["date"])
    except (KeyError, TypeError, ValueError):
        # An unreadable day must not stop the export of the task itself.
        logger.warning("Exporting task without its unreadable all-day date item=%s", action_item.get("id"))
        return None


class _CloudAttempt:
    """Record of one cloud create. Absent on the public batch path."""

    def __init__(self, on_provider_attempt: Optional[Callable[[str], bool]] = None) -> None:
        self.outcome = "not_sent"
        self.external_task_id: Optional[str] = None
        self.export_platform: Optional[str] = None
        self._on_provider_attempt = on_provider_attempt

    @property
    def has_provider_lease(self) -> bool:
        return self._on_provider_attempt is not None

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
    try:
        default_app = await run_blocking(db_executor, users_db.get_default_task_integration, uid)
        if not default_app:
            return {"synced": False, "reason": "no_default_integration"}, "not_sent", None

        integration = await run_blocking(db_executor, users_db.get_task_integration, uid, default_app)
        if not integration:
            return {"synced": False, "reason": "integration_not_found"}, "not_sent", None

        if not integration.get("connected"):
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
        logger.error(f"Auto-sync failed for user {uid}: {e}")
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
    so a batch can keep the per-item ``Auto-sync failed`` result. Candidate
    dispatch owns its own lease through the provider-attempt callback.
    """
    # A retried POST /v1/action-items dedups the Firestore document by idempotency key but still
    # submits auto-sync, and create_task_internal has no idempotency key of its own. Re-read the
    # persisted export state and skip the external call when the item was already exported, so a
    # retry does not create a second task in the user's Todoist/Asana/ClickUp/Google Tasks.
    item_id = action_item.get("id")
    direct_export = bool(item_id) and (attempt is None or not attempt.has_provider_lease)
    if item_id:
        existing = await run_blocking(db_executor, action_items_db.get_action_item, uid, item_id)
        if existing and existing.get("exported"):
            if attempt is not None:
                attempt.note("not_sent")
            return {"synced": True, "platform": app_key, "reason": "already_exported"}
        if not await run_blocking(db_executor, _still_sourced, uid, [existing]):
            return {"synced": False, "platform": app_key, "reason": SOURCE_UNAVAILABLE}

        if direct_export:
            claim = await run_blocking(db_executor, action_items_db.claim_action_item_export, uid, item_id)
            if claim == "already_exported":
                return {"synced": True, "platform": app_key, "reason": "already_exported"}
            if claim == "in_progress":
                return {"synced": False, "platform": app_key, "reason": "export_uncertain"}
            if claim != "claimed":
                return {"synced": False, "platform": app_key, "reason": SOURCE_UNAVAILABLE}

    provider_post_started = False

    def _before_create(provider_key: str) -> bool:
        nonlocal provider_post_started
        if attempt is not None and not attempt.begin_provider(provider_key):
            return False
        provider_post_started = True
        return True

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            result = await create_task_internal(
                uid=uid,
                app_key=app_key,
                integration=integration,
                title=action_item["description"],
                due_date=action_item.get("due_at"),
                due_day=_all_day_due(action_item),
                client=client,
                before_create=_before_create,
            )
    except Exception:
        if item_id and direct_export and not provider_post_started:
            try:
                await run_blocking(db_executor, action_items_db.release_action_item_export_claim, uid, item_id)
            except Exception:
                logger.warning("Auto-sync export claim release failed user=%s app=%s", uid, app_key)
        raise

    if result.get("error_code") == "lease_lost":
        return {"synced": False, "reason": "lease_lost"}

    if result.get("success"):
        external_id = _external_task_id(result)
        exported: Dict[str, Any] = {
            "exported": True,
            "export_platform": app_key,
            "export_date": datetime.now(timezone.utc),
        }
        if direct_export:
            exported["export_claim"] = firestore.DELETE_FIELD
            exported["export_claim_at"] = firestore.DELETE_FIELD
        if external_id is not None:
            exported["external_task_id"] = external_id
        # The provider may already have the task. If the local write fails, the
        # candidate path must keep in_doubt plus the provider id.
        if attempt is not None:
            attempt.note("in_doubt", external_id)
        try:
            updated = await run_blocking(
                db_executor,
                action_items_db.update_action_item,
                uid,
                action_item["id"],
                exported,
            )
            if updated is False:
                raise RuntimeError("Action item export marker was not saved")
        except Exception:
            logger.error("Auto-sync export marker write failed user=%s app=%s", uid, app_key)
            raise
        if attempt is not None:
            attempt.note("accepted", external_id)
        return {"synced": True, "platform": app_key, "external_task_id": result.get("external_task_id")}

    outcome = _provider_attempt_outcome(result)
    if attempt is not None:
        attempt.note(outcome)
    # A timeout or 5xx can follow a committed create. Keep the claim in doubt.
    if item_id and direct_export and outcome in ("not_sent", "definite_error"):
        await run_blocking(db_executor, action_items_db.release_action_item_export_claim, uid, item_id)
    return {"synced": False, "platform": app_key, "error": result.get("error")}


async def _sync_to_apple_reminders(uid: str, action_items: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Mark items as sync_requested and send a single silent push for Apple Reminders."""
    action_items = await run_blocking(db_executor, _still_sourced, uid, action_items)
    if not action_items:
        return {"synced": False, "platform": "apple_reminders", "reason": SOURCE_UNAVAILABLE}
    item_ids: List[Any] = [item['id'] for item in action_items]
    await run_blocking(db_executor, action_items_db.batch_set_sync_requested, uid, item_ids)
    success = await send_apple_reminders_sync_push_async(user_id=uid, action_items=action_items)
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

    try:
        default_app = await run_blocking(db_executor, users_db.get_default_task_integration, uid)
        if not default_app:
            return [{"synced": False, "reason": "no_default_integration"}] * len(action_items)

        integration = await run_blocking(db_executor, users_db.get_task_integration, uid, default_app)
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
        logger.error(f"Auto-sync batch failed for user {uid}: {e}")
        return [{"synced": False, "error": _AUTO_SYNC_ERROR}] * len(action_items)
