"""Paused canonical-memory-outbox-drain. One explicit invocation per approved slot.

Only a pre-reserved test window can supply candidates. The activation layer
must supply a metered client and enforce provider RPC deadlines. Never infer
authorization from the users or events found in the outbox.
"""

from __future__ import annotations

import argparse
from pathlib import Path
from datetime import datetime, timedelta, timezone
from typing import Any, Callable
from uuid import uuid4

from config.memory_outbox_drain import canonical_memory_outbox_drain_enabled
from database._client import get_firestore_client
from database.memory_outbox_worker import ExactCandidate, run_memory_outbox_transaction
from utils.memory.short_term_promotion import drain_canonical_outbox_candidate

CONTROL = "memory_outbox_drain/canary"
WINDOW_READS = 20_000
DELIVERY_READS = 12_000
EVENT_READS = 100


class DrainPaused(RuntimeError):
    """No further claims until the operator reconciles the window."""


def _reserve(transaction, ref, now, run_id, authorized_test_uids):
    state = ref.get(transaction=transaction).to_dict() or {}
    if state.get("phase") != "ready" or state.get("reserved_reads") != WINDOW_READS:
        raise DrainPaused("missing reservation or paused")
    slot = (now - state["starts_at"]) // timedelta(minutes=5)
    if not 0 <= slot < 6 or slot != state["next_slot"]:
        raise DrainPaused("duplicate, missed or expired slot")
    batch = state["batches"][slot]["events"]
    expired = sum(row["expired"] is True for row in batch)
    if not batch or expired > 4 or len(batch) - expired > 16:
        raise DrainPaused("invalid fixture count")
    for row in batch:
        if row["uid"] not in authorized_test_uids or type(row["expired"]) is not bool:
            raise DrainPaused("unauthorized fixture")
    spent = state["delivery_reads_reserved"]
    if not 0 <= spent <= DELIVERY_READS - len(batch) * EVENT_READS:
        raise DrainPaused("delivery reservation exhausted")
    # Burn the entire batch before any claims. Even a killed process leaves
    # the gate closed and the next uncheckpointed event identifiable.
    transaction.update(
        ref,
        {
            "phase": "running",
            "run_id": run_id,
            "checkpoint": 0,
            "next_slot": slot + 1,
            "delivery_reads_reserved": spent + len(batch) * EVENT_READS,
        },
    )
    return batch, min(now + timedelta(seconds=240), state["starts_at"] + timedelta(minutes=5 * (slot + 1)))


def _owned(state, run_id):
    if state.get("phase") != "running" or state.get("run_id") != run_id:
        raise DrainPaused("canary stopped")


def _checkpoint(transaction, ref, run_id, count, phase):
    state = ref.get(transaction=transaction).to_dict() or {}
    _owned(state, run_id)
    transaction.update(ref, {"checkpoint": count, "phase": phase})


def run_canary_slot(
    *,
    db_client: Any,
    authorized_test_uids: frozenset[str],
    clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
) -> int:
    """Run one five-minute slot. Independent readback must release the next."""
    if not authorized_test_uids:
        raise DrainPaused("no authorized test accounts")
    run_id = uuid4().hex
    ref = db_client.document(CONTROL)
    batch, deadline = run_memory_outbox_transaction(db_client, _reserve, ref, clock(), run_id, authorized_test_uids)

    def guard():
        _owned(ref.get().to_dict() or {}, run_id)
        if clock() + timedelta(seconds=30) >= deadline:
            raise DrainPaused("execution deadline")

    count = 0
    try:
        for row in batch:
            result = drain_canonical_outbox_candidate(
                row["uid"],
                db_client=db_client,
                run_id=run_id,
                candidate=ExactCandidate(row["event_id"], row["expired"], clock, guard),
            )
            if (
                result["errors"]
                or result["delivered_count"] != 1
                or result["barrier_count"]
                or result["stale_settled_count"]
                or clock() >= deadline
            ):
                raise DrainPaused("candidate did not converge")
            count += 1
            phase = "awaiting_verification" if count == len(batch) else "running"
            run_memory_outbox_transaction(db_client, _checkpoint, ref, run_id, count, phase)
    except Exception:
        run_memory_outbox_transaction(db_client, _checkpoint, ref, run_id, count, "paused")
        raise
    return count


def main(argv: list[str] | None = None) -> None:
    """Run one reserved slot with an independently mounted test-account list."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--test-uids-file", required=True, type=Path, help="One authorized test UID per line")
    args = parser.parse_args(argv)
    if not canonical_memory_outbox_drain_enabled():
        raise SystemExit("Canonical memory drain disabled")
    uids = frozenset(
        line.strip() for line in args.test_uids_file.read_text(encoding="utf-8").splitlines() if line.strip()
    )
    if not uids:
        parser.error("Empty test account allowlist")
    count = run_canary_slot(db_client=get_firestore_client(), authorized_test_uids=uids)
    print(f"Delivered {count} events. Awaiting independent verification.")


if __name__ == "__main__":
    main()
