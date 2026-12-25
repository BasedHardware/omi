# Keep live audio open during held audio cleanup

[Held audio cleanup](2026-12-24-cap-hold-erasure.md) no longer takes the account
deletion gate, which also refused the owner's live audio. Background cleanup now
takes `go_session_erase_gates/{uid}`, the gate Go session erases already use. Only
hold placement and other erases read it.

Before every deletion and before the manifest closes, one transaction rechecks the
hold, the account gate and the cleanup token, then renews the 20 second gate. A busy
or expired gate defers cleanup to the next sweep without repeating recognition.
A refusal releases the gate at once, so one protected object cannot hold up the
owner's other cleanup. Only a request that got no answer leaves the gate to expire,
because it may still land.

Owner cancellation and account deletion keep the account gate. No flag, wire
change or migration. Covered by `tests/unit/test_held_content_deletion.py` and
`scripts/destructive_gate_contention_emulator_test.py`.
