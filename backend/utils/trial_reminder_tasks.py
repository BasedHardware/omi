"""Durable scheduling and OIDC binding for annual trial reminders."""

import os
import time
from typing import Mapping

from fastapi import Request

from models.users import PlanType
from utils import cloud_tasks
from utils.subscription import get_plan_type_from_price_id

ENABLED_ENV = 'TRIAL_ENDING_REMINDER_ENABLED'
QUEUE_ENV = 'TRIAL_ENDING_REMINDER_TASKS_QUEUE'
HANDLER_URL_ENV = 'TRIAL_ENDING_REMINDER_HANDLER_URL'
AUDIENCE_ENV = 'TRIAL_ENDING_REMINDER_TASKS_OIDC_AUDIENCE'
REMINDER_LEAD_SECONDS = 48 * 60 * 60
# Cloud Tasks rejects schedule times more than 30 days out. Stripe sends
# trial_will_end near the trial end, so later events can enqueue the task then.
MAX_SCHEDULE_AHEAD_SECONDS = 30 * 24 * 60 * 60
TASK_PATH = '/v2/internal/payments/trial-ending-reminder/run'


def enabled() -> bool:
    """Default off; both the scheduler and worker must be explicitly enabled."""
    return os.getenv(ENABLED_ENV, 'false').strip().lower() in {'true', '1', 'yes', 'on'}


def handler_url() -> str:
    return os.getenv(HANDLER_URL_ENV, '').strip()


def audience() -> str:
    return os.getenv(AUDIENCE_ENV, '').strip() or handler_url()


def is_annual_trial(subscription: Mapping) -> bool:
    if subscription.get('status') != 'trialing':
        return False
    items = (subscription.get('items') or {}).get('data') or []
    if len(items) != 1:
        return False
    price = items[0].get('price') or {}
    price_id = price.get('id')
    if (price.get('recurring') or {}).get('interval') != 'year' or not isinstance(price_id, str):
        return False
    try:
        return get_plan_type_from_price_id(price_id) == PlanType.unlimited_v2
    except ValueError:
        return False


def task_id(subscription_id: str, trial_end: int) -> str:
    return f'trial-ending-{subscription_id}-{trial_end}'


def schedule(uid: str, subscription: Mapping, *, now: int | None = None) -> str:
    """Enqueue one task for T−48h, or immediately when an eligible trial is already inside it.

    The subscription id and end time form the durable task name. Reschedules get a new name;
    old tasks are harmless because the worker compares both values with a live Stripe read.
    """
    if not enabled():
        return 'disabled'
    subscription_id = subscription.get('id')
    metadata = subscription.get('metadata') or {}
    trial_end = subscription.get('trial_end')
    current_time = int(time.time()) if now is None else now
    if (
        not isinstance(uid, str)
        or not uid
        or not isinstance(subscription_id, str)
        or not subscription_id
        or metadata.get('uid') != uid
        or not isinstance(trial_end, int)
        or isinstance(trial_end, bool)
        or trial_end <= current_time
        or not is_annual_trial(subscription)
        or subscription.get('cancel_at_period_end')
        or subscription.get('cancel_at')
        or subscription.get('collection_method', 'charge_automatically') != 'charge_automatically'
    ):
        return 'ineligible'

    scheduled_at = max(current_time, trial_end - REMINDER_LEAD_SECONDS)
    if scheduled_at - current_time > MAX_SCHEDULE_AHEAD_SECONDS:
        return 'deferred'
    queue = os.getenv(QUEUE_ENV, '').strip()
    url = handler_url()
    if not queue or not url:
        raise cloud_tasks.TaskBindingError('Trial reminder dispatch is enabled but its task binding is incomplete')
    created = cloud_tasks.enqueue_named_task(
        queue,
        url,
        task_id(subscription_id, trial_end),
        {'uid': uid, 'subscription_id': subscription_id, 'trial_end': trial_end},
        audience=audience(),
        schedule_at=scheduled_at,
    )
    return 'scheduled' if created else 'duplicate'


def verify_task(request: Request) -> int:
    """Reject task traffic unless this host has the matching Cloud Tasks OIDC binding."""
    return cloud_tasks.verify_configured_cloud_tasks_oidc(
        request,
        audience=audience(),
        invoker_sa=os.getenv('SYNC_TASKS_INVOKER_SA', '').strip(),
    )
