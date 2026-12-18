"""Operational gates for billing ingestion and payment recovery."""

# LIFECYCLE: permanent

import os
from typing import Literal

TrialDeclinePushMode = Literal['off', 'dry_run', 'on']


def webhook_ledger_enabled() -> bool:
    return os.getenv('BILLING_WEBHOOK_LEDGER_ENABLED', 'false').strip().lower() == 'true'


def stripe_dunning_grace_enabled() -> bool:
    """Off unless exactly true; on keeps the paid plan through a payable Stripe past_due renewal."""
    return os.getenv('STRIPE_DUNNING_GRACE_ENABLED', 'false').strip().lower() == 'true'


def payment_recovery_notification_enabled() -> bool:
    """On unless set off; gates only the failed-renewal push scheduler."""
    return os.getenv('PAYMENT_RECOVERY_NOTIFICATION_ENABLED', 'true').strip().lower() not in {
        '0',
        'false',
        'off',
        'no',
    }


def creator_app_subscription_isolation_enabled() -> bool:
    """On unless set off; a creator-app (metadata app_id) subscription event never touches the consumer plan."""
    return os.getenv('CREATOR_APP_SUBSCRIPTION_ISOLATION_ENABLED', 'true').strip().lower() not in {
        '0',
        'false',
        'off',
        'no',
    }


def trial_decline_push_mode() -> TrialDeclinePushMode:
    """off (default) | dry_run | on; any other value is off. Gates only the declined-first-trial-charge push."""
    value = os.getenv('TRIAL_DECLINE_PUSH_MODE', 'off').strip().lower()
    if value == 'on':
        return 'on'
    if value == 'dry_run':
        return 'dry_run'
    return 'off'


def payment_issue_monthly_switch_enabled() -> bool:
    """On unless set off; off hides payment_issue.monthly_switch and refuses the switch endpoint."""
    return os.getenv('PAYMENT_ISSUE_MONTHLY_SWITCH_ENABLED', 'true').strip().lower() not in {
        '0',
        'false',
        'off',
        'no',
    }
