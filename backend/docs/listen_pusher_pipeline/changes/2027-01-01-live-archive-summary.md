# Quiet summaries after live archive repair

The [archive repair](../../../scripts/repair_live_archive.py) checks the
[background queues and binding](2026-12-31-late-audio-repair-summary.md) before
writing a card recording. After commit it reads back the released cards and
requests quiet summaries directly. The sweep and its age limit are unchanged.

If the job stops after commit, check the created, deduped and failed task counts.
Fix the queue or binding, then run the wrapper with `retry-summaries --pick PICK`.
Review the pending count and repeat with `--execute --approve DIGEST`. This only
retries unchanged pending releases in the current write ledger. It never repeats
recognition or writes Firestore. Named tasks deduplicate retries. Verify with
`settle` as usual.

For a recording already restored by undo, use `plan --reapply-undone --pick PICK`
then `apply --reapply-undone --pick PICK --execute --approve DIGEST`. Each pick
must still be marked undone with an undone or purged ledger. A new claim replaces
the previous ledger and starts a fresh retention period and seven-day undo window.
