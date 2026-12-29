# Parked owners return to Go without waiting for the drain

About 480 owners were left at `to_python` by the 2026-12-22 rollback. Each upload retry sealed their Go epoch and
then waited for it to drain. Held audio counts as work for up to six days, so the uploads kept getting 503s.

While Go intake is open, a retry now copies the epoch's receipts to the content ledger, as before, and moves the
owner from `to_python` at epoch E to `to_go` at E+1 in one transaction. Work left in E finishes in E. This is safe
because sealing already stops new uploads in E, so its receipts are final. Chunks, sessions and usage are keyed by
the audio, not by the epoch, so nothing is transcribed, metered or published twice. An unfinished deletion still
holds the receipts back, because it decides which ones are cancelled.

- workerd returns the receipts early only for a seal request with `"early": true`. Other callers see no change.
- Go must be willing to take the owner as a first move (percent, BYOK, account settings, no held coalescing group).
  Otherwise the owner waits for the drain as before.
- An owner who turned cloud sync off is refused by Go, so the seal always answered 503. They now go to Python with
  their receipts. E2EE, account deletion and purge refusals are unchanged.
- A file from an old epoch is answered from its ledger receipt. If Go would transcribe it again (its GPU attempt
  failed and it had no second transcriber), the status says `reopenable` and the retry is admitted at the current
  epoch. Without that the row would repeat the old failure for good. Other failures stay final, as they are in Go today.
- A recording Go finished in an old epoch still releases the phone's copy, and a file sent for a sync-owned
  recording is answered from its receipt.
- With intake paused nothing changes. There is no new flag.

Deploy workerd first. An older workerd refuses the new field with 422, and Python then asks in the old form.
Counts to watch are in the [ramp runbook](../../runbooks/batch-runtime-ramp.md). The admission rules are in
[batch pipeline](../batch-pipeline.md).
