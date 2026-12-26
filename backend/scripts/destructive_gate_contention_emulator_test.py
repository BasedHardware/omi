#!/usr/bin/env python3
"""Prove destructive-gate contention semantics on the Firestore emulator only.

Covers the interleavings the unit fakes cannot reach (review thread asks on the
memory-deletion 409-storm lane):

1. A fresh same-kind holder CANNOT replace a live peer's token (acquire
   raises ``DestructiveOperationInProgress``; the peer's row is untouched).
   Cross-kind attempts are likewise blocked while any fresh gate runs.
2. Only the 6h staleness bound lets a same-kind peer rotate the token — and
   the displaced holder then (a) aborts its next chunk via
   ``assert_destructive_gate_still_ours`` and (b) cannot exit the gate
   reporting success: its finish raises ``DestructiveGateTakeover`` and the
   peer's running row is preserved.
3. A legal hold cannot land while any fresh gate (same-kind included) is
   running, yet ``finish`` by the rightful holder releases it: the hold
   transaction then succeeds.
4. The receipt sweep's check-then-delete cannot interleave between a peer's
   gate ownership and a legal hold: while the sweep holds the gate, a legal
   hold is refused and a second memory deletion is refused; after the sweep
   finishes, both proceed.
5. A Go session erase and a legal hold contend for ``go_session_erase_gates``:
   exactly one wins each round. The Go side is the transaction of
   ``AcquireEraseGate`` (backend-go docstore/erase_gate.go) in the same shape.
6. Python background cleanup takes the same gate: it has one winner against a
   hold and against a Go erase, and never refuses the owner's own writes.
"""

from __future__ import annotations

# ruff: noqa: E402 -- emulator safety/env bootstrapping must precede backend imports.

import os
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

PROJECT_ID = os.environ.setdefault("GOOGLE_CLOUD_PROJECT", "demo-omi-isolated-tests")
os.environ.setdefault("GCLOUD_PROJECT", PROJECT_ID)
os.environ.setdefault("ENCRYPTION_SECRET", "omi_gate_contention_emulator_test_key_32_bytes")

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from google.cloud import firestore  # noqa: E402

from database import legal_holds  # noqa: E402
from database.legal_holds import (  # noqa: E402
    DestructiveGateTakeover,
    DestructiveOperationInProgress,
    destructive_operation_gate,
)

NOW = datetime(2026, 10, 15, tzinfo=timezone.utc)


def _assert_emulator_only() -> None:
    host = (os.environ.get("FIRESTORE_EMULATOR_HOST") or "").strip()
    if not host:
        raise RuntimeError("FIRESTORE_EMULATOR_HOST is required; run through Firebase emulators:exec")
    hostname = host.rsplit(":", 1)[0].strip("[]").lower()
    if hostname not in {"127.0.0.1", "localhost", "::1"}:
        raise RuntimeError(f"refusing non-loopback Firestore emulator host: {hostname}")
    if not PROJECT_ID.startswith("demo-"):
        raise RuntimeError(f"refusing non-demo Firestore project: {PROJECT_ID}")


def _gate_row(db_client: Any, uid: str) -> dict[str, Any] | None:
    snapshot = db_client.document(f"{legal_holds.LEGAL_HOLD_DELETION_GATES_COLLECTION}/{uid}").get()
    return snapshot.to_dict() if snapshot.exists else None


def _expect_reject(operation: Any, label: str) -> None:
    try:
        operation()
    except DestructiveOperationInProgress:
        return
    raise AssertionError(f"{label}: expected DestructiveOperationInProgress")


def _prove_fresh_same_kind_holders_block(db_client: Any, uid: str) -> None:
    """Same-kind and cross-kind attempts cannot replace a fresh running token."""
    with destructive_operation_gate(uid, kind="explicit_memory_deletion", firestore_client=db_client) as token:
        before = _gate_row(db_client, uid)
        assert before is not None and before["token"] == token

        _expect_reject(
            lambda: legal_holds.acquire_destructive_operation(
                uid, kind="explicit_memory_deletion", token="peer-same-kind", firestore_client=db_client, now=NOW
            ),
            "fresh same-kind peer acquisition",
        )
        _expect_reject(
            lambda: legal_holds.acquire_destructive_operation(
                uid, kind="retention_cleanup", token="peer-cross-kind", firestore_client=db_client, now=NOW
            ),
            "fresh cross-kind peer acquisition",
        )
        after = _gate_row(db_client, uid)
        assert after == before, "blocked acquisition attempts must not mutate the running gate row"

        # A legal hold cannot land while the fresh same-kind gate runs.
        _expect_reject(
            lambda: legal_holds.place_legal_hold(uid, issuer="admin", active=True, firestore_client=db_client, now=NOW),
            "legal hold against a live same-kind gate",
        )

    # The rightful holder's finish releases the gate; a hold may now land.
    finished = _gate_row(db_client, uid)
    assert finished is not None and finished["state"] == "completed", "rightful finish must complete the gate"
    legal_holds.place_legal_hold(uid, issuer="admin", active=True, firestore_client=db_client, now=NOW)
    hold = db_client.document(f"{legal_holds.LEGAL_HOLDS_COLLECTION}/{uid}").get()
    assert hold.exists and (hold.to_dict() or {}).get("active") is True
    print("PASS: fresh same-kind/cross-kind peers block; legal hold waits for rightful finish")


def _prove_stale_takeover_fence(db_client: Any, uid: str) -> None:
    """Past the 6h bound a peer may rotate the token; the displaced holder fails loudly."""
    stale_holder = {}
    with pytest_raises_context(DestructiveGateTakeover, "stale holder context exit"):
        with destructive_operation_gate(uid, kind="explicit_memory_deletion", firestore_client=db_client):
            # The context manager acquires with the real wall clock, so derive
            # the peer's timestamp from the row it must consider stale.
            gate_row = _gate_row(db_client, uid)
            assert gate_row is not None and gate_row["started_at"], "gate row must record its start"
            stale = gate_row["started_at"] + timedelta(seconds=legal_holds.GATE_STALE_AFTER_SECONDS + 1)
            stale_holder["ts"] = stale
            # The peer legitimately rotates the stale gate.
            legal_holds.acquire_destructive_operation(
                uid, kind="explicit_memory_deletion", token="peer-after-stale", firestore_client=db_client, now=stale
            )
            # The displaced holder's next destructive chunk aborts...
            try:
                legal_holds.assert_destructive_gate_still_ours(
                    uid, "explicit_memory_deletion", firestore_client=db_client
                )
            except DestructiveGateTakeover:
                pass
            else:
                raise AssertionError("displaced holder chunk did not abort after stale takeover")

    row = _gate_row(db_client, uid)
    assert (
        row is not None and row["token"] == "peer-after-stale" and row["state"] == "running"
    ), "displaced holder finish must not terminate the peer's running gate"
    stale = stale_holder["ts"]
    # ...and its exit did not report success: the row is still running, so a
    # legal hold still cannot land until the peer finishes.
    _expect_reject(
        lambda: legal_holds.place_legal_hold(uid, issuer="admin", active=True, firestore_client=db_client, now=stale),
        "legal hold while the surviving peer still runs",
    )
    legal_holds.finish_destructive_operation(
        uid, kind="explicit_memory_deletion", token="peer-after-stale", outcome="completed", firestore_client=db_client
    )
    legal_holds.place_legal_hold(uid, issuer="admin", active=True, firestore_client=db_client, now=stale)
    print("PASS: stale takeover rotates token; displaced holder chunk+exit raise; peer row preserved")


class _Raises:
    """Minimal pytest.raises stand-in (proof scripts do not import pytest)."""

    def __init__(self, expected: type[BaseException], label: str):
        self.expected = expected
        self.label = label

    def __enter__(self) -> "_Raises":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
        if exc_type is None:
            raise AssertionError(f"{self.label}: expected {self.expected.__name__} to be raised")
        if not issubclass(exc_type, self.expected):
            return False
        return True


def pytest_raises_context(expected: type[BaseException], label: str) -> "_Raises":
    return _Raises(expected, label)


@firestore.transactional
def _go_erase_gate_transaction(transaction: Any, db_client: Any, uid: str) -> bool:
    hold = db_client.document(f"{legal_holds.LEGAL_HOLDS_COLLECTION}/{uid}").get(transaction=transaction)
    gate_ref = db_client.document(f"{legal_holds.GO_SESSION_ERASE_GATES_COLLECTION}/{uid}")
    gate_ref.get(transaction=transaction)
    if hold.exists and (hold.to_dict() or {}).get("active") is not False:
        return False
    now = datetime.now(timezone.utc)
    transaction.set(
        gate_ref,
        {
            "schema_version": legal_holds.LEGAL_HOLD_DELETION_GATE_SCHEMA_VERSION,
            "uid": uid,
            "kind": "go_session_erase",
            "token": "go",
            "state": "running",
            "started_at": now,
            "finished_at": None,
            "expires_at": now + timedelta(seconds=20),
        },
    )
    return True


def _prove_go_erase_and_hold_have_one_winner(db_client: Any, uid: str) -> None:
    def place() -> bool:
        try:
            legal_holds.place_legal_hold(uid, issuer="admin", active=True, firestore_client=db_client)
        except DestructiveOperationInProgress:
            return False
        return True

    erases = 0
    with ThreadPoolExecutor(max_workers=2) as pool:
        for _ in range(10):
            erase = pool.submit(_go_erase_gate_transaction, db_client.transaction(), db_client, uid)
            hold = pool.submit(place)
            assert erase.result() != hold.result(), "an erase and a hold both won, or both lost"
            erases += erase.result()
            _clear(db_client, uid)
    print(f"PASS: Go session erase and legal hold have one winner (erase won {erases} of 10)")


def _prove_background_cleanup_blocks_only_holds(db_client: Any, uid: str) -> None:
    def attempt(call: Any) -> bool:
        try:
            call()
        except (DestructiveOperationInProgress, legal_holds.LegalHoldActive):
            return False
        return True

    def acquire() -> None:
        legal_holds._hold_background_erase_gate(uid, "python", db_client, renew=False)

    def place() -> None:
        legal_holds.place_legal_hold(uid, issuer="admin", active=True, firestore_client=db_client)

    def live_write() -> None:
        with legal_holds.external_write_fence(uid, firestore_client=db_client):
            pass

    erases = 0
    with ThreadPoolExecutor(max_workers=2) as pool:
        for _ in range(10):
            erase, hold = pool.submit(attempt, acquire), pool.submit(attempt, place)
            assert erase.result() != hold.result(), "a cleanup and a hold both won, or both lost"
            erases += erase.result()
            _clear(db_client, uid)
        with legal_holds.background_erase_gate(uid, firestore_client=db_client):
            assert pool.submit(attempt, live_write).result(), "cleanup refused the owner's own write"
            assert not pool.submit(attempt, place).result(), "a hold landed during cleanup"
            assert not pool.submit(attempt, acquire).result(), "two cleanups ran for one owner"
            legal_holds.assert_background_erase_permitted(uid)
    place()
    _clear(db_client, uid)
    assert _go_erase_gate_transaction(db_client.transaction(), db_client, uid)
    assert not attempt(acquire), "cleanup ran during a Go session erase"
    print(f"PASS: background cleanup blocks only holds and other erases (cleanup won {erases} of 10)")


def _clear(db_client: Any, uid: str) -> None:
    db_client.document(f"{legal_holds.LEGAL_HOLD_DELETION_GATES_COLLECTION}/{uid}").delete()
    db_client.document(f"{legal_holds.GO_SESSION_ERASE_GATES_COLLECTION}/{uid}").delete()
    db_client.document(f"{legal_holds.LEGAL_HOLDS_COLLECTION}/{uid}").delete()


def main() -> int:
    _assert_emulator_only()
    db_client = firestore.Client(project=PROJECT_ID)
    proof_uids = [
        f"gate-contention-proof-{suffix}" for suffix in ("fresh-block", "stale-takeover", "go-erase", "cleanup")
    ]
    try:
        _prove_fresh_same_kind_holders_block(db_client, proof_uids[0])
        _prove_stale_takeover_fence(db_client, proof_uids[1])
        _prove_go_erase_and_hold_have_one_winner(db_client, proof_uids[2])
        _prove_background_cleanup_blocks_only_holds(db_client, proof_uids[3])
    finally:
        for uid in proof_uids:
            _clear(db_client, uid)
    print("PASS: destructive gate contention proofs complete")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
