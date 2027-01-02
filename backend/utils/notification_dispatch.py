"""Typed notification intents and the single policy-aware delivery boundary.

This module is intentionally small: ``utils.notifications`` remains the FCM
transport while migrations move producers here one family at a time. Policy
belongs here so a producer cannot accidentally choose a different rate limit
or bypass it by calling another router's helper.
"""

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
import logging
from typing import Any, Awaitable, Callable, Mapping, Optional

from models.notification_message import NotificationMessage
from database.account_deletion_marker import account_deletion_blocks_user_work

logger = logging.getLogger(__name__)

APP_NOTIFICATION_LIMIT = 10
APP_NOTIFICATION_WINDOW_SECONDS = 3600
APP_NOTIFICATION_RATE_LIMIT_POLICY = 'integration-notification'


class NotificationKind(str, Enum):
    PROACTIVITY_V2 = 'proactivity_v2'
    APP_INTEGRATION = 'app_integration'
    CAPTURE_RECOVERY = 'capture_recovery'
    IMPORT_JOB = 'import_job'
    ACTION_ITEM_REMINDER = 'action_item_reminder'
    CONVERSATION_MERGE = 'conversation_merge'
    PAYMENT_RECOVERY = 'payment_recovery'
    TRIAL_ENDING = 'trial_ending'
    BILLING_CONFLICT = 'billing_conflict'
    SILENT_DEVICE = 'silent_device'
    SUMMARY_READY = 'summary_ready'
    NEW_OWNER_OFFER = 'new_owner_offer'
    BUTTON_AGENT_FAILED = 'button_agent_failed'


class NotificationPolicy(str, Enum):
    DIRECT = 'direct'
    EXTERNAL_APP_HOURLY = 'external_app_hourly'


class NotificationDispatchStatus(str, Enum):
    DISPATCHED = 'dispatched'
    SUPPRESSED = 'suppressed'
    FAILED = 'failed'


@dataclass(frozen=True)
class NotificationIntent:
    """A producer's delivery request, before policy or transport decisions."""

    user_id: str
    title: str
    body: str
    source: str
    kind: NotificationKind
    policy: NotificationPolicy = NotificationPolicy.DIRECT
    data: Mapping[str, Any] = field(default_factory=dict)
    app_id: Optional[str] = None
    # Asked by the transport after its own reads, right before FCM; False sends nothing. Sync dispatch only.
    before_send: Optional[Callable[[], bool]] = field(default=None, compare=False)
    # False when the message reaches the person another way: policy still applies, nothing is pushed.
    push: bool = True

    @classmethod
    def app_integration(
        cls,
        *,
        user_id: str,
        app_name: str,
        app_id: str,
        message: str,
        target: str = 'app',
        source: str,
        policy: NotificationPolicy = NotificationPolicy.DIRECT,
        push: bool = True,
    ) -> 'NotificationIntent':
        navigate_to = '/chat/omi' if target == 'main' else f'/chat/{app_id}'
        notification_message = NotificationMessage(
            text=message,
            plugin_id=app_id,
            from_integration='true',
            type='text',
            notification_type='plugin',
            navigate_to=navigate_to,
        )
        return cls(
            user_id=user_id,
            title=f'{app_name} says',
            body=message,
            source=source,
            kind=NotificationKind.APP_INTEGRATION,
            policy=policy,
            data=NotificationMessage.get_message_as_dict(notification_message),
            app_id=app_id,
            push=push,
        )


@dataclass(frozen=True)
class NotificationRateLimit:
    limit: int
    remaining: int
    reset_seconds: int
    retry_after_seconds: int = 0

    def headers(self) -> dict[str, str]:
        headers = {
            'X-RateLimit-Limit': str(self.limit),
            'X-RateLimit-Remaining': str(self.remaining),
            'X-RateLimit-Reset': str(self.reset_seconds),
        }
        if self.retry_after_seconds:
            headers['Retry-After'] = str(self.retry_after_seconds)
        return headers


@dataclass(frozen=True)
class NotificationDispatchOutcome:
    status: NotificationDispatchStatus
    rate_limit: Optional[NotificationRateLimit] = None
    reason: Optional[str] = None
    delivered: Optional[int] = None


RateLimitReserve = Callable[[str, str, int, int], tuple[bool, int, int]]
SyncDelivery = Callable[..., Optional[int]]  # (user_id, title, body, data[, before_send=])
AsyncDelivery = Callable[[str, str, str, Optional[dict[str, Any]]], Awaitable[Optional[int]]]
Clock = Callable[[], datetime]


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _default_reserve(key: str, policy: str, limit: int, window: int) -> tuple[bool, int, int]:
    # Keep Redis lazy for hermetic coordinators that use DIRECT policy only.
    from database.redis_db import reserve_rate_limit

    return reserve_rate_limit(key, policy, limit, window)


def _refund_slot(key: str) -> None:
    from database.redis_db import release_rate_limit

    try:
        release_rate_limit(key, APP_NOTIFICATION_RATE_LIMIT_POLICY)
    except Exception as error:
        logger.warning('Notification rate limit refund failed: %s', type(error).__name__)


def _default_sync_delivery(
    user_id: str,
    title: str,
    body: str,
    data: Optional[dict[str, Any]],
    before_send: Optional[Callable[[], bool]] = None,
) -> Optional[int]:
    # Keep the transport import lazy: intent and policy tests do not need Firebase.
    from utils.notifications import send_notification_result

    return send_notification_result(user_id, title, body, data, before_send=before_send, raise_on_send_error=True)


async def _default_async_delivery(user_id: str, title: str, body: str, data: Optional[dict[str, Any]]) -> Optional[int]:
    from utils.notifications import send_notification_async

    return await send_notification_async(user_id, title, body, data, raise_on_send_error=True)


class NotificationDispatcher:
    """Own notification policy decisions, then delegate accepted intents to FCM."""

    def __init__(
        self,
        *,
        reserve: RateLimitReserve = _default_reserve,
        sync_delivery: SyncDelivery = _default_sync_delivery,
        async_delivery: AsyncDelivery = _default_async_delivery,
        clock: Clock = _utc_now,
        deletion_blocks: Optional[Callable[[str], bool]] = None,
    ) -> None:
        self._reserve = reserve
        self._sync_delivery = sync_delivery
        self._async_delivery = async_delivery
        self._clock = clock
        self._deletion_blocks = deletion_blocks or account_deletion_blocks_user_work

    def _deletion_outcome(self, intent: NotificationIntent) -> Optional[NotificationDispatchOutcome]:
        if self._deletion_blocks is None:
            return None
        try:
            blocked = self._deletion_blocks(intent.user_id)
        except Exception as error:
            logger.error(
                'notification suppressed uid=%s reason=deletion_authority_unavailable exception_type=%s',
                intent.user_id,
                type(error).__name__,
            )
            return NotificationDispatchOutcome(
                NotificationDispatchStatus.SUPPRESSED,
                reason='deletion_authority_unavailable',
            )
        if blocked:
            logger.info(
                'notification suppressed uid=%s kind=%s reason=account_pending_deletion',
                intent.user_id,
                intent.kind.value,
            )
            return NotificationDispatchOutcome(
                NotificationDispatchStatus.SUPPRESSED,
                reason='account_pending_deletion',
            )
        return None

    def _apply_policy(self, intent: NotificationIntent) -> tuple[Optional[NotificationDispatchOutcome], str | None]:
        if intent.policy == NotificationPolicy.DIRECT:
            return None, None
        if intent.policy != NotificationPolicy.EXTERNAL_APP_HOURLY or not intent.app_id:
            raise ValueError(f'notification policy {intent.policy.value} requires an app_id')

        now = self._clock()
        window_seconds = APP_NOTIFICATION_WINDOW_SECONDS - (int(now.timestamp()) % APP_NOTIFICATION_WINDOW_SECONDS)
        bucket = f'{intent.app_id}:{intent.user_id}:{now.strftime("%Y-%m-%d-%H")}'
        allowed, remaining, reset_seconds = self._reserve(
            bucket,
            APP_NOTIFICATION_RATE_LIMIT_POLICY,
            APP_NOTIFICATION_LIMIT,
            window_seconds,
        )
        rate_limit = NotificationRateLimit(
            limit=APP_NOTIFICATION_LIMIT,
            remaining=remaining,
            reset_seconds=reset_seconds,
            retry_after_seconds=0 if allowed else reset_seconds,
        )
        if allowed:
            return NotificationDispatchOutcome(NotificationDispatchStatus.DISPATCHED, rate_limit=rate_limit), bucket

        logger.info(
            'notification suppressed uid=%s kind=%s source=%s reason=rate_limit',
            intent.user_id,
            intent.kind.value,
            intent.source,
        )
        return (
            NotificationDispatchOutcome(
                NotificationDispatchStatus.SUPPRESSED,
                rate_limit=rate_limit,
                reason='rate_limit',
            ),
            None,
        )

    @staticmethod
    def _not_pushed(policy_outcome: Optional[NotificationDispatchOutcome]) -> NotificationDispatchOutcome:
        return NotificationDispatchOutcome(
            NotificationDispatchStatus.DISPATCHED,
            rate_limit=policy_outcome.rate_limit if policy_outcome else None,
            reason='push_not_requested',
            delivered=0,
        )

    def dispatch(self, intent: NotificationIntent) -> NotificationDispatchOutcome:
        deletion_outcome = self._deletion_outcome(intent)
        if deletion_outcome is not None:
            return deletion_outcome
        policy_outcome, bucket = self._apply_policy(intent)
        if policy_outcome and policy_outcome.status == NotificationDispatchStatus.SUPPRESSED:
            return policy_outcome
        if not intent.push:
            return self._not_pushed(policy_outcome)

        try:
            if intent.before_send is None:
                delivered = self._sync_delivery(intent.user_id, intent.title, intent.body, dict(intent.data))
            else:
                delivered = self._sync_delivery(
                    intent.user_id, intent.title, intent.body, dict(intent.data), before_send=intent.before_send
                )
        except Exception:
            if bucket is not None:
                _refund_slot(bucket)
            logger.exception(
                'notification delivery failed uid=%s kind=%s source=%s',
                intent.user_id,
                intent.kind.value,
                intent.source,
            )
            return NotificationDispatchOutcome(
                NotificationDispatchStatus.FAILED,
                rate_limit=policy_outcome.rate_limit if policy_outcome else None,
                reason='delivery_failed',
            )

        logger.info(
            'notification dispatched uid=%s kind=%s source=%s',
            intent.user_id,
            intent.kind.value,
            intent.source,
        )
        return NotificationDispatchOutcome(
            NotificationDispatchStatus.DISPATCHED,
            rate_limit=policy_outcome.rate_limit if policy_outcome else None,
            delivered=delivered,
        )

    async def dispatch_async(self, intent: NotificationIntent) -> NotificationDispatchOutcome:
        if intent.before_send is not None:
            raise ValueError('before_send is honoured by sync dispatch only')
        deletion_outcome = self._deletion_outcome(intent)
        if deletion_outcome is not None:
            return deletion_outcome
        policy_outcome, bucket = self._apply_policy(intent)
        if policy_outcome and policy_outcome.status == NotificationDispatchStatus.SUPPRESSED:
            return policy_outcome
        if not intent.push:
            return self._not_pushed(policy_outcome)

        try:
            delivered = await self._async_delivery(intent.user_id, intent.title, intent.body, dict(intent.data))
        except Exception:
            if bucket is not None:
                from utils.executors import db_executor, run_blocking

                await run_blocking(db_executor, _refund_slot, bucket)
            logger.exception(
                'notification delivery failed uid=%s kind=%s source=%s',
                intent.user_id,
                intent.kind.value,
                intent.source,
            )
            return NotificationDispatchOutcome(
                NotificationDispatchStatus.FAILED,
                rate_limit=policy_outcome.rate_limit if policy_outcome else None,
                reason='delivery_failed',
            )

        logger.info(
            'notification dispatched uid=%s kind=%s source=%s',
            intent.user_id,
            intent.kind.value,
            intent.source,
        )
        return NotificationDispatchOutcome(
            NotificationDispatchStatus.DISPATCHED,
            rate_limit=policy_outcome.rate_limit if policy_outcome else None,
            delivered=delivered,
        )


_dispatcher = NotificationDispatcher(deletion_blocks=account_deletion_blocks_user_work)


def dispatch_notification(intent: NotificationIntent) -> NotificationDispatchOutcome:
    return _dispatcher.dispatch(intent)


async def dispatch_notification_async(intent: NotificationIntent) -> NotificationDispatchOutcome:
    return await _dispatcher.dispatch_async(intent)


def _action_item_reminder_delivery(
    user_id: str, title: str, body: str, data: Optional[dict[str, Any]]
) -> Optional[int]:
    # Preserve the existing silent background scheduling transport, not a visible alert.
    from utils.notifications import send_action_item_data_message

    assert data is not None
    send_action_item_data_message(
        user_id,
        data['action_item_id'],
        data['description'],
        data['due_at'],
        completed=bool(data.get('completed')),
        status=data.get('status'),
        deleted=bool(data.get('deleted')),
    )
    return None


def dispatch_action_item_reminder(
    *,
    user_id: str,
    action_item_id: str,
    description: str,
    due_at: str,
    completed: bool = False,
    status: Optional[str] = None,
    deleted: bool = False,
) -> NotificationDispatchOutcome:
    intent = NotificationIntent(
        user_id=user_id,
        title='',
        body='',
        source='action_item_refresh',
        kind=NotificationKind.ACTION_ITEM_REMINDER,
        data={
            'action_item_id': action_item_id,
            'description': description,
            'due_at': due_at,
            'completed': completed,
            'status': status,
            'deleted': deleted,
        },
    )
    return NotificationDispatcher(
        sync_delivery=_action_item_reminder_delivery,
        deletion_blocks=account_deletion_blocks_user_work,
    ).dispatch(intent)


def _merge_completed_delivery(user_id: str, title: str, body: str, data: Optional[dict[str, Any]]) -> Optional[int]:
    # Retain the existing data-only, high-priority background invalidation.
    from utils.notifications import send_merge_completed_message

    assert data is not None
    send_merge_completed_message(user_id, data['merged_conversation_id'], data['removed_conversation_ids'])
    return None


def dispatch_merge_completed(
    user_id: str, merged_conversation_id: str, removed_conversation_ids: list[str]
) -> NotificationDispatchOutcome:
    intent = NotificationIntent(
        user_id=user_id,
        title='',
        body='',
        source='conversation_merge',
        kind=NotificationKind.CONVERSATION_MERGE,
        data={'merged_conversation_id': merged_conversation_id, 'removed_conversation_ids': removed_conversation_ids},
    )
    return NotificationDispatcher(
        sync_delivery=_merge_completed_delivery,
        deletion_blocks=account_deletion_blocks_user_work,
    ).dispatch(intent)
