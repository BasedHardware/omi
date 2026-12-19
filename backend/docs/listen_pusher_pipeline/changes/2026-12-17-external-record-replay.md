# External Go Record retries

[Protected record custody](../batch-pipeline.md#protected-record-custody) now
supports replay of verified live receipts at either upload discovery point.
The default-off switch leaves Step 0 and the native Go route unchanged.
A restored Go handle can finish the request lease without a new append.
Unresolved audio stays on the device. The refusal counter
`omi_record_wal_handoff_go_refusals_total` distinguishes live, batch-sync
and legacy ownership without recording identities.

The upload guard tests exercise both entry points. The Firestore handoff
emulator tests cover lost replies, incomplete manifests and authority changes
during proof. Disable the switch to restore the old refusal path.
