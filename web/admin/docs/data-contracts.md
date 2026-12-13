# Web Admin Data Contracts

Detail for the two rules in `web/admin/AGENTS.md`.

## Networking

All fetches use `hooks/useAuthToken.ts`; never call `getIdToken()`, create auth headers, or read Firestore in the client.

- Reads: `useAuthToken()` + `authenticatedFetcher`; mutations: `useAuthFetch()` → `fetchWithAuth(url, init)`.
- Server routes call `requireScope(request, scope)` from `lib/auth.ts`, with the scope listed in `lib/route-scopes.ts` (see `docs/team-access.md`).
- Scoped routes serialize JSON only through `AdminIdentity.json` (`lib/auth.ts`). It applies one deep redactor driven by the classification table in `lib/sensitive-fields.ts` — a field of a class is stripped at any depth unless the caller holds the scope that unlocks that class. Adding a field or a class is one line in the table.

  | Class (`id`)   | Field names (plus prefixes)                                                                                                                             | Unlocked by                                         |
  | -------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------- |
  | `financial`    | money, price, payment, subscription, billing, revenue/MRR/cost, total*earned… (prefixes `stripe*`, `payout`)                                            | `finance:read`                                      |
  | `credentials`  | `api_key`, `client_secret`, `code_verifier`, `mcp_oauth_tokens`, `access_token`, `refresh_token`, `webhook_secret`, `private_key`, `secret`, `password` | nothing — no scope ever returns them to the browser |
  | `user-content` | `comment` (CSAT free text), `transcript`, `memories`, `your_questions`, `all_users_questions` (Chat Lab sampling)                                       | `users:read`                                        |

  Names must mean one thing everywhere (why `token` and `email` are not classified: TV share links serve tokens by design; partner and employee emails are business contacts, not end-user data). `lib/__tests__/sensitive-wall.test.ts` calls every scoped GET handler with fixture data seeded with the whole table and fails if any classified name survives for a caller lacking its scope — including the owner, for credentials — so a new route is covered by responding through `identity.json` and nothing else. A route that must show a locked field to an unscoped caller passes `keep` with a comment and a wall test; no route does today.

- Parallel fetches use `Promise.allSettled`, returning `partial: true` on partial failure and 502 on total failure.
- SWR configuration belongs in `components/swr-provider.tsx`; keys are `token ? [url, token] : null`.
- Partial data shows an amber warning. On error, clear stale data and show N/A; never show stale data with an error flag.
- The wall route alone serves bounded last-good aggregates during refresh or source
  failure, as explicitly requested for kiosk continuity. It preserves refresh
  receipts and dims previous-day or failed-refresh data; other routes retain the
  clear-on-error rule above.
  A retryable partial failure retains the last non-null metric by id with its
  original source receipt. Failed jobs retry after 30 seconds; successful jobs
  keep their own 15-minute TTL, including across retries of another source.
- Do not add custom fetchers, `useEffect` token handling, manual-auth `fetch()`, `Promise.all` upstream calls, or zero metrics for upstream failures.

## Affiliate payout review

The two affiliate tabs share a provider in the authenticated page. It coalesces identical in-flight reads per token and shares the GoAffPro pause across lookup, search, refresh and confirmation. When the countdown ends, the operator chooses whether to retry. The dashboard makes one GoAffPro pending-list request and still verifies linked accounts with Stripe. It fetches order attribution only on demand, using a sample of up to 50 approved orders.

The server requires finance:read for lists and finance:write for transfers. Before calling Stripe, it checks the current affiliate, destination, pending amount and unpaid USD transaction IDs against the reviewed payout. A failed check stops the transfer. Reject provider errors even on HTTP 200 and require every commission and signed adjustment to be expressible in exact USD cents before summing. After Stripe responds, GoAffPro must acknowledge the payment against those IDs. A failed acknowledgement returns the Stripe transfer ID for reconciliation. A missing transfer response leaves the result unknown. In either case check both providers before paying again.

### Durable receipts and recovery

The list and transfer endpoint use the same UTC month cutoff. The operator must confirm both amount and destination. The server requires one unambiguous account ID, the matching affiliate ID in Stripe metadata, completed onboarding, payouts enabled and active transfers. A legacy account without that evidence stays unverified. Confirm that the read key can retrieve these fields in the test environment.

Before a transfer the server creates an active affiliate record and a marker per commission ID in one Firestore transaction in `affiliate_payout_claims`. The collection belongs to one store. The transfer key hashes the affiliate and sorted transaction IDs. Provider calls happen outside the transaction. Only the reserving request can attach a Stripe reference, then archive its receipt after an explicit GoAffPro acknowledgement. Markers survive settlement so an overlapping set cannot pay old commissions twice. No timer releases a claim. Finance readers see the affiliate number, amount, time and known transfer reference. The queue fails closed if its ledger is unavailable or more than 100 open records need review.

For an interrupted attempt, keep the affiliate on hold. Finance must match the Stripe transfer ID or payout key, amount, destination, affiliate and exact GoAffPro commissions. If Stripe sent the money, reconcile the original transfer in GoAffPro and preserve the transaction markers. If status is uncertain, leave the hold in place. An authorized operator must record a reviewed resolution outside this UI before unblocking. No account reset, dashboard refresh, or retry clears a hold. Before switching versions, drain older senders and reconcile any earlier unresolved transfers. Existing payouts are not backfilled. Never roll back to an unguarded sender while claims are open.

### Verification checklist

- [x] Check read-only and paying roles. Confirm that one pending list makes no per-row order calls and that an unavailable order count is not zero.
- [x] Simulate a rate limit on each tab, before Stripe and after Stripe. Verify the shared countdown, manual recovery and retained receipts after a stale refresh.
- [x] Check desktop and mobile confirmation, cancel, changed amount and changed destination. A repeated click must submit once.
- [x] Verify racing clients, late receipts, partial failures, changed batches and repeat submissions with local tests and the Firestore emulator. Reload in the browser with an existing hold and a simulated 429.
- [x] Reject malformed affiliate IDs, unsuccessful provider responses and fractional-cent commissions before reserving funds. Verify signed adjustments and zero-padded decimal strings.
- [ ] Confirm that transaction IDs are store-wide unique, verify legacy account metadata, reconcile open pre-cutover payouts and exercise the manual recovery procedure with finance.
- [ ] Before release, verify provider payloads on an isolated GoAffPro store with Stripe Connect in test mode. Include the date cutoff, transaction amounts and currencies, accepted acknowledgement, failed acknowledgement and reconciliation after a lost response. Never test transfers with production funds.

## Revenue metrics

Subscription metrics use `lib/stripe-subscriptions.ts`; never list subscriptions by price ID.

- `OMI_PLAN_PRODUCTS` defines the subscription scope; it excludes marketplace apps and internal test products. Add a line when launching a plan.
- Marketplace apps are excluded by `metadata.app_id`, stamped by the backend on app checkout.
- MRR includes `active` and `past_due`; report `trialing` separately.
- Normalize amounts with each price's `interval` and `interval_count`; never assume monthly or annual pricing.
