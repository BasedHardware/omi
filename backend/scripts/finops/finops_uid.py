"""Dependency-free user identity keys for FinOps artifacts."""

import hashlib


def uid_hash(uid: str) -> str:
    """Hash a UID so artifacts join on the same user-day key.

    Surrounding whitespace is stripped first. Firestore document ids are already canonical, so
    this is a no-op for them; it makes a padded `metadata.uid` from Stripe join the same
    user-day row as the canonical id instead of disappearing from the trial join.
    """
    return hashlib.sha256(uid.strip().encode()).hexdigest()[:16]
