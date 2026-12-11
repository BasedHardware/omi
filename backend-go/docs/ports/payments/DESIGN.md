# payments: checkout, plan changes, offers, codes, referrals and provider webhooks

**Rev 2 (2026-12-11)**, answering the independent review of `1f1353d46e00` (REVISE BEFORE CODE):
- B1: private-tracker material is now referenced by count and tracker id only (SCA-8351).
- B2: the I4/D2 CAS revision is a canonical hash of the stored `subscription` map, never the document `UpdateTime`.
- B3: D5 cancels the replaced subscription before projecting the new one, so a redelivery still retries the cancel. A required mutant covers it.
- P1: `FIRST_WEEK_SUMMARY_GUARANTEE_ENABLED` and its fields are in the flag list, I4, I11 and the parity fixtures.
- P2: I5 and G2 pin the database `Apply` writes and the deletion-authority check for S2 and S3. The routing citation is corrected.
- Nits: the second precondition of I3 is added, and the P4 schedule-release row is corrected.

**Rev 3 (2026-12-11)**: B2 follow-up: `set_stripe_renewal_state` writes `subscription.cancel_at_period_end` (`users.py:2059-2067`), so it is no longer listed as a CAS-neutral writer, and CAS test 2 covers it; C2 and D5 defer Python comparisons to SCA-8351.

DESIGN: One Go unit owns every write that moves money or moves `users/{uid}.subscription` from a payment provider: Stripe checkout and plan changes, offers, codes, referrals, the Stripe webhook and Google Play. It ports in three slices: reads first, then user-initiated mutations, then the provider writers. Every entitlement write goes through one Go writer, `paymentstore.Entitlement.Apply`, inside `docstore.Fenced`. A Go writer and a Python writer for the same provider are never both live. Creator-marketplace payouts (Stripe Connect, PayPal, app subscriptions) stay on Python, and the static HTML return pages are removed. Wave 4 is design only: no Go code, no flags, no traffic.

Python reference: `origin/main` `a09850cd62db753029556299a53e7c46a9582b2a`. It contains #28056 (`5ad6a890fb9`, the reordered-paid-snapshot projection). Integration base: `origin/go-port/integration` `08132ca50cdc4c366d2d6e3e55a9dea72c2f53aa`. The entitlements design is read from `origin/lane/gp-27-entitlements` `bbbec199fe3`. Citations without a directory are under `backend/`. Production configuration, traffic and data were not read.

SECURITY-FINDING: count=6 (redacted — see private tracker SCA-8351)

## Route inventory (44)

Auth abbreviations: `uid` = `get_current_user_uid` (`utils/other/endpoints.py:312`). `uid-nb` = `get_current_user_uid_no_byok_validation` (`endpoints.py:412`). `uid-ro` = `get_current_user_uid_readonly` (`endpoints.py:298-309`), the same deletion, cutover, plane and BYOK fences without the device and platform telemetry writes. `uid+rl:<policy>` = `auth.with_rate_limit(uid, policy)`. `stripe-sig` = `stripe.Webhook.construct_event` with `STRIPE_WEBHOOK_SECRET` or `STRIPE_CONNECT_WEBHOOK_SECRET` (`utils/stripe.py:18-19,538-545`). `oidc` = `verify_configured_cloud_tasks_oidc` (`utils/cloud_tasks.py:745-775`), which fails closed with 403 when the audience or invoker is unset. `shopify-hmac` = `verified_shopify_event` (`routers/referrals.py:216-230`). `none` = public.

Slices: **S1** read-only, **S2** user-initiated mutation, **S3** provider writer (webhook, RTDN, Play bind, reconcile), **PY** stays on Python (creator marketplace), **SUB** removed instead of ported, **S4** moves after S3 (R12).

| # | Method | Path | Python | Auth | Slice | Note |
| --- | --- | --- | --- | --- | --- | --- |
| P1 | GET | `/v1/payments/available-plans` | `routers/payment.py:605` | uid-nb | S1 | Stripe reads. Provisions a default row on a miss (`database/users.py:2565-2570`); Go does not (D7) |
| P2 | GET | `/v1/payments/overage-info` | `payment.py:877` | uid-nb | S1 | Same provisioning caveat |
| P3 | POST | `/v1/payments/checkout-session` | `payment.py:941` | uid | S2 | Creates a Checkout Session. The reactivation branch writes the subscription (`payment.py:526-566`) |
| P4 | POST | `/v1/payments/upgrade-subscription` | `payment.py:1156` | uid | S2 | `Subscription.modify` / schedules, then the Firestore write |
| P5 | DELETE | `/v1/payments/subscription` | `payment.py:1442` | uid | S2 | `cancel_at_period_end`, then the revisioned renewal fence |
| P6 | POST | `/v1/stripe/webhook` | `payment.py:1758` | stripe-sig | S3 | Single entitlement writer for Stripe |
| P7 | POST | `/v1/stripe/connect/webhook` | `payment.py:2485` | stripe-sig (connect) | PY | Creator payouts |
| P8 | POST | `/v1/stripe/connect-accounts` | `payment.py:2508` | uid | PY | Creator payouts |
| P9 | GET | `/v1/stripe/supported-countries` | `payment.py:2540` | none | PY | Creator payouts; Redis 7 d cache |
| P10 | GET | `/v1/stripe/onboarded` | `payment.py:2545` | uid | PY | Creator payouts |
| P11 | POST | `/v1/stripe/refresh/{account_id}` | `payment.py:2563` | uid (owner check `:2568-2570`) | PY | Stripe `refresh_url` target |
| P12 | GET | `/v1/stripe/return/{account_id}` | `payment.py:2583` | none | SUB | Static HTML, Connect `return_url` |
| P13 | POST | `/v1/paypal/payment-details` | `payment.py:2645` | uid | PY | Stores a typed PayPal handle; no PayPal API |
| P14 | GET | `/v1/paypal/payment-details` | `payment.py:2668` | uid | PY | |
| P15 | GET | `/v1/payments/success` | `payment.py:2680` | none | SUB | Static HTML, Checkout `success_url` (`utils/stripe.py:216-217`) |
| P16 | GET | `/v1/payments/cancel` | `payment.py:2694` | none | SUB | Static HTML, Checkout `cancel_url` |
| P17 | POST | `/v1/payments/customer-portal` | `payment.py:2717` | uid | S2 | `billing_portal.Session.create`; may set `stripe_customer_id` (`:2737`) |
| P18 | GET | `/v1/payments/portal-return` | `payment.py:2771` | none | SUB | Static HTML, portal `return_url` (`:2761`) |
| P19 | GET | `/v1/payment-methods/status` | `payment.py:2784` | uid | PY | Creator payout method |
| P20 | POST | `/v1/payment-methods/default` | `payment.py:2801` | uid | PY | Creator payout method |
| P21 | GET | `/v1/apps/{app_id}/subscription` | `payment.py:2813` | uid | PY | Creator-app buyer subscription |
| P22 | DELETE | `/v1/apps/{app_id}/subscription` | `payment.py:2877` | uid | PY | Creator-app buyer subscription |
| F1 | GET | `/v2/payments/plans` | `routers/storefront.py:124` | uid-nb+rl:`storefront:plans` | SUB | `STOREFRONT_LADDER_V1_ENABLED` defaults off and is unset in `backend/deploy`, so every call returns 404 (`storefront.py:134-135`, `utils/storefront_flags.py:8`) |
| M1 | POST | `/v1/payments/payment-issue/monthly-switch` | `routers/monthly_switch.py:75` | uid | S2 | Charges a card; Redis lock |
| Y1 | GET | `/v1/payments/yearly-switch` | `routers/yearly_switch.py:40` | uid | S1 | Preview via `Invoice.create_preview`; price-test arm read |
| N1 | GET | `/v1/payments/new-owner-offer` | `routers/new_owner_offer.py:58` | uid | S1 | Reads `new_owner_offers/{uid}` |
| N2 | POST | `/v1/payments/new-owner-offer/start` | `new_owner_offer.py:70` | uid | SUB | `NEW_OWNER_OFFER_ENABLED=false` in prod (`deploy/runtime_env/prod.overlay.yaml:1117`) |
| N3 | POST | `/v1/payments/paywall-decline-offer` | `new_owner_offer.py:104` | uid | S2 | Opens the same window through `start(source=…)`. Gated by the `paywall-decline-offer` arm, not by `NEW_OWNER_OFFER_ENABLED` (`utils/new_owner_offer.py:181`) |
| N4 | POST | `/v1/payments/new-owner-offer/last-call-sweep` | `new_owner_offer.py:153` (`sweep_router`, workers role `app_roles.py:259`) | oidc (sync-tasks SA) | S3 | Hourly scheduler (`deploy/scheduler/jobs.yaml:536-552`). Marks then pushes, so at most once |
| T1 | GET | `/v1/payments/retention-offer` | `routers/retention_offer.py:39` | uid | S1 | Stripe reads, never raises |
| T2 | POST | `/v1/payments/retention-offer` | `retention_offer.py:46` | uid | S2 | Once per Stripe customer |
| C1 | POST | `/v1/payments/redeem-code` | `routers/redeem_code.py:35` | uid+rl:`payments:redeem_code` | S2 | Promotion code onto an existing subscription |
| C2 | POST | `/v1/payments/prepaid-code/redeem` | `redeem_code.py:56` | uid + inline rl `payments:prepaid_code` | S2 | No-card prepaid subscription; `PREPAID_CODE_REDEEM` (prod `cohort`) |
| G1p | POST | `/v1/payments/play/purchases` | `routers/play_billing.py:47` | uid+rl:`payments:play_verify` | S3 | Play bind and grant; moves with RTDN |
| G2p | POST | `/v2/internal/play-billing/rtdn` | `play_billing.py:80` | oidc (`PLAY_RTDN_*`) | S3 | Pub/Sub push |
| G3p | POST | `/v2/internal/play-billing/reconcile` | `play_billing.py:97` | oidc (`PLAY_RECONCILE_*`) | S3 | Scheduler, ≤ 200 tokens per run |
| R1 | GET | `/v1/users/me/referral` | `routers/referrals.py:50` | uid | S1 | HMAC link; PostHog event |
| R2 | GET | `/r/{code}` | `referrals.py:60` | none | S1 | 302 to a constant host plus a cookie (`utils/referrals.py:17,97-99`) |
| R3 | POST | `/v1/users/me/referral/claim` | `referrals.py:89` | uid | S2 | 30-day `unlimited_v2` grant, Firestore only |
| R4 | GET | `/v2/users/me/referral/campaign` | `referrals.py:157` | uid-ro | PY | Campaign dormant: `OMI_REFERRAL_CAMPAIGN_ENABLED` defaults false, preview uids only in prod (`prod.overlay.yaml:876-880`) |
| R5 | POST | `/v2/users/me/referral/campaign/claim` | `referrals.py:178` | uid-ro | PY | Campaign dormant |
| R6 | POST | `/v2/users/me/referral/campaign/attribution` | `referrals.py:193` | uid-ro | PY | Campaign dormant; the checkout adapter is never ready (`referrals.py:134-138`) |
| R7 | POST | `/v2/referrals/shopify/webhook` | `referrals.py:216` | shopify-hmac | PY | Campaign dormant |
| E12 | GET | `/v1/users/me/subscription` | `routers/users.py:1399` | uid-nb | S4 | gp-27 R12; Stripe heal on GET |

Counts: S1 = 7 (P1, P2, Y1, N1, T1, R1, R2). S2 = 10 (P3, P4, P5, P17, M1, N3, T2, C1, C2, R3). S3 = 5 (P6, G1p, G2p, G3p, N4). S4 = 1 (E12). PY = 15 (P7–P11, P13, P14, P19–P22, R4–R7). SUB = 6 (P12, P15, P16, P18, F1, N2). Total 44.

## Python behaviour being replaced

### Slice 1 reads

- **P1 available-plans** (`payment.py:605-875`): the catalog, the user's row (`get_user_subscription` `:634`, `get_user_valid_subscription` `:735`), and Stripe `Subscription.retrieve` (`:656`), `SubscriptionSchedule.list` (`:677`) and `Price.retrieve` (`:750,780`). Then `_localize_available_plans` (`:624`) and version gates (`should_show_new_plans`). Failure answers 500 (`:822`) or 503 on currency (`:699`).
- **P2 overage-info** (`payment.py:877-940`): the row, monthly chat usage (`utils/overage.py:103`) and `plan_uses_overage`.
- **Y1 yearly-switch** (`routers/yearly_switch.py:40-69` → `utils/yearly_switch.py:275-371`): the row, then `Subscription.retrieve`, `Price.retrieve` and, with `preview`, `Invoice.create_preview`. The arm comes from `yearly_switch_price_test` (`utils/yearly_switch_price_test.py:73-93`).
- **N1 new-owner-offer** (`routers/new_owner_offer.py:58-68` → `utils/new_owner_offer.py:275-314`): `new_owner_offers/{uid}`, the user, Play history, and Stripe currency reads.
- **T1 retention-offer GET** (`routers/retention_offer.py:39-44` → `utils/retention_offer.py:117-133`): `Subscription.retrieve` (expanded) and `Customer.retrieve`. It never raises.
- **R1, R2 referral link and capture** (`routers/referrals.py:50-86`): an HMAC code over the uid with `ENCRYPTION_SECRET` (`utils/referrals.py:37-65`). R2 sets an httponly cookie and redirects to a constant host.

### Slice 2 mutations (ordered steps)

- **P3 checkout-session** (`payment.py:941-1061`):
  1. The `client_uses_play` refusal (`:1012`).
  2. `can_user_make_payment` (`utils/subscription.py:1381-1395`).
  3. New-owner offer checks (`:971-976`).
  4. `PromotionCode.list` (`:982`) and price validation (`:908-924`). The currency must match the client's shown price (`:1024-1025`).
  5. A cancel-pending subscription takes the **reactivation** branch: `Subscription.modify`, then `update_user_subscription` and `set_stripe_renewal_state` (`:526-566`). Otherwise `checkout.Session.create` runs with a per-request `uuid4` idempotency key (`:1028`; `utils/stripe.py:324-327`).

  The entitlement is written later by the webhook (S3).
- **P4 upgrade-subscription** (`payment.py:1156-1434`):
  1. Play refusal, then the row (`:1176`), then `Subscription.retrieve` (`:1186`), then the prepaid and cancel-pending refusals.
  2. The same-price branch unlocks content and returns 400 with no Stripe write (`:1204-1211`).
  3. Price and currency checks (`:1214-1255`), then the yearly-switch arm and the server preview, which must equal `expected_amount_due` (`:1266-1285`; `utils/yearly_switch.py:221-231`).
  4. `_release_attached_schedules` (`:1087-1113`) **releases Stripe schedules before the change**.
  5. Then one of three branches:
     - cross-plan or `switch_now`: `Subscription.modify` with `always_invoice`/`error_if_incomplete` (`:1301-1332`). The key is `omi-yearly-switch-…` only for `switch_now`.
     - trial interval: modify keyed `omi-trial-interval-…` (`:1338-1371`).
     - monthly→annual: `SubscriptionSchedule.create` + `modify` with **no Firestore write** (`:1373-1416`).
  6. `_store_modified_subscription` (`:1127-1153`) writes the row (plain update), sets `credits_invalidated`, unlocks content, clears fair use and runs the backlog hook.
- **P5 cancel** (`payment.py:1442-1519`):
  1. Row read with `read_only=True` (`:1448`), then the `stripe_renewal_state` revision (`:1456`), then `Subscription.retrieve` (`:1459`).
  2. A prepaid subscription returns 409 (`:1465-1467`).
  3. When `cancellation_confirmed` (`utils/stripe.py:345`) does not hold: `SubscriptionSchedule.release` (`:1477-1480`), then `Subscription.modify(cancel_at_period_end=True)` (`utils/stripe.py:355`).
  4. `set_stripe_renewal_state(..., expected_revision)` (`:1487-1493`). A revision miss answers 409 **after** Stripe already committed. A retry converges, because step 3 sees the cancel already confirmed.
- **P17 customer-portal** (`payment.py:2717-2769`): the row, then `stripe_customer_id`, backfilled from `Subscription.retrieve` when missing (`:2728-2737`). The prepaid check runs only when `PREPAID_CODE_REDEEM` is not off (`:2752`). Then `billing_portal.Session.create` (`:2763`). A Play subscriber gets the Play URL (`:2722`).
- **M1 monthly-switch** (`routers/monthly_switch.py:75-121` → `utils/monthly_switch.py:317-371`):
  1. `PAYMENT_ISSUE_MONTHLY_SWITCH_ENABLED` and the Play refusal.
  2. Redis lock `users:{uid}:monthly_switch_lock`, `SET NX EX 120`, token-checked release (`routers/monthly_switch.py:39-52`).
  3. The `already_switched` metadata guard (`:320-325`).
  4. The preview must equal `expected_amount` (`:339,344`).
  5. `Invoice.modify(auto_advance=False)` pauses the yearly invoice (`:279`).
  6. `Subscription.modify` with `billing_cycle_anchor=now`, keyed with a per-request attempt id (`:356-363`).
  7. `Invoice.void_invoice` keyed `omi-monthly-switch-void-{inv}` (`:273`). A failed void is retried from `invoice.paid` through `SUPERSEDED_INVOICE_KEY` (`payment.py:2474-2476`).
  8. `_store` writes the row (`routers/monthly_switch.py:55-73`).
- **N3 paywall-decline-offer** (`new_owner_offer.py:104-150` → `utils/paywall_decline_offer.py:38,99,143-148`): resolves the `paywall-decline-offer` arm, then `new_owner_offers/{uid}.create()`. AlreadyExists returns the existing window (`database/new_owner_offers.py:19-29`).
- **T2 retention-offer POST** (`utils/retention_offer.py:149-285`):
  1. Redis lock `retention_offer:{customer}`, `SET NX EX 120`, with Lua renew and release.
  2. Re-read the subscription and customer.
  3. `Customer.modify` claim, keyed `retention-claim-{customer}` (`:273`).
  4. `Coupon.retrieve`/`create`, with no key.
  5. `Subscription.modify`, keyed `retention-apply-{sub}` (`:252`).

  This makes the offer once per Stripe customer.
- **C1 redeem-code** (`utils/promotion_redemption.py:125-200`):
  1. The row's subscription must be active or trialing, not cancel-pending, owned by this uid, undiscounted and not prepaid (`:130-143`).
  2. `PromotionCode.list`, then `Coupon.retrieve`, then `_check_eligible`.
  3. `promotion_code_redemptions/{promo}.create()` claim (`:150-157`).
  4. `PromotionCode.modify(active=False)` (`:161`), then `Subscription.modify(discounts=[coupon])` (`:166`).
  5. Optional attribution metadata.
- **C2 prepaid-code redeem** (`utils/prepaid_code_redemption.py:271-333`):
  1. An existing claim by the same uid resumes; by another uid it answers 409.
  2. Refuse a live plan, then `create()` the claim, then re-check Play with the claim held.
  3. `Customer.create` keyed `prepaid-code-customer-{uid}` (`:202`), then a no-card `Subscription.create` keyed `prepaid-code-{promo}-{uid}` with `cancel_at` (`:207-225`).
  4. `set_subscription` (`:331`).

  The webhook grants the plan. Claim release on Stripe errors: see SCA-8351.
- **R3 referral claim** (`routers/referrals.py:89-111` → `database/referrals.py:12-38`): `firebase_admin.auth.get_user` decides "new account" (`utils/referrals.py:102-113`). One transaction on `users/{uid}` checks `referral` absent, not self and not paid, then `set(merge=True)` with the subscription and referral patch (`utils/referrals.py:116-157`). It runs under `writing('subscription_cache', uid)`.

### Stripe webhook (`POST /v1/stripe/webhook`, `routers/payment.py:1758-1779`)

1. `stripe_utils.parse_event` verifies the signature (`utils/stripe.py:538-540`). A bad payload or signature returns 400. With `STRIPE_WEBHOOK_SECRET` unset, no event can be verified, so none is applied.
2. `dispatch_with_ledger` (`utils/stripe_webhook_ledger.py:43-101`) runs `_handle_stripe_event`. The durable ledger is **default off** (`BILLING_WEBHOOK_LEDGER_ENABLED`, `utils/billing_flags.py:11-12`). When it is off, every redelivery runs the handler again and correctness rests on each handler being idempotent. When it is on, 7 entitlement event types (`stripe_webhook_ledger.py:19-29`) take a Firestore lease in `stripe_webhook_events/{sha256(event.id)}` (`database/stripe_event_ledger.py:56-94`, lease 300 s, retention 90 d). A duplicate gets 200 without running. A busy lease gets 503. Completion is fenced by the lease token (`:97-140`) and raises the per-subscription watermark `stripe_webhook_subscription_order/{sha256(sub_id)}.latest_created`. Creator-app events and other types only get a best-effort `legacy_unprotected` receipt (`:143-162`).
3. The watermark only **records** `out_of_order`. It never refuses an event (`stripe_event_ledger.py:75,118-120`; `stripe_webhook_ledger.py:99-100`). Ordering is enforced by #28056 below, not by the ledger.
4. `observe_verified_event` runs as the first background task (`payment.py:1775-1778`).

Handled event types in `_handle_stripe_event` (`payment.py:1908-2482`):

| Event | Lines | Effect |
| --- | --- | --- |
| `customer.subscription.trial_will_end` | 1909-1911 | Reminder push, claimed once per `(uid, sub, trial_end)` by Redis `SET NX` (`database/redis_db.py:1074-1090`) |
| `checkout.session.completed`, creator app | 1918-1962 | `apps_db.record_paid_app_subscription_id` (503 on failure), Stripe `modify_subscription` metadata, `paid_app` |
| `checkout.session.completed`, Omi plan | 1964-2070 | Deletion fence, then the user must exist (`:1975`). `play_stripe_guard` refuses and refunds when Play already bills the user (`:1985-1987`). Pure `transition()` (`utils/subscription_state_machine.py:97-108`) picks duplicate, replacement or new. On replacement, the old subscription is cancelled (replacement-cancel failure handling: see SCA-8351; Go contract D5). `_update_subscription_from_session` (`:457-475`) re-reads the live subscription and writes it. Then unlock, fair-use clear and backlog hooks run. With the ledger on, a projection that fails returns `RetryableBillingSkip` |
| `customer.subscription.{created,updated,deleted}` | 2074-2350 | See the #28056 guard below |
| `subscription_schedule.{completed,updated,canceled}` | 2353-2441 | `Subscription.retrieve`, then `schedule_transition` (`subscription_state_machine.py:154`), then a write. A Stripe read error returns 503 |
| `invoice.voided`, `invoice.marked_uncollectible` | 2443-2444 → 1840-1905 | End the paid-through grace with `update_user_subscription(..., expected_stripe_grace=current)`, a transactional compare that also checks the deletion fence (`database/users.py:2141-2162`) |
| `invoice.paid`, `invoice.payment_succeeded` | 2446-2482 | Creator-app renewal, late-paid grace restore (`:1782-1837`), retry of the monthly switch's void of the superseded invoice. A transient Stripe read error returns 503 |

### #28056 live-status guard (`utils/late_subscription_event.py:55-92`, applied at `payment.py:2122-2143`)

For a `customer.subscription.*` event whose projection is a paid plan, and only when `BILLING_STALE_SUBSCRIPTION_EVENT_GUARD` is on (default on, `late_subscription_event.py:24-25`):
- `stripe.Subscription.retrieve(id)` gives the live object.
- Live is not `active`/`trialing`: the event is **ignored** with 200 (`payment.py:2130-2135`).
- Live is paid but `_paid_shape` differs (`items[0].price.id`, `current_period_end`, `cancel_at_period_end`, `cancel_at`; `late_subscription_event.py:41-52`): the **live** object is projected and written instead (`payment.py:2136-2143`).
- A failed read, a malformed object or a different id or customer **fails open** to last-delivery-wins and records a fallback (`late_subscription_event.py:28-38,68-89`).

Downgrade-shaped events (basic, or a canceled snapshot) take the other path. `preserves_current_paid_subscription` (`subscription_state_machine.py:54`) and `find_active_paid_subscription_for_user` (`utils/subscription.py:1157`) keep a stored or live paid subscription over a stale downgrade (`payment.py:2188-2201`). `transition(..., adopt_live_same_subscription=stale_guard)` (`:2221-2233`) makes the decision.

Everything after the decision writes `users/{uid}.subscription` with a plain update: `update_user_subscription` without `expected_stripe_grace` (`payment.py:2271-2280`; `database/users.py:2181-2183`). There is no compare-and-set against the row the decision read.

### Google Play

- `POST /v1/payments/play/purchases` (`routers/play_billing.py:47-68` → `utils/play_billing.py:531-580`): `subscriptionsv2.get`, the product check and the account-binding check (Go binds and verifies per rule I6; see SCA-8351). Then the deletion fence. The token is refused when it or its `linkedPurchaseToken` is bound to another uid (`:553-560`). A fresh bind is refused while Stripe is live (`:563-564`). `bind_purchase` uses a Firestore `create()` precondition on `play_subscription_purchases/{token_hash}` (`database/play_subscriptions.py:40-56`), so the first uid wins. `_settle` acknowledges and then calls `_grant` → `update_user_subscription` (`utils/play_billing.py:497-528,242-258`).
- `POST /v2/internal/play-billing/rtdn` (`routers/play_billing.py:80-94`): OIDC, base64 decode, then `handle_developer_notification` (`utils/play_billing.py:696-715`) → `apply_token` (`:610-670`). There is **no message-id dedup**. Every notification re-reads `subscriptionsv2.get` and projects Google's current state, so a replay or an out-of-order notification converges on Google's truth. A revoke is narrowed to the voided order (`:633-635`). A 5xx `PlayBillingError` returns 503, so Pub/Sub retries.
- `POST /v2/internal/play-billing/reconcile` (`routers/play_billing.py:97-105`): the scheduler re-reads up to 200 due tokens (`utils/play_billing.py:673-693`).
- Cross-provider guard: a live Play row makes the Stripe webhook cancel and refund the new Stripe subscription (`utils/play_stripe_guard.py:43-77` → `utils/stripe.py:629-653`, refund idempotency key `play-conflict-refund-{sub}`). A prepaid no-card subscription is kept and logged.

### R12 heal (`GET /v1/users/me/subscription`, `routers/users.py:1399`)

`origin/lane/gp-27-entitlements:backend-go/docs/ports/entitlements/DESIGN.md:173-191` lists it completely. The parts this unit owns are the write-on-GET `reconcile_basic_plan_with_stripe` (`utils/subscription.py:1890-1978`; it writes through `_persist_reconciled_subscription` `:1884-1887`) and the `billing:uid_heal:{uid}` claim, `SET NX EX 86400` (`utils/stripe_uid_heal.py:27-46`). The claim fails closed: a Redis error skips the search. The search runs on `metadata['uid']`, and the uid is escaped (`:54-57`).

## Money and idempotency invariants

Each invariant names the Python mechanism and the Go rule. The Go rules are what Slice 2 and Slice 3 implement, and what the parity and mutation suites prove.

| # | Invariant | Python today | Go rule |
| --- | --- | --- | --- |
| I1 | Only a signed Stripe event changes state | `construct_event` (`utils/stripe.py:538-545`), 400 otherwise | `stripe-go/webhook.ConstructEventWithOptions` with the same secret and the default 300 s tolerance. The raw body is read before any JSON decode. A missing secret refuses every event (503 at boot readiness, never accept-all) |
| I2 | A duplicate delivery applies at most once **or** is idempotent | Ledger default off; handlers re-project live state | The ledger is **on from the first Go delivery**: the same `stripe_webhook_events` lease document and hash. A mixed fleet then shares one receipt namespace, and a Python and a Go worker cannot both claim one event. The flip to `BILLING_WEBHOOK_LEDGER_ENABLED=true` on Python is a precondition of S3 (request `captain-webhook-ledger-on.md`) |
| I3 | A late or reordered paid snapshot never overwrites a newer one | #28056: live re-read; ignore or project live; fail open. Two preconditions gate the re-read: `BILLING_STALE_SUBSCRIPTION_EVENT_GUARD` on, and the **event snapshot's** status is `active` or `trialing` with a string id (`late_subscription_event.py:66-67`); any other snapshot is applied as delivered | Port `resolve_stale_paid_snapshot` verbatim, both preconditions included, with the same 4-field `_paid_shape`, the same fail-open cases and the same fallback label. Go adds nothing stricter in S3: parity first. D3 below proposes fail-closed (503 so Stripe retries) as a separate, measured change |
| I4 | Entitlement write is compare-and-set against the row the decision read | Not true: plain update after reads (`payment.py:2271-2280`). Only the grace path compares, and it compares fields of the stored `subscription` map, not the document (`users.py:2141-2162`). Before storing, `update_user_subscription` strips `features`, `limits` and the transient `_first_week_payment_status`, `_first_week_trial_conversion`, `_first_week_paid_since` and `_first_week_trialing` keys (`users.py:2119-2131`). When `first_week_enabled()` holds, the same transaction reads `paid_since`, `first_week_trialing` (`FIRST_WEEK_TRIALING_FIELD`) and `first_week_pending_paid_start` (`FIRST_WEEK_PENDING_PAID_START_FIELD`, `users.py:1847-1848`) and writes the derived patches (`users.py:2188-2215`) | `paymentstore.Entitlement.Apply(ctx, uid, expect Revision, next Subscription)` runs inside `docstore.Fenced`. **`Revision` is a canonical hash of the stored `subscription` map**: SHA-256 over a canonical encoding (keys sorted; Firestore integer, double, timestamp, null and map types tagged; timestamps in UTC microseconds), with one fixed sentinel when the field is absent. The decision's read computes it from the same map that it parses. Inside the transaction, `Apply` reads only the `subscription` field (plus the first-week fields when the flag is on), re-hashes it and compares. A mismatch returns `ErrChanged`, and the webhook answers 503, so Stripe redelivers and the decision is recomputed. **The revision is never the document `UpdateTime`.** Other writers bump that without touching the entitlement: `record_user_platform` (`users.py:220`) on authenticated calls, and `set_stripe_customer_id` (`users.py:1828`), which the webhook itself calls at `payment.py:2267` just before its own write at `:2271`. `set_stripe_renewal_state` (`users.py:2035`) is not one of them: it writes `subscription.cancel_at_period_end` (`users.py:2059-2067`), so a change it makes trips the CAS. `Apply` applies the same strip rule. Under the same `first_week_enabled()` value Python reads, it recomputes the three first-week fields inside the transaction from their fresh values. Those fields are derived in the transaction and are not part of the CAS. This is D2 |
| I5 | No entitlement write for an account being deleted | `_deletion_webhook_blocks_entitlement` checks once before the work (`payment.py:127-142`), cancels the Stripe subscription, and fails closed with 503. The write itself is unfenced except the grace path | Every write runs in `docstore.Fenced` (`internal/platform/docstore/docstore.go:240`). The marker read and the write share one transaction. The pre-check and the `cancel_subscription_for_account_deletion` call (`utils/stripe.py:378`) stay, because the cancel is the provider-side half. **Database alignment, for S2 and S3:** `Apply` writes the database that Python reads and writes subscriptions through: the default client `db` (`users.py:2134,2139`). For every write, not only the grace path, it refuses when the deletion-marker authority (`get_data_plane_firestore_client()`) is a different `(project, database)`, as Python's grace path does (`users.py:2136-2138`). The check runs at boot, and every `Apply` fails closed until it passes, so a marker read and a write never span two databases |
| I6 | One user is never billed by both Stripe and Play | `play_stripe_guard` in the webhook; Play bind refuses a live Stripe sub | Same two checks, same order. The refund keeps the idempotency key `play-conflict-refund-{sub}` |
| I7 | A code is redeemed once | Prepaid: `promotion_code_redemptions/{promo_id}.create()` claim (`database/promotion_redemptions.py:18-41`). Then a Stripe create keyed `prepaid-code-{promo}-{uid}`. Stripe `max_redemptions` is the backstop. Promotion code: see S2 table | Same document id, same `create()` precondition, same Stripe idempotency keys, byte for byte. A Python and a Go replica racing on one code then collide on one document. Claim release and abandoned-claim handling follow the contract in SCA-8351. Every Stripe write after a claim carries a key derived from `(promo id, uid)` |
| I8 | A referral grants once per referred account | `claim_referral_trial` is a transaction on `users/{uid}`; `referral` set means `already_claimed` (`database/referrals.py:12-38`, `utils/referrals.py:116-157`). Campaign months: transactions with the deletion marker read inside (`database/referral_campaign.py:95-110,290-368`) | Same predicates inside `docstore.Fenced`. Go does not create the user document; see D4 |
| I9 | Stripe mutations from user routes are idempotent per intent | Keys: `omi-trial-interval-…` (`payment.py:1346-1349`), `omi-monthly-switch-…` (`utils/monthly_switch.py:363`), `retention-apply-…`/`retention-claim-…` (`utils/retention_offer.py:252,273`), yearly switch (`utils/yearly_switch.py:245-257`). Checkout uses a fresh `uuid4` per request (`payment.py:1028`) | Same key strings, built by one `rules.IdempotencyKey` function per intent. Golden tests pin each string, because changing a key byte breaks dedup across a mixed fleet |
| I10 | Heal search at most once per owner per day | `SET billing:uid_heal:{uid} 1 NX EX 86400`, fail closed | Same key, value and TTL through `redisx`. A Redis error skips the search |
| I11 | Readers see a Go write within the cache bound | `invalidate_subscription(uid)` around the write (`users.py:2165,2222-2223`), the `subscription_cache` writer fence, and `credits_invalidated:{uid}` EX 120 (`database/redis_db.py:1652-1660`) | Every `Entitlement.Apply` runs inside `redisx.Writing("subscription_cache", uid, …)` (gp-27 `requests/fsr-writer-fence.md`) and then sets `credits_invalidated:{uid}`. `paid_since`, `first_week_trialing` and `first_week_pending_paid_start` commit in the same transaction as `subscription`, so a reader never sees one without the other. Their readers in the summary guarantee get the same bound |
| I12 | Out-of-band notifications send once | `claim_payment_recovery_notification`, `claim_trial_ending_notification`: Redis `SET NX` (`redis_db.py:1047-1090`) | Same keys and TTLs |

### `docstore.Fenced` and G2

The webhook, RTDN and reconcile routes carry no user token. Auth fences G1 (cutover) and G2 (directory plane, `endpoints.py:57-68`) therefore never run, and the uid comes from Stripe metadata, the customer index or the Play binding. In Python, `update_user_subscription` writes through the default client `db` (`users.py:2134`). The grace path refuses to run unless the deletion authority is on the same database (`users.py:2136-2138`). The referral campaign makes the same check (`database/referral_campaign.py:59-63`). Go rule, for S2 and S3 alike: `Entitlement.Apply` targets that same default database and refuses every write while the deletion-marker authority resolves to another `(project, database)` (I5). Provider writers also resolve the owner's plane with the G2 resolver **by uid** before `Fenced`. While G2 is unported, S2 and S3 refuse to start when directory routing is active (`routing_active()`, `config/directory_routing.py:21`, i.e. `DIRECTORY_ROUTING_MODE` is not `off`). This is the same "ported or shown off" gate as `docs/ports/README.md:16-23`, applied to unauthenticated writers (request `captain-g2-by-uid.md`).

## Reads, writes, cost, external APIs and implicit state

Firestore counts are document reads/writes in business logic, excluding auth. Go adds one marker read per `Fenced`/`FencedRead`. Stripe calls are free but share the account's API rate limit (live mode: 100 read and 100 write per second). They are the binding cost, so every Go Stripe call goes through one `Stripe` port with a per-route budget and the existing `ListReadBudget` (≤ 24 s, `utils/billing_reads.py:21-27`).

| Route | Firestore R / W | Stripe or Google calls | Redis | Implicit state touched |
| --- | --- | --- | --- | --- |
| P1 | user 1–2 / 0 (Python: provisioning write on miss) | ≤ 4 reads (+ price per plan, cached `stripe_price:{id}` 24 h) | price cache | `subscription_cache` read; local-currency resolution (`utils/local_currency.py`) |
| P2 | user + monthly usage / 0 (provisioning on miss) | 0 | 0 | catalog overage flags |
| Y1 | user 1 / 0 | ≤ 3 reads + 1 preview | 0 | price-test arm (`omi_flags`) |
| N1 | offer + user + Play 3 / 0 | ≤ 2 | 0 | `NEW_OWNER_OFFER_ENABLED`, arm |
| T1 | user 1 / 0 | 2 | 0 | |
| R1, R2 | 0 / 0 | 0 | 0 | `ENCRYPTION_SECRET`; PostHog |
| P3 | user, customer id, offer / 0 (reactivation: 2 W) | 2–5, then `Session.create` (or `Subscription.modify`) | `credits_invalidated` on reactivation | `stripe_customer_id`, `stripe_renewal_state` |
| P4 | user 1 / 1 + unlock batches | 3–8 incl. schedule release and modify | `credits_invalidated` | schedules released before change |
| P5 | user + renewal state / 1–2 + feedback | 1–3 | 0 | `stripe_renewal_state.revision` CAS |
| P17 | user + customer id / 0–1 | 1–2 + portal session | 0 | `stripe_customer_id` backfill |
| M1 | user / 1 + unlocks | 3 reads + preview + 3 writes | lock `users:{uid}:monthly_switch_lock` 120 s | `SUPERSEDED_INVOICE_KEY` metadata |
| N3 | offer / 1 create | 0 | 0 | arm assignment |
| T2 | user / 0 | 2 reads + 2–3 writes | lock `retention_offer:{customer}` 120 s | customer metadata claim |
| C1 | user + claim / 1 create (+ delete on undo) | 4 reads + 2–3 writes | rate limit | `promotion_code_redemptions` |
| C2 | user + claim + Play / 1 create + 1 update (+ customer id) | 4 reads + 2 creates | rate limit | as C1 |
| R3 | user (tx) / 1 | 0 (Firebase Auth `get_user`) | 0 | `subscription_cache` writer fence |
| P6 | per event: marker 1, user 1–3, ledger 2 (when on) / user 1, ledger 2, unlock batches | 0–4 (`Subscription.retrieve` live re-read, active-paid list, cancel/refund) | `credits_invalidated`, notification claims | event ledger, watermark, `stripe_renewal_state` |
| G1p | purchase + user + Play map / bind create + user + map | `subscriptionsv2.get`, `acknowledge`, Stripe evidence reads | rate limit | `play_subscription_purchases` |
| G2p, G3p | purchase / purchase + user | 1 `subscriptionsv2.get` (+ acknowledge) per token; G3p ≤ 200 per run | 0 | `next_check_at` schedule |
| N4 | `expires_at` query ≤ 2000 / 1 per offer | 0 (FCM push) | 0 | `last_call_sent` |
| E12 | see gp-27 `DESIGN.md:173-191` | ≤ 7 | `billing:uid_heal:{uid}` 24 h, `stripe_price:{id}` | write on GET |

**Implicit state.**
- `users/{uid}.subscription` has more than ten writers: webhook (5 paths), checkout-success projection, upgrade, cancel, monthly switch, retention, redeem, Play grant and revoke, referral trial, campaign grant, R12 heal and the default provisioning on read. Go owns them only through `Entitlement.Apply`, and a provider's writers move together (S3 cutover rule below).
- `users/{uid}.stripe_customer_id` is set by checkout (`payment.py:465`), the webhook adoption (`:2265-2268`) and the heal (`subscription.py:1884-1887`). Stripe Search on `metadata.uid` recovers a second customer (`stripe_uid_heal.py`).
- `stripe_renewal_state` revisioned display fence (`users.py:2029-2112`), written by the webhook on `cancel_at_period_end` edits (`payment.py:2103-2120`).
- Stripe subscription `metadata`: `uid`, `app_id`, `upgrade_type`, `redeemed_promotion_code_id`, `prepaid_code_redemption`, and `SUPERSEDED_INVOICE_KEY` from the monthly switch. These are routing inputs for later events. Go must write them byte for byte.
- Process-local: the `fresh_reader`/`fresh_reads` scopes (`database/fsr_read_cache.py`), the `ListReadBudget` (`utils/billing_reads.py:21-27`), the screen-vector Stripe cache (60 s/5 s), `stripe_price:{id}` Redis (24 h) and `stripe_supported_countries` Redis (7 d, `utils/stripe.py:627`).
- Flags read at call time: `BILLING_WEBHOOK_LEDGER_ENABLED` (off), `BILLING_STALE_SUBSCRIPTION_EVENT_GUARD` (on), `BILLING_UID_SUBSCRIPTION_HEAL` (on), `PREPAID_CODE_REDEEM` (off/cohort/on), `PAYMENT_ISSUE_MONTHLY_SWITCH_ENABLED` (on), `OMI_REFERRAL_CAMPAIGN_ENABLED` (off), `TRIAL_DECLINE_PUSH_MODE` (off), `PAYMENT_RECOVERY_NOTIFICATION_ENABLED` (on), `FIRST_WEEK_SUMMARY_GUARANTEE_ENABLED`. The last one defaults **on** in code (`rollout_default_on`, `config/summary_guarantee.py:97-101`). It is `'false'` for `desktop_backend` and the Cloud Run `backend` service (`deploy/runtime_env/prod.overlay.yaml:622,862`) but `'true'` for `backend-sync` (`:1397`), so its value depends on the service. It decides whether an entitlement write also maintains `paid_since`, `first_week_trialing` and `first_week_pending_paid_start` (I4). Go reads it per call from the environment of the service it runs in, with the same default-on rule. Go reads the same names. No new flag names are introduced.
- Fields written beside `subscription`: `paid_since`, `first_week_trialing` and `first_week_pending_paid_start`, written only when the first-week flag is on. The stripped transient keys (`features`, `limits`, `_first_week_*`) never reach Firestore (`users.py:2119-2131,2188-2215`).

## Crash, race, partial-failure and rollback matrix

| Case | Python today | Go design |
| --- | --- | --- |
| Same event delivered twice, concurrently | Ledger off: both run. Each re-projects live Stripe state, and the last write wins with the same value. Side effects (push, unlock, backlog hook) run twice, and the push is deduped by Redis NX | Ledger lease: one claims, the other gets 503 `busy` and Stripe retries, then 200 `duplicate` |
| Event replayed after 3 days (Stripe retry) | #28056 re-reads live: ignore or project live | Same (I3). With I4, a stale decision also loses the CAS |
| `subscription.updated` (old) after `subscription.deleted` | Live is `canceled`, so the paid-shaped event is ignored (`payment.py:2130-2135`) | Same |
| `subscription.deleted` (stale) after a newer replacement is active | `preserves_current_paid_subscription` or the active-paid lookup keeps the paid row | Same |
| Live read fails during a late event | Fails open: the event snapshot is written | Same in S3 (parity). D3 proposes 503 instead |
| Concurrent checkout and cancel | Checkout: Stripe creates the session, and the webhook later projects live. Cancel: `Subscription.modify(cancel_at_period_end)`, then writes. Both final rows are projections of live Stripe, so they converge, but the plain update can briefly store a stale row | Both go through `Entitlement.Apply` with CAS. The loser gets `ErrChanged`, re-reads live and retries once, then 503 |
| Replacement checkout, cancel of the old sub fails | See SCA-8351 | D5: the cancel runs **before** the new subscription is projected. If the cancel is not confirmed, nothing is written, the ledger lease is released without a receipt, and the handler answers 503. The stored row still holds the old subscription, so the redelivered `checkout.session.completed` is classified `replacement_checkout` again and the cancel is retried |
| Crash after the Stripe call, before the Firestore commit (P4) | Stripe is on the new price and the row is on the old plan. A retry hits the same-price branch, which answers 400 without rewriting the row (`payment.py:1204-1211`). The row is corrected only by the webhook | The same-price branch re-projects live Stripe through `Entitlement.Apply` before answering. Until S3, the Python webhook still heals |
| P4 fails after `_release_attached_schedules` | The release already runs after the validation and preview checks, immediately before the modify (`payment.py:1298`, `:1087-1113`). A modify that fails after it leaves the attached schedules released, and a pending scheduled change is lost | Same order (parity, not a departure). A failed modify is reported with the schedule state |
| P5: Stripe cancel commits, then the renewal-fence CAS misses | 409 "subscription changed" after Stripe committed (`payment.py:1487-1493`). A retry converges, because `cancellation_confirmed` short-circuits | Same, plus a bounded re-read and retry of the fence (once) before answering 409 |
| M1 crash between the invoice pause and the modify | The yearly invoice stays `auto_advance=False` until a retry or webhook (`utils/monthly_switch.py:279,356-363`). The Redis lock expires after 120 s | Same order and no new mechanism. A retry passes `already_switched` and the lock, and the webhook's `SUPERSEDED_INVOICE_KEY` void retry stays |
| P3 double submit | Two Checkout Sessions (fresh `uuid4` each, `payment.py:1028`). A second paid session goes through the webhook's replacement path | Same, with the D5 order. A per-(uid, price, minute) idempotency key is proposed as a measured follow-up, not a parity change |
| Crash after the prepaid-code claim, before the Stripe create | A retry by the same uid resumes, and the same idempotency key replays the create | Same document and key. Claim lifecycle: see SCA-8351 |
| Crash after the Stripe create, before `set_subscription` | The claim has an empty `subscription_id`. A retry replays the create through the idempotency key, but only within 24 h | Same |
| Play RTDN duplicate or reordered | State-based: each notification re-reads Google | Same. No message-id ledger is needed |
| Play bind race: two uids, one token | `create()` precondition: the first wins, the second gets `purchase_owned_elsewhere` | Same document id (`token_key` sha) |
| Account deletion starts mid-webhook | The pre-check passes, then the write lands on a marked account. The deletion pipeline later wipes it | `Fenced` refuses the write, and the pre-check cancels the Stripe subscription. No resurrection |
| Mixed fleet: Python and Go webhook both receive traffic | n/a | **Forbidden.** Stripe has one endpoint per URL. The S3 cutover moves the endpoint URL (or the gateway route for `/v1/stripe/webhook`) atomically. Python keeps the code but receives no events. The ledger (I2) is shared anyway, so a split-brain retry is suppressed and not double-applied |
| Mixed fleet: Go user routes (S2) with the Python webhook | n/a | Allowed. This is the S2→S3 window. Go writes through CAS. The Python webhook's plain update can land between Go's read and commit. When it changed the `subscription` map, Go gets `ErrChanged`, re-reads and retries once. A write of an identical map or of other fields does not conflict. A Python webhook write after a Go commit overwrites it only with a live-Stripe projection (#28056), which is today's behaviour |
| Mixed fleet: Go webhook (S3) with Python R12 heal (until S4) | n/a | Allowed. The Python heal writes only a basic or lapsed row (`utils/subscription.py:1890-1978`, gp-27 `DESIGN.md:142`), so it never overrides a live paid row. A heal that lands between the Go webhook's read and commit makes the webhook's CAS miss, and Stripe redelivers |
| Rollback | n/a | Route-level: the gateway sends the path back to Python. Every Go write is a document Python already reads (same fields, same ledger ids, same idempotency keys), so rollback needs no data migration. The S3 rollback also points the Stripe endpoint and the Pub/Sub push subscription back to Python |

## Departures from Python

- **D1 Ledger on.** Go never runs a webhook handler without a ledger lease. It needs Python's ledger on first (request).
- **D2 CAS entitlement writes.** `Entitlement.Apply` compares the canonical hash of the stored `subscription` map with the hash the decision read. It never compares the document `UpdateTime`, because `record_user_platform` and `set_stripe_customer_id` bump it without changing the entitlement (I4). `set_stripe_renewal_state` does change the map (`subscription.cancel_at_period_end`), so the CAS sees its flips. This mirrors Python's grace guard, which compares the stored map inside the transaction (`users.py:2141-2162`). Python's plain update stays on Python routes until they move.
- **D3 (proposed, not in S3) Fail closed on an unavailable live read.** Today #28056 fails open. A 503 lets Stripe retry for up to 3 days. It is measured first: fallback counts by reason from `record_fallback(component='webhook', from_mode='late_subscription_event_guard')`.
- **D4 No document creation on a user write.** The referral trial's `set(merge=True)` (`database/referrals.py:34`) can create `users/{uid}` when the document is missing. Go uses `Fenced` with an existing-document requirement.
- **D5 Replacement checkout: cancel before project.** Python comparison: see SCA-8351. Go contract for a `replacement_checkout` decision:
  1. Cancel the stored (old) subscription first. The cancel is idempotent: if Stripe reports that subscription already `canceled` (retrieve on a cancel error), it counts as confirmed.
  2. Only after the cancel is confirmed, project the new subscription through `Entitlement.Apply`.
  3. If the cancel is not confirmed, write nothing, release the ledger lease without a receipt, and answer 503.

  Go cancels before it projects; the rationale is in SCA-8351. With this order, every redelivery still sees the old subscription stored, recomputes `replacement_checkout` and retries the cancel until it succeeds or Stripe's retry budget runs out. Any other path that replaces one stored paid Stripe subscription with another carries the same cancel obligation; the case list is in SCA-8351.
- **D6 Removed HTML pages** (SUB rows). The redirect targets move to the web app; see the request.
- **D7 No write on GET.** S1 routes and R12 never provision a default row or migrate `free`. This is gp-27's D1, applied to P1 and P2.

## Slices and packages

- `internal/api/payments/rules`: the pure state machine (`transition`, `schedule_transition`, `preserves_current_paid_subscription`), `_paid_shape`, the Stripe→`Subscription` projection, idempotency keys and offer eligibility. It is a port of `utils/subscription_state_machine.py`, `utils/late_subscription_event.py:41-92`, the `payment.py:358-455` projection and the offer predicates.
- `internal/api/payments`: the handlers, with ports `Stripe`, `Play`, `Entitlements` (read), `EntitlementWriter`, `Ledger`, `Notifier` and `Clock`.
- `internal/adapters/paymentstore`: Firestore (`users/{uid}.subscription`, `stripe_webhook_events`, `stripe_webhook_subscription_order`, `promotion_code_redemptions`, `play_subscription_purchases`, offer records, the referral and campaign documents) and Redis (`billing:uid_heal`, `credits_invalidated`, notification claims, the switch lock).
- **Entitlement read port (consumer of gp-27, no edit to gp-27):** `payments.Entitlements { Current(ctx, call) (rules.Subscription, Revision, error) }`. `paymentstore` implements it with `entitlements/rules.ParseSubscription` and `ValidPlan` (`origin/lane/gp-27-entitlements:backend-go/internal/adapters/entitlementstore/plans.go:36-66`) inside its own `FencedRead`. It returns the revision for I4: the canonical hash of the raw `subscription` map that it parsed, never the document `UpdateTime`. `payments` imports only the pure `entitlements/rules` package, never `entitlementstore`. The request `entitlements-rules-revision.md` asks gp-27 to keep `ParseSubscription` exported.

Each slice gets its own `DESIGN: OK` and its own gateway flip. No slice takes traffic until G1–G3 are ported behind the shell's `Fence` or shown off (`docs/ports/README.md:16-23`).

1. **Slice 1: reads (7 routes).** P1, P2, Y1, N1, T1, R1, R2. These need the `Stripe` read port (a `stripe-go` client with the `ListReadBudget`), the `payments.Entitlements` consumer port and the price cache. Go never writes on GET (D7); the oracle asserts that Go wrote nothing. P1 and P2 are gated on gp-27's Slice 1 parse rules. Exit: parity on fixtures with the Stripe stub, plus a shadow comparison of P1 responses.
2. **Slice 2: user mutations (10 routes).** P3, P4, P5, P17, M1, N3, T2, C1, C2, R3. These need `Entitlement.Apply` (CAS, `Fenced`, writer fence), the Redis locks and every idempotency key byte for byte (I9). Precondition: S3's ledger request is in, because Go-written Stripe state is healed by Python's webhook until S3. Order inside the slice, lowest blast radius first: R3, N3, T2, P17, P5, C2, C1, M1, P4, P3. Exit: the mutation suite plus a 7-day cohort with no `ErrChanged` storms and no fallback increase.
3. **Slice 3: provider writers (5 routes).** P6, G1p, G2p, G3p, N4. Preconditions: Python ledger on (I2), G2-by-uid (I5), the writer fence, and the #28056 port with its fixtures. Cutover is **per provider and atomic**: the Stripe endpoint URL (or the gateway route) moves in one step, and the Play Pub/Sub push endpoint plus G1p and G3p move together. There is no dual-writer window. N4 moves with the scheduled-jobs runner. Rollback re-points the endpoint, and the shared ledger suppresses replays.
4. **Slice 4: R12 (E12).** It moves after S3 because its heal writes the same row that the webhook owns. Go R12 calls `Entitlement.Apply` for the heal, uses the same `billing:uid_heal` claim (I10), and composes the gp-27 read for the rest. Provisioning and the `free` migration on GET are dropped (D7).

## Subtract list

- **P15, P16, P18 HTML return pages.** They reflect nothing and contain no logic. At S2, the Go `Session.create` and the portal point `success_url`, `cancel_url` and `return_url` at web-app pages (request `web-billing-return-pages.md`). Python keeps serving them until the last Python-created session expires: Checkout sessions expire after 24 h at most, and portal sessions are short-lived. Then they are deleted.
- **P12 Connect return page.** It is deleted together with the creator cluster, or replaced by a web page if that cluster is ever ported.
- **F1 storefront `/v2/payments/plans`.** It is off by default and unset in every deploy overlay, so it is a 404 in production. It is not ported. Ask the Conversion owner to delete the route or put it on a ramp plan (request `captain-dormant-billing-routes.md`).
- **N2 new-owner-offer `/start`.** The flag is off in prod (`prod.overlay.yaml:1117`). N3 and N4 keep the window machinery alive, so only N2 is a candidate. The same request applies.
- **PY: creator marketplace (P7–P11, P13, P14, P19–P22).** These are Stripe Connect, payout preferences and creator-app subscriptions. They are another domain: payouts and the app store, coupled to `apps_db` and `utils/apps.py`. This unit does not port them. They move with an apps-payments unit, if one is ever scoped. The Stripe webhook's creator-app branches (`payment.py:1918-1962,2462-2467`) are the only shared surface. S3 ports them verbatim, because one endpoint receives both.
- **PY: referral campaign v2 (R4–R7).** It is dormant: the adapter is never ready, and production has preview uids only. It is not ported until the campaign has a launch date. `update_user_subscription` routes through `write_commercial_subscription` when the campaign is on (`database/users.py:2167-2178`). `Entitlement.Apply` must refuse to run while `OMI_REFERRAL_CAMPAIGN_ENABLED=true` until that path is ported, and it fails closed.
- **Not in this unit:** `scripts/billing_reconcile.py`, `scripts/finops/pull_stripe.py` and `scripts/support/find_stripe_entitlement_mismatches.py` are operator scripts that stay Python. The payment-recovery and trial-decline push schedulers stay with notifications; their claims (I12) are shared.

## Captain and cross-lane requests

- `requests/captain-webhook-ledger-on.md`: ramp Python `BILLING_WEBHOOK_LEDGER_ENABLED` before S3 (I2).
- `requests/captain-g2-by-uid.md`: an owner-plane resolver by uid for the unauthenticated writers (I5).
- `requests/captain-provider-endpoint-cutover.md`: one owner and mechanism for the atomic Stripe and Play endpoint moves (S3).
- `requests/entitlements-rules-revision.md`: gp-27 keeps `rules.ParseSubscription`/`ValidPlan` exported for the payments consumer port.
- `requests/web-billing-return-pages.md`: web pages that replace the three Stripe return pages (SUB).
- `requests/captain-dormant-billing-routes.md`: delete or ramp F1 and N2.
- Reused, not duplicated: gp-27 `requests/fsr-writer-fence.md` (`redisx.Writing`). Every `Entitlement.Apply` depends on it (I11).

## Parity and mutation test plan

- Golden Stripe event fixtures for each handled type × {in order, reordered, replayed, live read failing}. The parity daemon replays each fixture against Python and Go on the emulator and compares `users/{uid}`, the ledger documents and the recorded Stripe calls (a stub server).
- Every entitlement-writing fixture runs × `FIRST_WEEK_SUMMARY_GUARANTEE_ENABLED` ∈ {unset (default on), `'true'`, `'false'`}. The comparison includes `paid_since`, `first_week_trialing` and `first_week_pending_paid_start`. It asserts that `features`, `limits` and every `_first_week_*` key are absent from the stored map.
- I3 fixtures include an event snapshot whose status is not `active`/`trialing`: no live re-read happens, and the event is applied as delivered.
- Required CAS tests (I4, D2):
  1. **The webhook's own `stripe_customer_id` write does not trip the CAS.** A `customer.subscription.updated` with `set_customer` runs `set_stripe_customer_id` between the decision read and `Apply`, and `Apply` commits.
  2. Writers landing between read and commit:
     - `record_user_platform` and `set_stripe_customer_id` leave the `subscription` map unchanged, and `Apply` commits.
     - A `set_stripe_renewal_state` write that flips `subscription.cancel_at_period_end` returns `ErrChanged`, so a stale webhook cannot overwrite the user's renewal cancel.
     - A `set_stripe_renewal_state` write that leaves `cancel_at_period_end` at the same value commits.
  3. Any change to the `subscription` map between read and commit returns `ErrChanged`.
  4. A golden test pins the canonical encoding (key order, type tags, absent sentinel).
- Required database test (I5): `Apply` refuses, and S2/S3 readiness fails, when the users client and the deletion-marker authority resolve to different `(project, database)`.
- Mutants that must fail a test:
  - dropping signature verification
  - dropping the ledger claim
  - writing outside `Fenced`
  - skipping the #28056 live re-read
  - dropping the I3 snapshot-status precondition
  - replacing CAS with a plain update
  - **using the document `UpdateTime` as the CAS revision**
  - changing one idempotency-key byte
  - **projecting the new subscription before the replacement cancel**
  - **the old subscription's cancel fails, the event is redelivered, and the old subscription stays active**
  - ignoring the first-week flag, or storing a stripped key
  - weakening the Play bind's account verification (I6; cases in SCA-8351)

## Open questions

- Who owns the Stripe Dashboard endpoint URL change at the S3 cutover: Release or the captain?
- D3 fail-closed: is a Stripe retry storm during a Stripe read outage acceptable? The 3-day retry budget suggests yes.
- R12 (S4): whether Go may write on GET at all. This is carried over from gp-27's open question (`DESIGN.md:284`). This design proposes yes, only through `Entitlement.Apply`, and only after S3.
