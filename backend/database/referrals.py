from __future__ import annotations

import logging
from typing import Any

from google.api_core import exceptions as google_exceptions
from google.cloud import firestore

from database._client import get_customer_firestore_client, run_transactional
from database.fsr_read_cache import writing
from utils.referrals import referral_claim_patch

logger = logging.getLogger(__name__)


def claim_referral_trial(
    referred_uid: str,
    referrer_uid: str,
    *,
    is_new_user: bool,
    firestore_client: Any | None = None,
) -> tuple[bool, str]:
    """Atomically grant the referred account its one-time 30-day Omi Pro entitlement.

    A uid that changes under ``.strip()`` is rejected instead of normalised:
    stripping would silently target a different Firestore document id.

    A genuine Firestore failure raises to the caller instead of returning
    ``(False, 'transaction_failed')``. The signup flow's handler records
    that loss through its existing ``record_fallback(outcome='degraded')``
    path, and the claim endpoint answers 503 so the client can retry.
    Programming errors are never reported as a database failure.
    """
    if (
        not isinstance(referred_uid, str)
        or not referred_uid.strip()
        or referred_uid != referred_uid.strip()
    ):
        return False, "invalid_referred_uid"
    if (
        not isinstance(referrer_uid, str)
        or not referrer_uid.strip()
        or referrer_uid != referrer_uid.strip()
    ):
        return False, "invalid_referrer_uid"

    try:
        client = firestore_client or get_customer_firestore_client()
        user_ref = client.collection('users').document(referred_uid)

        @firestore.transactional
        def apply(transaction: Any) -> tuple[bool, str]:
            snapshot = user_ref.get(transaction=transaction)
            patch, reason = referral_claim_patch(
                referred_uid=referred_uid,
                referrer_uid=referrer_uid,
                is_new_user=is_new_user,
                user_data=snapshot.to_dict() if snapshot.exists else None,
            )
            if patch is None:
                return False, reason
            transaction.set(user_ref, patch, merge=True)
            return True, reason

        with writing('subscription_cache', referred_uid):
            return run_transactional(client, apply)
    except google_exceptions.GoogleAPIError as exc:
        logger.warning(
            "referral_claim_failed uid=%s referrer=%s error=%s",
            referred_uid,
            referrer_uid,
            exc,
            exc_info=True,
        )
        raise
