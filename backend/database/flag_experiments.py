"""Stored arms of the server-assigned experiments (``utils/flag_experiments.py``).

``users/{uid}.flag_experiments.<key>``: ``{arm, assigned_at, platform, build, exposed_at}``. One
read of the account document returns every stored arm with the plan and pairing fields the
audience reads. The record lives on the account document so it goes with the account when it is
deleted.

Writes are nested ``set(merge=True)`` inside a transaction that first checks the document exists:
experiment keys contain hyphens, which a dotted ``update`` path refuses, and a merge on its own
would recreate a deleted profile.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from google.cloud.firestore_v1 import transactional

from database._client import get_firestore_client, run_transactional

USER_FIELD = 'flag_experiments'
# What the audience reads (``utils.flag_experiments.Facts``); the enrolment preview selects them too.
AUDIENCE_FIELDS = ['subscription', 'first_device_paired_at', 'paired_pendants', 'paywall_tests', 'onboarding']
_USER_FIELDS = [USER_FIELD, *AUDIENCE_FIELDS]
READ_TIMEOUT_SECONDS = 3.0


def read_user(uid: str, *, firestore_client: Any = None) -> Optional[dict[str, Any]]:
    """The account's stored arms and audience fields; None when the account is gone."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    snapshot = client.collection('users').document(uid).get(field_paths=_USER_FIELDS, timeout=READ_TIMEOUT_SECONDS)
    return (snapshot.to_dict() or {}) if snapshot.exists else None


def _record(snapshot: Any, key: str) -> Optional[dict[str, Any]]:
    stored = (snapshot.to_dict() or {}).get(USER_FIELD)
    record = stored.get(key) if isinstance(stored, dict) else None
    return record if isinstance(record, dict) and record.get('arm') else None


def claim_arm(
    uid: str,
    key: str,
    arm: str,
    *,
    platform: Optional[str],
    build: Optional[int],
    now: datetime,
    firestore_client: Any = None,
) -> Optional[dict[str, Any]]:
    """Store the account's arm unless one is stored already, and return the stored record: the
    first writer wins, so two phones asking at once get one arm. None when the account is gone."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    ref = client.collection('users').document(uid)

    @transactional
    def claim(transaction: Any) -> Optional[dict[str, Any]]:
        snapshot = ref.get(transaction=transaction)
        if not snapshot.exists:
            return None
        existing = _record(snapshot, key)
        if existing is not None:
            return existing
        record: dict[str, Any] = {'arm': arm, 'assigned_at': now, 'platform': platform, 'build': build}
        transaction.set(ref, {USER_FIELD: {key: record}}, merge=True)
        return record

    return run_transactional(client, claim, transient=True)


def mark_exposed(uid: str, key: str, at: datetime, *, firestore_client: Any = None) -> None:
    """PostHog took the account's exposure for this experiment: it is not sent again."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    ref = client.collection('users').document(uid)

    @transactional
    def mark(transaction: Any) -> None:
        snapshot = ref.get(transaction=transaction)
        if snapshot.exists and _record(snapshot, key) is not None:
            transaction.set(ref, {USER_FIELD: {key: {'exposed_at': at}}}, merge=True)

    run_transactional(client, mark, transient=True)
