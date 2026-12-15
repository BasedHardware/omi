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

## Revenue metrics

Subscription metrics use `lib/stripe-subscriptions.ts`; never list subscriptions by price ID.

- `OMI_PLAN_PRODUCTS` defines the subscription scope; it excludes marketplace apps and internal test products. Add a line when launching a plan.
- Marketplace apps are excluded by `metadata.app_id`, stamped by the backend on app checkout.
- MRR includes `active` and `past_due`; report `trialing` separately.
- Normalize amounts with each price's `interval` and `interval_count`; never assume monthly or annual pricing.

## Record navigation

`useLatestRequest` gives each independent screen section a current-request
check. Carry the same check through the entire operation, including a case
lookup followed by a user read, or a report regeneration followed by a GET.
Back and a new selection retire the prior result. A submitted write may
still finish on the server. Fair Use waits for any pending write to the
same UID before reopening it and refreshes the list under its current filter.

Feedback tracks pending regenerations by UTC date. Returning to a date or
renewing the token waits for that date's write before reading the new report.
Other dates remain available, and a failed write leaves the operator able
to retry.

Subscriptions stores the path of forward cursors in component state.
Previous removes the last cursor. Retry reuses the failed cursor and status.
Status changes and Refresh return to the first page. Search filters the current
page. Aggregate reads run independently of table navigation.

### Verification checklist

- [x] Delay Fair Use case and detail reads, then change users or go Back.
- [x] Navigate during reset, stage change, resolution and the following reload.
- [x] Switch UTC dates while regeneration succeeds or fails on another day.
- [x] Return to a pending date or renew the token without an early read or duplicate write.
- [x] Navigate three subscription pages, retry a failed page, and change
      status while the previous cursor is pending.
- [x] Keep a valid zero distinct from unavailable revenue, and ignore stale
      metrics after an explicit refresh.

Run `npm test -- record-navigation.test.tsx` in `web/admin`. The tests exercise
page components with synthetic responses, without changing enforcement,
reporting or billing data.

## Subscription CSV

The export uses the existing subscription list and the same search predicate as
the table. It starts at the first page for the selected status, including
canceled records on All, then checks every page for name, email or subscription
ID matches. Search text stays in the browser. This report follows the account
listing, which has a broader product and status range than the MRR cards.
Stripe can change between reads. This is a paginated report, not a snapshot.

Each GET requires `finance:read`. Include only the table and export fields,
complete any remaining item pages, and return the authenticated viewer with
cache disabled. A changed viewer, revoked access, duplicate ID, missing cursor,
or incomplete page invalidates the export. Cancel discards the pending result
and prevents further reads. Retry starts from page one.

The browser builds a private UTF-8 CSV with one row per subscription item,
or a single row with blank item fields if there are none. Dates are UTC.
`unit_amount_minor` preserves the Stripe decimal unit price in the stated
currency's minor units. Quantity is separate. A blank amount is unknown.
Customer names and emails are sensitive. Formula-like cells receive a leading
apostrophe. The application stores no copy of the file.

Run `npm test -- subscription-csv.test.ts subscription-export.test.tsx app/api/omi/subscriptions/__tests__/route.test.ts`
from `web/admin`. Check a filtered download and a second-page failure in the
browser before release. Use only synthetic customers for screenshots.

## Admin shell and page states

The dashboard layout owns the viewport and the scrollable main area. The
navigation and breadcrumb share the same section list. Page filtering operates
only on links already visible to the current role. Route checks and server
authorization remain authoritative. A mobile menu opens over content and resets
on navigation. Only desktop changes persist the sidebar preference.

Page headings use `AdminPageHeader` and allow actions to wrap. The analytics
board remains an iframe, including its existing login refresh and kiosk path.
The dashboard palette is scoped to the console and its login.

[App Payouts](app-payouts.md) groups paid apps by connected account, keeps
pagination stable across tied timestamps and warns when accounts are skipped.
Program-wide totals remain out of scope.

Implementation checklist

- [x] Preserve direct links, role checks, read-only notices, sign-out and theme controls.
- [x] Restore the selected record and cursor correctly after delayed requests.
- [x] Distinguish loaded rows from totals and hide unavailable actions behind disabled controls.
- [ ] Reconcile the separate App Payouts aggregator across accounts before displaying program-wide totals. Check cursor continuity, duplicate destinations and per-account failures.
- [x] Export matching subscriptions only after every scoped page succeeds.
