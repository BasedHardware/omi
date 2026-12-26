# 2026-12-25. Late pages of partial recordings

A new page gets a fresh queue timestamp even when its audio has waited on the server for days.
The [allowance contract](../entitlement-and-caps.md#late-pages-of-partial-recordings) uses the
creation time of the newest stored object on that page. A new upload into an old recording still pays.

A monthly Stripe Plus subscriber records Monday and keeps recording every day. On Friday, Monday's
page can be free if the same confirmed paid term and verified UTC month covered the entire wait
and some minutes remain. Exactly 72 hours still pays.

## Evidence and limits

- Only an active monthly Stripe Plus subscription with one recurring item, a matching customer and
  no discount qualifies. Annual, prepaid, trial, promotional, Play, Free and unknown terms pay normally.
  A verified subscription webhook supplies the customer, interval and discounts. The writer saves
  `subscription.paid_term_customer` and the server timestamp `paid_term_since` together. No backfill.
- Hourly samples miss lapses between checks. Every full subscription write now replaces the proof,
  even when Stripe restores identical fields or delivers events out of order. Older writers replace
  the subscription without its customer proof. A customer change or support plan correction clears
  the timestamp. A renewal-only field update or profile edit preserves it. A full refresh after a
  renewal edit restarts it. Provider events that never reach the backend remain unknown.
- Daily usage increments preserve proof. Both usage correction paths invalidate the monthly total
  atomically. Its next verified rebuild starts a new window. Missing evidence, a prior partial
  settlement, or a held or missing sibling keeps the ordinary charge.
- The settlement transaction checks the newest arrival, term, month and balance again. Term and UTC
  month must both have over five minutes left on the server clock. That covers the entire
  [Firestore transaction limit](https://firebase.google.com/docs/firestore/quotas#writes_and_transactions)
  of 270 seconds. A fast worker cannot make the page older.
- Each optional proof read has a one-second timeout and no SDK retry. A failed check at preparation
  uses ordinary billing. A failed recheck discards the transaction and immediately runs ordinary
  completion in the same attempt, without another proof check. Normal ledger and receipt fences
  still apply. The upload reservation still requires verified commit.
- Partial recordings apply live usage from committed ledger steps. A crash before commit leaves no
  speculative debit. A replay after commit uses the existing Redis idempotency keys. Waived speech
  adds no step. Deploy the writers before settlement workers and drain old workers before relying
  on this ordering. No new collection, flag or client change.

## Observability

The ledger keeps full speech in `usage_committed_seconds` and the debit in `allowance_billed_seconds`.
Waived speech stays out of live fair use. The commit path counts waived seconds in
`omi_batch_late_part_unbilled_seconds_total` and charged seconds in
`omi_batch_late_part_charged_seconds_total{reason,plan}`. Reasons distinguish unknown or legacy arrival
(`unknown_arrival`, `admitted_before`), hold history (`held_for_minutes`), ineligible or exhausted plans
(`no_minutes`, `used_up`) and incomplete proof (`unproven`). For short-lived instances use
`max_over_time` per series to include the first sample.
