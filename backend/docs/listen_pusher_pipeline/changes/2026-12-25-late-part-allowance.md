# 2026-12-25. Late pages of partial recordings

A new page gets a fresh queue timestamp even when its audio has waited on the server for days.
The [allowance contract](../entitlement-and-caps.md#late-pages-of-partial-recordings) uses the
creation time of the newest stored object on that page. A new upload into an old recording still pays.

Only a complete first settlement can waive speech. For example, a Plus subscriber records on Monday
and keeps recording each day. On Friday, Monday's page can be free if the same confirmed paid term
and verified month covered the entire wait and some plan minutes remain. Exactly 72 hours still pays.

## Evidence and limits

- The subscription writer records a Firestore timestamp in `paid_term_since` when the provider confirms
  an active paid term. A change in entitlement resets proof. Trial or overdue status, a downgrade, a
  refund shortening the term, support correction or rollback cannot carry the old proof forward.
  Changing only `cancel_at_period_end` or editing unrelated profile fields preserves it.
- Hourly sampling cannot detect a lapse and restoration between checks. The billing decision no longer
  reads a coordinator poll. A worker outage, concurrent claim, wake or retry cannot revive a prior term.
  The upload reservation still requires verified commit. Evidence covers the stored entitlement and
  supported writers. It cannot establish provider events that never reached the backend.
- The waiver is limited to active, non-prepaid Stripe subscriptions with a confirmed stamp.
  Free, trial, promotional, Play, unsupported and unstamped terms follow ordinary billing. There is no
  backfill. A pre-existing subscription needs a confirming provider update before proof can start.
- For a finite plan, positive usage increments preserve the proof. Both historical overwrite paths
  invalidate the total in the same transaction. Rebuilding it records a new server timestamp.
  A missing, unverified, exhausted or newly rebuilt month cannot cover an earlier arrival. A page
  crossing a UTC month or term boundary pays normally.
- Missing arrival evidence, unavailable proof, a held or missing sibling and a prior partial settlement
  keep the ordinary charge. A pre-existing plan without timestamps gets a storage lookup at admission.
  Failed lookups do not block transcription. A stale waiver aborts settlement before any debit.
  A retry prepares accounting again. The existing ledger prevents a second charge.
- No rollout flag or collection is added. Deploy the subscription and correction writers before enabling
  the updated settlement workers. Existing admission, complete recordings and fair-use rules for
  ordinarily billed pages are unchanged.

## Observability

The ledger keeps full speech in `usage_committed_seconds` and the debit in `allowance_billed_seconds`.
Waived speech stays out of live fair use. The commit path counts waived seconds in
`omi_batch_late_part_unbilled_seconds_total` and charged seconds in
`omi_batch_late_part_charged_seconds_total{reason,plan}`. Reasons distinguish unknown or legacy arrival
(`unknown_arrival`, `admitted_before`), hold history (`held_for_minutes`), ineligible or exhausted plans
(`no_minutes`, `used_up`) and incomplete proof (`unproven`). For short-lived instances use
`max_over_time` per series to include the first sample.
