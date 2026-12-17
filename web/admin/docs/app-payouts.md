# App Payouts

The dashboard shows one row per Stripe payout. Each row lists every paid app
currently linked to its connected account. The list describes account membership
today. A payout amount belongs to the entire account, so selecting one of its
apps does not allocate revenue to that app. Filters apply to loaded rows only.

## Read path

The admin route `GET /api/omi/all-payouts` requires `finance:read` on every
request. It projects paid app names and owner IDs from `plugins_data`, reads
each owner's `stripe_account_id` in batches of 100 and groups apps by account.
Owners without a connected account have no payout source. A discovery error
fails the read. The route uses the Stripe read client and returns display fields
through the scoped JSON response with private, no-store caching.

Each page lists payouts once per distinct account, with at most four requests
in flight. The page size defaults to 50 and accepts 1–100. Rows sort newest
first, then by account ID and then by Stripe's order within that account.
A stable merge keeps the requested page and one lookahead row between batches.
A short Stripe page that still has more results sets a safe stopping point.

The opaque `nextCursor` carries the last emitted payout's second, account
position and payout ID, plus a fingerprint of the reader and sorted app roster.
The cursor contains no account IDs. When the next request passes it as `cursor`:

- Accounts before that position request payouts strictly older than the second.
- Only the account at that position uses its own payout ID as `starting_after`.
- Later accounts include that second to retain unseen ties.

This is a read of changing data. Use **Refresh** to include newer payouts or
changed statuses, or when the app roster changes (409). A malformed page request
returns 400. Neither error allows an incompatible page to be appended.

## Failure and recovery

A failed account may contain the newest unseen row. If only some sources
fail, the route returns the healthy rows and their next cursor, along with
the skipped Stripe account IDs and linked app names and IDs. Account
positions in the cursor stay fixed when reads fail. The warning stays
visible across pages because payouts from a recovered account may fall
before the current cursor. **Refresh** starts from the first page and
rechecks all accounts.

When all sources fail the route returns 502. **Retry** repeats the failed
page while preserving prior rows. Access denial clears those rows. The page
uses a separate in-memory cache per user and refresh, so late requests
cannot restore stale results.
A renewed token reads the same page and keeps previous rows hidden until
the server reauthorizes the read.

Amounts are displayed in their original currency using [Stripe's minor
units](https://docs.stripe.com/currencies#special-cases), including the
two-decimal API representation for ISK and UGX.

## Implementation checklist

- [x] Group shared accounts, bound parallel reads and verify tied timestamps across pages.
- [x] Check short pages, changed rosters and partial or total source failures.
- [x] Test denied access, overlapping pages and responses arriving after refresh or an account switch.
- [x] Check payout amounts for USD, JPY, KWD, ISK and UGX.
- [ ] Before introducing program-wide totals, reconcile a populated multi-account
      sandbox and define the reporting period, currency treatment and status rules.

Run `npm test -- all-payouts.test.ts dashboard-pages.test.tsx sensitive-wall.test.ts route-scopes.test.ts`
from `web/admin` for the synthetic regression suite.
