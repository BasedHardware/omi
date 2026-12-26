"""Operational gates for billing ingestion and payment recovery."""

# LIFECYCLE: permanent

import os
from typing import Literal

from config.refactor_modes import cohort_bucket, uid_digest

TrialDeclinePushMode = Literal['off', 'dry_run', 'on']


def webhook_ledger_enabled() -> bool:
    return os.getenv('BILLING_WEBHOOK_LEDGER_ENABLED', 'false').strip().lower() == 'true'


def stripe_dunning_grace_source(uid: str) -> Literal['all', 'uid', 'percent'] | None:
    """The global switch takes precedence, then explicit digests, then the stable rollout bucket."""
    if os.getenv('STRIPE_DUNNING_GRACE_ENABLED', 'false').strip().lower() == 'true':
        return 'all'
    if not uid:
        return None
    digests = os.getenv('STRIPE_DUNNING_GRACE_ENABLED_SERVE_UID_SHA256S', '')
    if digests and uid_digest(uid) in {entry.strip().lower() for entry in digests.split(',')}:
        return 'uid'
    try:
        percent = float(os.getenv('STRIPE_DUNNING_GRACE_ENABLED_SERVE_PERCENT', '0'))
    except ValueError:
        return None
    if 0 < percent <= 100 and cohort_bucket(uid, 'stripe_dunning_grace') < percent:
        return 'percent'
    return None


def stripe_dunning_grace_enabled(uid: str) -> bool:
    return stripe_dunning_grace_source(uid) is not None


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
