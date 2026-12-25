# Web Admin Data Contracts

Detail for the two rules in `web/admin/AGENTS.md`.

## Networking

All fetches use `hooks/useAuthToken.ts`; never call `getIdToken()`, create auth headers, or read Firestore in the client.

- Reads: `useAuthToken()` + `authenticatedFetcher`; mutations: `useAuthFetch()` → `fetchWithAuth(url, init)`.
- Server routes call `requireScope(request, scope)` from `lib/auth.ts`, with the scope listed in `lib/route-scopes.ts` (see `docs/team-access.md`).
- Scoped routes serialize JSON only through `AdminIdentity.json` (`lib/auth.ts`). It applies one deep redactor driven by the classification table in `lib/sensitive-fields.ts` — a field of a class is stripped at any depth unless the caller holds the scope that unlocks that class. Adding a field or a class is one line in the table.

  | Class (`id`)                | Field names (plus prefixes)                                                                                                                             | Unlocked by                                         |
  | --------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------- |
  | `financial`                 | money, price, payment, subscription, billing, revenue/MRR/cost, total*earned… (prefixes `stripe*`, `payout`)                                            | `finance:read`                                      |
  | `credentials`               | `api_key`, `client_secret`, `code_verifier`, `mcp_oauth_tokens`, `access_token`, `refresh_token`, `webhook_secret`, `private_key`, `secret`, `password` | nothing — no scope ever returns them to the browser |
  | `user-content`              | `comment` (CSAT free text)                                                                                                                              | `users:read`                                        |
  | `user-conversation-content` | `transcript`, `memories`, `your_questions`, `all_users_questions` (Chat Lab sampling)                                                                   | `users:content:read`                                |

  Names must mean one thing everywhere (why `token` and `email` are not classified: TV share links serve tokens by design; partner and employee emails are business contacts, not end-user data). `lib/__tests__/sensitive-wall.test.ts` calls every scoped GET handler with fixture data seeded with the whole table and fails if any classified name survives for a caller lacking its scope — including the owner, for credentials — so a new route is covered by responding through `identity.json` and nothing else. A route that must show a locked field to an unscoped caller passes `keep` with a comment and a wall test; no route does today.

- Routes that read one user's data, or sample many users' messages, first write a `user_data.read` entry to `adminUserReadAuditLog` through `auditUserDataRead` (`lib/audit-user-read.ts`): `timestamp`, `actor` (uid, email), `targetUid` (null for Chat Lab sampling), `route` pattern, `fieldsAccessed` names and an optional `?reason=`, never the data. The collection is server-written only and separate from `adminAuditLog`, so no team or agent audit endpoint lists it. The write is fail-closed — if it fails the route answers 500 and reads nothing. Routes: `user-notifications`, `fair-use/user/[uid]`, and the Chat Lab sampling branch of `chat-lab/questions`.
- Enhanced data-protection payloads (messages, transcripts, memories) stay encrypted: the dashboard holds no key, shows `[encrypted]` for notification text, omits enhanced transcripts and memories, and skips enhanced messages when Chat Lab samples questions.
- What an owner deleted is not returned to staff. The routes that return text from a conversation, or AI text that may retell one, go through `lib/deleted-content.ts` (the reads are in `lib/deletion-marks.ts`). It follows `backend/utils/conversations/media_disclosure.py`, but hides a conversation where the backend would cut it down to its remaining lines. Exactly this is checked, per conversation:

  - Its row: `deleted`, `is_deleted`, `v3_audio_erased`, `v3_audio_purge_pending`, `pre_pairing_quarantined` (or the matching `home_hidden_reason`) are clear, `deleted_spans` and `v3_backfill_deleted_copies` are empty, and `users/{uid}/deleted_conversations` has no marker for it. With `capture_time_trust: untrusted` and no `manual_end` it must also not start before the device was paired.
  - `sync_merged_into`: the row it was merged into is checked and shown instead, through at most 16 merges.
  - `recording: true`: the text of a raw recording is never returned, whatever its marks say. A second copy of the same audio does not say that its words were deleted.
  - `claims` on a recording: every claim has readable bounds, and no conversation named there has a marker.
  - `v3_recording_ids`, the recordings a conversation was made from: each one exists, passes the row checks above, and holds a claim of this conversation. A deleted part (`deleted_spans`, or the claim of a conversation with a marker) hides the conversation only if it overlaps `started_at` to `finished_at`. Claims of living conversations must cover that whole interval, apart from the pause between two recordings. `user-notifications` also looks at the decoded lines: one that reaches into a deleted part hides the conversation, and so does an empty transcript, unless it is the untouched "No speech detected" row. If the lines cannot be read here (encrypted or stored elsewhere), any deleted part in the recordings hides it.
  - A malformed, missing or unread mark counts as a deletion. All mark reads of a request share 8 seconds and 10,000 documents; what is not read by then is not shown, the answer says `partial: true` and one log line gives the number of unread documents. Conversations are checked before memories.
  - Not checked: `is_locked`, a billing state and not a deletion.

  Per route:

  - `user-notifications`, context: the linked conversations, else the closest visible one in the time window. For a linked recording it is the conversation that claims it at the time of the message, or nothing.
  - `user-notifications`, text: `[not available]` when something in `memories_id` is hidden or gone, and whenever a deleted conversation may have begun before the message, whatever the message links to and whenever the deletion was. Only a conversation that began more than 15 minutes after the message is ruled out, by the earliest of `started_at`, `created_at` and `deleted_at` of its marker, or of a loaded row that says it was deleted. A marker without `started_at`, one with `has_merged_sources`, 200 or more markers, a failed read, a message without a time, and a message from before markers became complete (`MARKERS_COMPLETE_SINCE`) all hide the text. Two deletions leave no marker and hide every message text of the owner, because nobody knows when the conversation began: a linked conversation with neither a row nor a marker, and `limitless_imports_deleted_at` on `users/{uid}`, set when the owner deletes all imports. Time, sender and app stay.
  - `user-notifications`, memories: left out with `deleted`, `is_deleted`, `deleted_at`, `hidden`, `suppressed` or `pre_pairing_quarantined`, or with a status other than `active` in `memory_items` or `memory_historical_overrides`. Every source a memory names must be a conversation that exists and passes the checks above; a source that is a raw recording or has neither a row nor a marker hides it, and so does naming no source at all. A memory created inside `MEMORIES_TOOK_IN_OTHERS`, or without a creation time, is hidden whatever it names: in that time a new memory could take in an older one and name only its own conversation. Only what the owner typed is exempt from both: `manually_added` with evidence of the type `manual` alone. `manually_added` without that evidence is not enough, since the developer API and the MCP server set it for other tools.
  - `user-notifications`, goals: always `[not available]`, and not read. A goal records no conversation, and its `source` does not prove that the owner wrote it: goals from the developer API are stored as `user`.
  - `fair-use/user/[uid]`, `fair-use/case/[caseRef]` and `fair-use/flagged`: from the classifier only `misuse_score` and a usage type from a fixed list. Its evidence and reasoning are text about conversations and are never returned.

  Other stored text these APIs return, none of it written from a conversation: `chat-lab/questions` returns short messages people wrote to the chat and questions staff saved; `csat/stats` returns comments people typed; `desktop-prompts` and its results return staff questions and the answers given; the app routes return what app makers wrote; announcements, prompt versions, partners, team, payouts and jobs are written by staff or systems. `notifications/regenerate`, `chat-lab/generate` and `chat-lab/evaluate` return AI text made only from what the caller sends. The remaining routes return numbers, dates and labels.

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
