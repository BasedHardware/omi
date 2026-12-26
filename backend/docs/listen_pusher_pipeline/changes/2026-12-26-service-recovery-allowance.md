# Allowance after a service interruption

The default for `BATCH_SERVICE_RECOVERY_WAIVER` is off. With `on`, the server waives a repeated compute attempt on the same admitted unit. A refusal because the owner ran out of minutes keeps the eventual speech billable. Requested imports retain their original terms. Gross speech and cost remain recorded once. No old debit is reversed.

The shared cases are in `backend-go/internal/adapters/sessionstore/testdata/repeat_billing.json`. Go uses `waiveRepeat` at settlement. Python uses `service_recovery` at ordered merge and projection. Only server transactions can establish earlier work or refusal. Client delivery, device count, capture time, retries of a saved answer and ordinary policy waits cannot establish another compute attempt.

## Receipts

Python uses the job's lease count, previous provider intent, worker interruption and durable recovery history. Shutdown and fatal GPU handback refund the attempt budget and preserve the interruption across local and remote scheduling. An exhausted allowance is persisted under the live lease or recovery token before returning a refusal. It survives expiration and repair. The ledger keeps the billable periods and whole cumulative seconds across partial merges. A stale basis falls back to charging only the ordinary increment above the committed gross amount.

Go records the first claim and any allowance wait in server-only columns. The next claim detects a repeat across lease loss, GPU handoff, vendor retry and copy replacement. A saved reply settles under the original grant. A waived result bypasses both immediate and deferred plan debits. The extra vendor try still has its own admission, privacy and cost checks.

Cancellation is independent of a waiver. The monthly reconciler recognizes `free_settled`. Migration 026 adds four nullable columns and a trigger that cancels an outstanding introductory reservation on failure, including bulk expiry, under the chunk lock. Only new admissions with the switch on get an introductory receipt. With the switch off and no receipt, the original reservation remains charged even on failure. Python starts no new allowance basis while off and continues any existing partial decisions. Server reopen retakes the same reservation. A lost copy instead clears its receipt for fresh admission. Completion honors an issued receipt even after switch-off and keeps only billable speech from the original month's introductory grant. A silent handoff returns the full grant.

## Deployment and rollback

1. Review and apply the exact migration before installing new writers. Never edit an applied migration. Keep the switch off. Upgrade admission, recovery, merge, settlement, replay and publication workers and drain old writers.
2. Before enabling, reconcile pre-migration admissions, missing introductory receipts and open partials. A legacy row cannot prove which grant was reserved. The aggregate balance cannot supply that proof. Drain or isolate those rows before replacement or retry and require separate approval for any reconstruction. Keep ambiguous admissions on their original terms. Do not enable with unresolved double-reservation exposure.
3. After approval enable both Python and Go (`intake.serviceRecoveryWaiver`). Check mixed siblings, interrupted reservations, exhausted accounts, gross cost and the published debit.
4. Turn both settings off before rolling back. Drain enabled workers and finish outstanding introductory receipts and open partials with compatible writers. Retain the schema and receipts. An older writer can charge a new increment at the old rate.
