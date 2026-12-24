# Preserve held audio during recovery

After transcription or a batch handoff, cleanup takes the account audio deletion gate
and checks each stored generation. A hold or failed check leaves the manifest for
later cleanup. Processing stays settled. No flag or wire change.

Covered by the synthetic recovery and versioned storage cases in
`tests/unit/test_held_content_deletion.py`.

During a prolonged hold lookup outage, settled manifests and audio accumulate.
Each deferred cleanup increments `omi_held_content_erasure_total{outcome="deferred"}`.
Ten attempts in fifteen minutes on one worker emit a `deferred_threshold` error.
For the fleet, check `sum(increase(omi_held_content_erasure_total{outcome="deferred"}[15m])) >= 10`.
Retries count again. Check hold authority health and storage refusals before any cleanup.
