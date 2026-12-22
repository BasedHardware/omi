"""Aggregate PostHog outcomes for the pairing-gated annual trial experiment."""

from __future__ import annotations

import logging
from uuid import NAMESPACE_URL, uuid5

from utils.product_telemetry import emit_product_event

logger = logging.getLogger(__name__)

PAIRING_TRIAL_OUTCOME_EVENT = 'Pairing Gated Annual Trial Outcome'
PAIRING_TRIAL_OUTCOMES = frozenset(
    {'assigned', 'paired', 'trial_started', 'billed', 'switched', 'cancelled', 'refunded'}
)
PAIRING_TRIAL_ARMS = frozenset({'control', 'after_pairing'})


def record_pairing_trial_outcome(uid: str, arm: str, outcome: str) -> bool:
    """Emit one countable account/outcome event with only closed arm and outcome dimensions.

    The insert id is stable per account and outcome, so duplicate API or Stripe
    deliveries collapse to one PostHog event. It is not included as a customer
    property; only the account's existing analytics identity is used.
    """
    if not uid or arm not in PAIRING_TRIAL_ARMS or outcome not in PAIRING_TRIAL_OUTCOMES:
        return False
    insert_id = str(uuid5(NAMESPACE_URL, f'omi:{PAIRING_TRIAL_OUTCOME_EVENT}:{outcome}:{uid}'))
    logger.info('pairing_trial_event arm=%s outcome=%s', arm, outcome)
    return emit_product_event(
        uid=uid,
        event=PAIRING_TRIAL_OUTCOME_EVENT,
        properties={'arm': arm, 'outcome': outcome, '$insert_id': insert_id},
        server_assigned=True,
    )
