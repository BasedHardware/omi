# Play Billing: switch-on and Android store review

Google Play has rejected every Android production update since 2026-10-23 under the Subscriptions policy
("Currency differences with prominent display price"): the app sold Omi Pro through Stripe Checkout with a
US$ price, while Google requires the in-app price to match Play's own purchase sheet in the buyer's currency.
The app is in no alternative-billing program, so new Android purchases must go through Google Play Billing.

`ANDROID_BILLING=play` on the prod `backend` service is that fix. It takes effect only for Android builds at or
above `ANDROID_PLAY_BILLING_MIN_BUILD` (1617, the first version code with the Play code). Older Android builds,
iOS, web and desktop are unchanged, and existing Stripe subscribers keep their plan and its management.

## Order of operations

A reviewer uses a fresh account, so the cohort cannot cover them: the switch must serve **before** a build is
sent for review, and the build under review must be 1617 or later.

1. Merge the change to `backend/deploy/runtime_env/prod.overlay.yaml`. `omi-deployer` serves it at 10% for an
   hour and then at 100% (see `backend/deploy/runtime_env/README.md`). During the 10% hour a build at or above
   1617 can get either answer from one request to the next; only internal testers run such builds until the
   store release, so do not test or submit during that hour.
2. Confirm the serving value (every revision with traffic must say `play`):

   ```bash
   gcloud run services describe backend --region us-central1 --project based-hardware --format=json \
     | jq '[.status.traffic[] | {revisionName, percent}]'
   gcloud run revisions describe <revision> --region us-central1 --project based-hardware --format=json \
     | jq '.spec.containers[0].env[] | select(.name | test("ANDROID_BILLING|ANDROID_PLAY_BILLING_MIN_BUILD"))'
   ```

3. Check the newest internal-track build on a phone with an ordinary account that is **not** in the
   `android-play-billing` rollout cohort and has no paid plan: Settings → Plan and every paywall show Play's
   prices in the phone's Play currency, "Billed by Google Play", and the same amount on Google's sheet. No US$
   on a non-US Play account, no card form, no web checkout. The full script is in the description of PR 26078
   (steps 17 to 22 and 27 are the reviewer-facing ones).
4. In Play Console, replace the pending production release. A release with a build below 1617 (1605 was the
   last one sent) shows the Stripe paywall whatever the server says, and Google will reject it again. Create
   the production release from the newest internal build, staged at 1%, and discard the old pending one.
5. Publishing overview → Send for review. Only the account owner's role can press it; the press submits every
   pending change of the app together, so read the list first. In the policy issue's appeal form ("I believe I
   have fixed this issue") say that subscriptions are now sold through Google Play Billing with Play's
   localized prices.
6. After approval the rollout ladder is the one in `.github/agent-docs/mobile-release-process.md`.

## What must already be true (checked 2026-11-30)

| Item | How to check |
|---|---|
| Product `omi_pro`, base plans `monthly` and `yearly`, offer `trial-7d` are Active | Play Console → Monetize with Play → Subscriptions |
| Real-time developer notifications point at `projects/based-hardware/topics/play-billing-rtdn` | Play Console → Monetization setup |
| Push subscription `play-billing-rtdn-push` delivers to `/v2/internal/play-billing/rtdn` with the push identity | `gcloud pubsub subscriptions describe play-billing-rtdn-push` |
| Hourly job `play-billing-reconcile-hourly` is enabled and answers 200 | `gcloud scheduler jobs list --location us-central1`; request log of `/v2/internal/play-billing/reconcile` |
| Secret `PLAY_ACCOUNT_ID_HMAC_KEY` has an enabled version (without it nobody is sent to Play) | `gcloud secrets versions list PLAY_ACCOUNT_ID_HMAC_KEY` |
| `androidpublisher.googleapis.com` is enabled | `gcloud services list --enabled` |
| A license-tester purchase was granted end to end | backend log `play_billing test purchase granted`, `play_billing rtdn outcome=active` |

## What to watch after the switch

- `play_billing rtdn outcome=` and `play_billing reconcile counts=` lines keep arriving; a non-2xx on either
  internal route makes Pub/Sub or Scheduler retry.
- `POST /v1/payments/play/purchases`: 503 `play_unavailable` or `play_not_configured` means purchases cannot
  be bound (publisher access or the secret).
- `play_billing_double_charge`: see `play-billing-double-charge.md`.
- Account deletion with a live Play plan: see `play-billing-deletion.md`.
- A reader whose phone has no usable Play Store, or whose country Play does not sell in, gets "Unable to load
  plans" with Retry and cannot subscribe on the phone; the web app still sells to them.

## Rollback

Set `ANDROID_BILLING` back to `stripe` in the same overlay (one PR, about 1.5 h; break-glass as in
`backend/deploy/runtime_env/README.md`). Then only members of the `android-play-billing` rollout cohort buy
through Play. Existing Play subscribers keep their plan, renewals, cancellation and refunds: notifications and
reconcile do not read the switch.

Do not roll back as a routine step while a build at or above 1617 is in review or in production: those users
would see the Stripe paywall again, which is the state Google rejects. The same holds for raising
`ANDROID_PLAY_BILLING_MIN_BUILD` above a build that is in the store.
