"""Store the plan after a declined yearly charge moved to monthly, by a tap or by the server.

One writer for both paths (routers/monthly_switch.py and utils/auto_monthly_runner.py), so the stored
plan and paid access are the same whoever made the move. The Stripe webhook converges later.
"""

import database.users as users_db
from config.stt_cap_dispatch import any_execution_admission_enabled as funded_processing_enabled
from database import action_items as action_items_db, conversations as conversations_db, memories as memories_db
from database import redis_db
from utils.fair_use import clear_fair_use_on_upgrade
from utils.subscription import get_plan_limits, get_plan_type_from_price_id, is_paid_plan
from utils.subscription_state_machine import project_subscription


def store(uid: str, price_id: str, previous, updated: dict) -> None:
    """Store the switched plan now and restore paid access, as the upgrade path does."""
    # The move leaves only an active subscription on the plan's monthly price.
    plan = get_plan_type_from_price_id(updated['items']['data'][0]['price']['id'])
    new_subscription = project_subscription(updated, plan, get_plan_limits(plan))
    if not new_subscription:
        return
    users_db.update_user_subscription(uid, new_subscription.model_dump())
    redis_db.set_credits_invalidation_signal(uid)
    if is_paid_plan(new_subscription.plan):
        conversations_db.unlock_all_conversations(uid)
        memories_db.unlock_all_memories(uid)
        action_items_db.unlock_all_action_items(uid)
        clear_fair_use_on_upgrade(uid)
        if funded_processing_enabled(uid):
            from utils.processing_backlog_worker import plan_changed

            plan_changed(uid, price_id, previous, new_subscription, updated.get('status'))
