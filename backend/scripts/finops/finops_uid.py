"""Dependency-free user identity keys for FinOps artifacts."""

import hashlib


def uid_hash(uid: str) -> str:
    """Hash the original UID so artifacts join on the same user-day key."""
    return hashlib.sha256(uid.encode()).hexdigest()[:16]
