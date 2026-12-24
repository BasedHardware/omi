# EXP-005 — one reminder after 3 days without a pendant connection

Prepared December 22, 2026 for SCA-10470 and SCA-4816. No enrollment.
This is a rebuild of the November 27 preregistration. Screen approval, repository
gates and a separate launch decision are pending. Leave the enable rule absent.

This file is the analysis contract. It is committed before the first enrollment and
the implementation names this path. Changing the primary metric, the eligibility
predicate, or the split after enrollment begins requires a **new experiment id**,
because the arm is a salted hash of the id and the roster cannot be reconstructed
retroactively.

## Hypothesis

A person with a paired pendant who has not connected it for three days but still
opens the app will reconnect more often if the app shows one reminder on open than
if it shows nothing — and that reconnection reduces subscription cancellation.

## Why randomized

The 2026-11-25 churn-journey read (`omi-workspace data/run-2026-11-25-churn-journeys/README.md`)
found that 78% of paying stoppers still open the app in the week after they stop,
only 9–12% of them visit a device screen, and cancellers cancel a median of 14 days
after they stop. Pendant drop-off is therefore correlated with the same latent
engagement that predicts cancellation, so an unrandomized rollout would produce a
significant and meaningless number. The 50% holdout is what makes the estimate causal.

## Unit, assignment, split

- **Unit:** authenticated Firebase uid. Assignment unit = analysis unit.
- **Assignment:** `sha256('EXP-005-pendant-reconnect-nudge:' + uid)`, first byte
  < 128 → treatment, else holdout. Stable across reinstalls and app versions.
- **Split:** 50/50, standing, not a one-shot; enrollment continues so the
  long-horizon cancel metric accumulates.
- **Enrollment happens before delivery, identically for both arms.** The holdout is
  included in the PostHog event stream (`Pendant Reconnect Nudge Eligible` with
  `arm=holdout`), so it cannot vanish from the denominator.

## Suppression scope (v1)

**Launch decision required.** The 30-day display cap is per installation. It
survives sign-out and account switches, so one account can suppress another on
a shared phone. Reinstalling or using a second phone can show the same person
another row. This falls short of a per-person limit. Before enabling, obtain
explicit acceptance of that scope or implement an authenticated account-wide
claim for both arms. Repeat exposure can change the effect in either direction.

The app writes a local 30-day enrollment receipt per account in both arms.
Regardless of receipt resets, count each uid only once, at its earliest Eligible
event in the entire experiment. Report the fraction of mature treatment users
with multiple distinct Shown events in the first 30 days, including zero-show
users in the denominator. Never deduplicate by installation.

## Eligibility

All of:

1. A saved pendant paired to the signed-in account (Omi CV1 or Friend Pendant, as in the pendant-stop survey).
2. At least 72 elapsed hours since the observed end of a live link. A new link
   clears the offline clock for that account and pendant. If loss was unobserved,
   start conservatively at the first disconnected launch with pairing evidence.
   Never count time spent connected.
3. Home is in the foreground with an available, visible prompt slot under Today.
   Payment, recordings at risk and the other existing Home prompts take priority.
   Neither arm enrolls while the slot is occupied or offscreen.
4. No reconnect nudge shown in the last 30 days.
5. The other drop-off surface (SCA-4815's one-tap "why did you stop" question) and
   the 24 h sync-stall alert have not fired today. Collision is decided on
   `pendant_dropoff_surface_last_day` (local calendar day), written by both surfaces.

WAL uploads keep sync timestamps fresh while the pendant is disconnected, which is
why eligibility uses the offline interval and ignores `lastSyncTimestamp`.

## Treatment

One dismissible row under Today on Home, shown at most once per installation in
30 days. Tapping it starts the saved-device reconnect and opens Device Settings.
Closing or swiping it away dismisses it without connecting. No push, modal or
second surface. Holdout sees no reminder and spends no display or daily claim.

## Metrics

**Primary outcome** is a successful pendant reconnection in the 168 hours
after first enrollment. Count at least one mobile `Device Connected` with
the pair `properties.type` and `properties.hardware_family` equal to
`omi` and `omi_cv1` or `friendPendant` and `friend_pendant` in (start, start + 168h].
The hardware family excludes DevKit, Neo and Glass despite a shared Omi type.
This measures a new link observed by DeviceProvider on any of the person's
phones. Attempts, taps, watches, pairing events and daily totals do not qualify.

**Secondary outcome** is a scheduled Stripe subscription cancellation within
(start, start + 720h]. Use `Billing Subscription Cancellation Scheduled` from
`stripe_webhook_authoritative_owner`. This proxy misses other stores, immediate
terminations and cancellations that never schedule an end. It cannot establish
all-store churn. Report separately and descriptively.

**Guardrails — stop for harm:** cancellation rate materially worse than holdout at any
interim look, rows dismissed more than 90% of the time with no reconnect lift, and any
rise in notification opt-outs or app uninstalls.

## Power — and what is not knowable yet

The reconnect baseline for the eligible population is **unmeasured**. The eligibility
funnel is logged by the events above; the table gives planning scenarios. Fix the target
before opening the roster and do not adapt it to observed outcomes.

Two-proportion, two-sided α=0.05, power 0.80, 50/50:
`n/arm = 7.85 × [p₀(1−p₀) + p₁(1−p₁)] / Δ²`

| Baseline reconnect (7 d) | Effect | n/arm | Total |
| --- | --- | --- | --- |
| 12% | +12 pp (2×) | 157 | 314 |
| 12% | +6 pp | 552 | 1,104 |
| 25% | +10 pp | 326 | 652 |
| 10% | +5 pp | 683 | 1,366 |

At ~100 eligible enrollments per week, the middle rows are 7–11 weeks plus 7 days of
maturation. Stated plainly: a single in-app row cannot plausibly move 30-day
cancellation by a detectable amount. Cancellation is reported because the goal needs
its direction and CI, not because a 30-day readback at this volume can confirm it.

## Readout schedule

Use the 12% to 18% planning scenario, 552 per arm. Read once at 276 mature
accounts per arm and once when both arms reach 552. Include every mature
account at the prespecified read, including any excess in the larger arm.

- **Interim** at 50% of the primary target: report CI only. Stop **only** for guardrail harm.
- **Confirmatory** at the powered total, counting only enrollments whose 7-day window
  has fully elapsed.
- **Cancellation readout** no earlier than 30 days after each enrollment, matured
  (`enrolled_at <= now() - INTERVAL 30 DAY`); reported as direction plus CI.

No dashboard-watching is promoted to a decision.

## Coverage required before enrollment

**Current ingestion cannot measure this endpoint.** The keep list in
`contracts/analytics/posthog.json` gives the new events and `Device Connected`
the default 2% sample. Those rows support presence checks only. One person's
probability of appearing depends on their number of links. Multiplying by 50
cannot recover the fraction of people reconnecting.

Keep enrollment off until an authorized, costed full-coverage stream exists
for both arms and all outcome events over the full follow-up. New PostHog
keep-list entries require a separate signed waiver. None is claimed here.
Validate ingestion before enrollment and again before analysis. The reader
rejects rows tagged as sampled, but cannot detect missing rows or stripped
sampling tags.

## Analysis

Use a complete, access-controlled JSON Lines export from before launch through
a fixed complete-through watermark. Include all four event types named below,
across builds, with top-level `event`, `distinct_id` (authenticated uid) and
nested `properties`. Supply an offset-aware UTC watermark accounting for delivery
lag. No roster file, identifiers or production data belong in this repository.

```sh
python3 scripts/experiments/pendant_reconnect.py export.jsonl --as-of 2027-02-01T00:00:00Z
python3 -m unittest discover -s scripts/experiments
```

- `Pendant Reconnect Nudge Eligible` supplies the first enrollment and randomized
  `arm`. Keep holdout and all assigned treatment, including never shown. A second
  arm for the same person invalidates the read.
- `Pendant Reconnect Nudge Shown` supplies delivery diagnostics only. Deduplicate
  retries using `event_id`. Neither taps nor viewing are a condition for analysis.
- `Device Connected` uses the exact `device.type.name` emitted by
  `AnalyticsManager.deviceConnected` after device setup in `DeviceProvider.setConnectedDevice`.
  For all three mobile events use `client_app_profile=production` and
  `properties.occurred_at`. In `app/lib/utils/analytics/analytics_manager.dart`,
  `_track` records UTC at enqueue and delivery preserves it. The PostHog SDK
  capture timestamp can be later. Do not substitute it or a daily bucket.
- `Billing Subscription Cancellation Scheduled` uses the Stripe webhook creation
  time in `properties.occurred_at` from `backend/utils/observability/subscription_events.py`.
  Supply this server stream even though it has no mobile profile.

Use only people whose full outcome window ends by the watermark. An absent
outcome counts as zero, so confirm stream coverage before interpreting rates.
Opt-outs, device clock error and dropped telemetry limit observation. Report
numerators, denominators, Wilson 95% intervals for each proportion and the
unadjusted treatment minus holdout difference in percentage points with a
Newcombe 95% interval. Empty samples have null estimates. No covariate adjustment.

## Kill switch

`pendant-reconnect-nudge` (PostHog, read by the app) must be explicitly enabled for
any user work. The app requires a fresh authenticated boolean true from the Omi
flag store. Missing, inactive or unreadable answers suppress enrollment, events
and display. Check that the roster is empty before any authorized start.
