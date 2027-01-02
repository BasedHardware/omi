"""Operational entrypoints for the client telemetry collector.

sol blockers closed here:
- seal_day had no production caller: `seal_settled_day` is the cron-invocable,
  late-arrival-aware wrapper (refuses to seal today or a day with an in-flight
  write; idempotent re-seal refreshes the receipt after late arrivals).
- retention beyond query hiding: `purge_expired_observations` physically deletes
  dedup/observation/attempt documents whose `expires_at` has passed (the 30-day
  restricted-observation / 48-hour dedup budgets are stamped on write).
- actor/channel classification: `channel_roster` supplies the durable roster the
  router hands to `query_is_stale`; unmatched actors are excluded only once the
  roster is populated, otherwise the feed stays honestly partial.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from google.cloud.firestore_v1.base_query import FieldFilter

from config.client_telemetry import STALE_AFTER, TelemetryContractError, iso_z
from database import client_telemetry as store
from database.client_telemetry import (
    ATTEMPTS,
    DEDUP,
    OBSERVATIONS,
    ROSTER,
    run_telemetry_transaction,
    seal_day,
)


def _telemetry_ref(client: Any, collection: str, document_id: str) -> Any:
    """Module-bound passthrough so tests patching store internals keep working."""
    return store.ref(client, collection, document_id)


def _default_client():
    # Resolve through the module so test doubles that patch
    # store.get_firestore_client are honored (import-time binding would bypass).
    return store.get_firestore_client()


logger = logging.getLogger(__name__)

PURGE_BATCH = 300


def _require_day(day: str) -> None:
    if len(day) != 10 or day[4] != "-" or day[7] != "-":
        raise TelemetryContractError(422, "telemetry_invalid", "day must be YYYY-MM-DD")


def seal_settled_day(
    day: str,
    *,
    firestore_client: Any = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Seal a *settled* day (strictly before today, UTC).

    Late-arrival aware: a day may still receive late observations for up to the
    aggregate-retention window, so sealing is idempotent — re-running refreshes
    the receipt. Refuses today (unsettled) and refuses a day whose last accepted
    write is younger than STALE_AFTER (a batch may be in flight).
    """
    _require_day(day)
    moment = now or datetime.now(timezone.utc)
    if moment.tzinfo is None:
        raise TelemetryContractError(422, "telemetry_invalid", "clock must be timezone-aware")
    today = moment.astimezone(timezone.utc).date()
    try:
        parsed = datetime.strptime(day, "%Y-%m-%d").date()
    except ValueError as error:
        raise TelemetryContractError(422, "telemetry_invalid", "day must be YYYY-MM-DD") from error
    if parsed >= today:
        raise TelemetryContractError(422, "telemetry_invalid", "refuse to seal an unsettled day")
    client = firestore_client if firestore_client is not None else _default_client()
    return seal_day(day, firestore_client=client, now=moment, minimum_idle=STALE_AFTER)


def _telemetry_read_direct(client: Any, collection: str, document_id: str) -> dict[str, Any] | None:
    snapshot = _telemetry_ref(client, collection, document_id).get()
    if not getattr(snapshot, "exists", False):
        return None
    data = snapshot.to_dict()
    return data if isinstance(data, dict) else None


def enroll_channel(
    owner: str,
    channel: str,
    *,
    firestore_client: Any = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Register an actor's channel in the durable roster."""
    if not owner.strip():
        raise TelemetryContractError(401, "telemetry_unauthorized", "owner is required")
    if channel not in {"production", "beta"}:
        raise TelemetryContractError(422, "telemetry_invalid", "channel must be production or beta")
    moment = now or datetime.now(timezone.utc)
    client = firestore_client if firestore_client is not None else _default_client()
    # The roster is keyed by the raw owner id: voice aggregate rows carry
    # actor_id = owner, so enrollment and query lookup must use the same key.
    document = {"owner": owner, "channel": channel, "updated_at": moment}

    def callback(transaction: Any) -> dict[str, Any]:
        transaction.set(_telemetry_ref(client, ROSTER, owner), document)
        return document

    return run_telemetry_transaction(client, callback)


def channel_roster(
    owners: set[str],
    *,
    firestore_client: Any = None,
) -> dict[str, str] | None:
    """Read the roster subset for `owners`.

    Returns None when the roster collection is empty (deployment has not been
    seeded): the query then stays honestly `classification_partial` instead of
    pretending unknown actors were classified.
    """
    if not owners:
        return {}
    client = firestore_client if firestore_client is not None else _default_client()
    mapping: dict[str, str] = {}
    for owner in owners:
        document = _telemetry_read_direct(client, ROSTER, owner)
        if isinstance(document, dict) and document.get("channel") in {"production", "beta"}:
            mapping[owner] = document["channel"]
    if mapping or next(iter(client.collection(ROSTER).limit(1).stream()), None) is not None:
        return mapping
    return None


def purge_expired_observations(
    *,
    firestore_client: Any = None,
    now: datetime | None = None,
    batch_limit: int = PURGE_BATCH,
) -> dict[str, int]:
    """Physically delete expired dedup/observation/attempt documents.

    Contract retention is stamped on write (dedup 48h, observations 30d, owner
    joins ride the observation document). This is the durable cleanup pass the
    contract requires beyond query-time hiding. Returns per-collection counts.
    """
    moment = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    client = firestore_client if firestore_client is not None else _default_client()
    # Stored UTC strings may omit the fractional part. Include the whole
    # boundary second, then compare parsed datetimes before deleting.
    cutoff = iso_z(moment.replace(microsecond=0) + timedelta(seconds=1))
    removed: dict[str, int] = {}
    for collection in (DEDUP, OBSERVATIONS, ATTEMPTS):
        cutoff_expired: list[Any] = []
        candidates = client.collection(collection).where(filter=FieldFilter('expires_at', '<', cutoff))
        for snapshot in candidates.limit(batch_limit).stream():
            data = snapshot.to_dict() if hasattr(snapshot, "to_dict") else None
            expires_at = (data or {}).get("expires_at")
            if not isinstance(expires_at, str):
                continue
            text = expires_at[:-1] + "+00:00" if expires_at.endswith("Z") else expires_at
            try:
                expiry = datetime.fromisoformat(text)
            except ValueError:
                continue
            if expiry.tzinfo is None:
                expiry = expiry.replace(tzinfo=timezone.utc)
            if expiry <= moment:
                cutoff_expired.append(snapshot)
        deleted = 0
        for snapshot in cutoff_expired:
            reference = getattr(snapshot, "reference", None)
            if reference is not None and getattr(reference, "delete", None) is not None:
                reference.delete()
                deleted += 1
        removed[collection] = deleted
    return removed
