"""Content-free delivery terminal counters. No alarm is armed by this module."""

from functools import wraps
import logging
from typing import Any, Awaitable, Callable, TypeVar, cast, overload

from prometheus_client import Counter
from database.firestore_workload import firestore_workload
from utils.conversations.v3 import Conflict as V3Conflict
from utils.observability.reasons import (
    DeliveryOutcome,
    ReasonFamily,
    TaskAppFailureReason,
    reason_label,
    reason_values,
)

logger = logging.getLogger(__name__)

DELIVERY_OUTCOME = Counter(
    'omi_delivery_outcome_total',
    'Durable summary, sync processing and action export terminal attempts',
    ['kind', 'outcome'],
)
TASK_APP_FAILURES = Counter(
    'omi_task_app_failures_total',
    'Tasks that did not reach the to-do app the person chose, by app and closed reason',
    ['app', 'reason'],
)
TASK_APPS = frozenset({'apple_reminders', 'asana', 'clickup', 'google_tasks', 'todoist'})
KINDS = frozenset({'summary', 'sync', 'action_item_export'})
OUTCOMES = reason_values(DeliveryOutcome)
AsyncFunction = TypeVar('AsyncFunction', bound=Callable[..., Awaitable[Any]])
SyncFunction = TypeVar('SyncFunction', bound=Callable[..., Any])
Result = TypeVar('Result')


def record_delivery(kind: str, outcome: str, count: int = 1) -> None:
    # Reject unknown values before creating a child: IDs/text cannot become
    # labels, even when a future caller accidentally supplies them.
    if kind in KINDS and outcome in OUTCOMES and count > 0:
        DELIVERY_OUTCOME.labels(kind=kind, outcome=reason_label(ReasonFamily.DELIVERY, outcome, DeliveryOutcome)).inc(
            count
        )


def record_task_app_failure(app_key: object, reason: TaskAppFailureReason) -> None:
    """``app_key`` is client-written text, so an unknown one is counted as ``other``."""
    app = app_key if isinstance(app_key, str) and app_key in TASK_APPS else 'other'
    TASK_APP_FAILURES.labels(
        app=app, reason=reason_label(ReasonFamily.TASK_APP_FAILURE, reason, TaskAppFailureReason)
    ).inc()
    logger.warning('event=task_app_failure app=%s reason=%s', app, reason.value)


def task_app_status_reason(status_code: object) -> TaskAppFailureReason:
    """The reason behind an HTTP answer other than success."""
    if status_code == 401:
        return TaskAppFailureReason.SIGN_IN_EXPIRED
    if status_code in (404, 410):
        return TaskAppFailureReason.NOT_FOUND
    if status_code == 429:
        return TaskAppFailureReason.RATE_LIMITED
    if isinstance(status_code, int) and 400 <= status_code < 500:
        return TaskAppFailureReason.REJECTED
    return TaskAppFailureReason.PROVIDER_ERROR


def observe_action_export(function: AsyncFunction) -> AsyncFunction:
    """Count the public single-item or batch terminal once, including no-ops."""

    @wraps(function)
    async def counted(*args: Any, **kwargs: Any) -> Any:
        try:
            result = await function(*args, **kwargs)
        except Exception:
            items = kwargs.get('action_items', args[1] if len(args) > 1 else None)
            record_delivery('action_item_export', 'failed', len(items) if isinstance(items, list) else 1)
            raise
        rows = result if isinstance(result, list) else [result[0] if isinstance(result, tuple) and result else result]
        for row in rows:
            reason = row.get('reason') if isinstance(row, dict) else None
            reason = reason if isinstance(reason, str) else None
            if not isinstance(row, dict):
                outcome = 'failed'  # Observation must not turn an opaque result into a new exception.
            elif reason in {'already_exported', 'no_default_integration'}:
                outcome = 'no_op'
            elif reason in {'lease_lost', 'client_handles_sync'} or (row.get('synced') and row.get('pending_device')):
                outcome = 'deferred'
            else:
                outcome = 'delivered' if row.get('synced') else 'failed'
            record_delivery('action_item_export', outcome)
        return result

    return cast(AsyncFunction, counted)


def summary_terminal_outcome(existing: dict[str, Any], write: dict[str, Any]) -> str | None:
    """Classify final committed processing output; no state/receipt changes."""
    if write.get('status') != 'completed' or not ({'summary_output_present', 'structured'} & write.keys()):
        return None
    if write.get('discarded'):
        return 'no_op'
    if (
        write.get('terminal_no_derived_effects')
        or write.get('deferred')
        or write.get('processing_deferred')
        or write.get('is_locked')
        or write.get('processing_state') == 'local_pending'
    ):
        return 'deferred'
    from utils.conversations.summary_delivery import present

    try:
        rich = write.get('summary_output_present')
        if rich is None:
            rich = present(write.get('structured'))
    except (AttributeError, TypeError, ValueError):
        return None  # Malformed observation must not reject an otherwise valid write.
    if not rich:
        from utils.conversations.minimum_derived import intentional_short_clip_minimum

        if intentional_short_clip_minimum(write):
            return 'no_op'
        return 'deferred'  # A kept minimum still owes its first summary.
    return (
        'no_op'
        if existing.get('structured') is not None and existing.get('structured') == write.get('structured')
        else 'delivered'
    )


def observe_sync_failures(function: SyncFunction) -> SyncFunction:
    """Successful/deferred returns are counted explicitly at their sites."""

    @wraps(function)
    def counted(*args: Any, **kwargs: Any) -> Any:
        try:
            # The shared source loader can classify this callback once it has
            # the row. Mixed intake before that read stays unscoped.
            with firestore_workload(None):
                return function(*args, **kwargs)
        except V3Conflict as error:
            if str(error) == 'account_deletion':
                from utils.conversations.summary_delivery import PROCESS_CONTEXT

                context = PROCESS_CONTEXT.get()
                if context is not None:
                    context['blocked_reason'] = 'account_deletion'
                return sync_result('no_op')
            record_delivery('sync', 'failed')
            raise
        except Exception as error:
            outcome = (
                'deferred'
                if type(error).__name__
                in {
                    'SummaryRepairSuperseded',
                    'SyncConversationPersistenceFenced',
                    'ProcessingDeferred',
                    # A sync write moved the revision mid-run; the enrichment consumer retries it.
                    'RefreshRevisionChanged',
                }
                else 'failed'
            )
            record_delivery('sync', outcome)
            raise

    return cast(SyncFunction, counted)


@overload
def sync_result(outcome: str) -> None: ...


@overload
def sync_result(outcome: str, result: Result) -> Result: ...


def sync_result(outcome: str, result: Any = None) -> Any:
    record_delivery('sync', outcome)
    return result


def sync_defer(context: dict[str, Any] | None, reason: str) -> None:
    if context is not None:
        context['defer_reason'] = reason
    return sync_result('deferred')


def sync_refreshed(
    row: dict[str, Any] | None,
    decode: Callable[[dict[str, Any]], Result],
    present: Callable[[Any], bool],
) -> Result | None:
    result = decode(row) if row else None
    return sync_result(_sync_outcome(row, present), result)


def _sync_outcome(value: Any, present: Callable[[Any], bool]) -> str:
    from utils.conversations.summary_delivery import field

    if field(value, 'discarded', False) is True:
        return 'no_op'
    if (
        any(
            field(value, name, False) is True
            for name in (
                'deferred',
                'processing_deferred',
                'terminal_no_derived_effects',
                'is_locked',
            )
        )
        or field(value, 'processing_state') == 'local_pending'
    ):
        return 'deferred'
    try:
        return 'delivered' if present(field(value, 'structured')) else 'deferred'
    except (AttributeError, TypeError, ValueError):
        return 'deferred'


def sync_done(result: Result) -> Result:
    from utils.conversations.summary_delivery import present

    return sync_result(_sync_outcome(result, present), result)
