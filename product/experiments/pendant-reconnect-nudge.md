# EXP-005 — one reminder after 3 days without a pendant connection

Revised December 28, 2026 for SCA-10470 and SCA-4816. Nobody has enrolled,
so the primary outcome can still change under EXP-005. Screens were approved
December 23 and the test was approved December 28 subject to working tracking.
Leave the enable rule absent until the Churn lead verifies coverage.

This file is the analysis contract. It is committed before the first enrollment and
the implementation names this path. Changing the primary metric, the eligibility
predicate, or the split after enrollment begins requires a **new experiment id**,
because the arm is a salted hash of the id and the roster cannot be reconstructed
retroactively.

## Hypothesis

A person with a paired pendant who has not connected it for three days but still
opens the app will reconnect more often if the app shows one reminder on open than
if it shows nothing. This test measures reconnecting. We do not expect to
detect a change in cancellations.

## Why randomized

The 2026-11-25 churn-journey read (`omi-workspace data/run-2026-11-25-churn-journeys/README.md`)
found that most paying stoppers still open the app in the week after they stop, few of them
visit a device screen, and cancellers cancel some time after they stop. The rates are private. Pendant drop-off is therefore correlated with the same latent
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

The 30-day display cap is per installation, accepted December 28. It survives
sign-out and account switches, so one account can suppress another on a shared
phone. Reinstalling or using a second phone can show the same person another
row. Repeat exposure can change the effect in either direction.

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

**Primary outcome** is at least one completed local day with
`connected_seconds > 0` on an eligible pendant in `Mobile Device Health Daily`.
Use the seven calendar dates immediately after first enrollment, excluding the
enrollment date. A link established that day counts if it continues into day 1.
This measures established link time. Android pending attempts can contribute
to `connected_time_fraction`, so never use that field. A missing seconds value
cannot establish a link.

Use `device_model` equal to `Omi CV 1` or `Friend Pendant`. The latter is the
Friend Pendant connector's model. Plain `Friend` is excluded by the CV1
classifier, and Limitless is a separate type. The daily event lacks the type
and advertised name used by the eligibility code. Generic fallbacks such as
`Omi Device` can also describe a DevKit, so the strict filter can miss genuine
CV1 days. Apply the same filter in both randomized arms.

Use the local date in `day` even for late rows. Day 7 ends at the start of
day 8. Allow seven further local days for backfill, so maturity begins at
midnight on day 15 in the enrollment time zone. Include every mature account
in its assigned arm. Count missing outcomes as zero and report by arm how many
had no health row at all in days 1–7 and how many had no eligible model row.
Differences in reporting or app use can bias the observed effect.

**Secondary outcome** is a scheduled Stripe subscription cancellation within
(start, start + 720h]. Use `Billing Subscription Cancellation Scheduled` from
`stripe_webhook_authoritative_owner`. This proxy misses other stores, immediate
terminations and cancellations that never schedule an end. It cannot establish
all-store churn. Report separately and descriptively.

**Guardrails — stop for harm:** cancellation rate materially worse than holdout at any
interim look, rows dismissed more than 90% of the time with no reconnect lift, and any
rise in notification opt-outs or app uninstalls.

## Power and readout schedule

Use a 55% planning baseline from the related pendant-stop survey population.
The target is 63%, an eight percentage point gain. For equal arms, two-sided
α = 0.05 and 80% power, the normal approximation gives

`n/arm = (1.960 √(2 × .59 × .41) + .842 √(.55 × .45 + .63 × .37))² / .08² ≈ 592.3`.

- **Interim** when both arms reach 297 mature accounts. Report intervals only.
  Stop only for guardrail harm.
- **Confirmatory** when both arms reach 593 mature accounts (1,186 total at
  minimum). Include all mature accounts at each read, including any excess
  in the larger arm. Do not adapt the target to observed outcomes.

- **Cancellation readout** no earlier than 30 days after each enrollment, matured
  (`enrolled_at <= now() - INTERVAL 30 DAY`); reported as direction plus CI.

No dashboard-watching is promoted to a decision.

## Coverage required before enrollment

The proposed keep list covers Eligible, Shown, Tapped and Dismissed in full
under the December 28 waiver. Daily health and the Stripe outcome already
have full coverage in the configuration. Leave `Device Connected` sampled.
The presence query checks delivery only. Before enrollment verify the merged
keep list is applied and the mobile export includes the enrollment time zone,
local day, model and established seconds. Check both arms and stream coverage
again before analysis. The reader rejects sampled rows but cannot detect
dropped events or stripped tags.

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
- `Mobile Device Health Daily` supplies the local day and link evidence.
  For all three mobile events use `client_app_profile=production` and
  `properties.occurred_at` (UTC enqueue time) for the watermark. Convert first
  Eligible to the event's IANA `properties.$timezone` to derive day zero.
  Missing or invalid enrollment zones invalidate the export. Do not infer
  the zone from UTC, a current profile or a delayed SDK capture timestamp.
  Travel and different phones can shift local dates.

- `Billing Subscription Cancellation Scheduled` uses the Stripe webhook creation
  time in `properties.occurred_at` from `backend/utils/observability/subscription_events.py`.
  Supply this server stream even though it has no mobile profile.

Require the full window including any backfill allowance by the watermark. An absent
outcome counts as zero, so confirm stream coverage before interpreting rates.
Opt-outs, device clock error and dropped telemetry limit observation. Report
numerators, denominators, Wilson 95% intervals for each proportion and the
unadjusted treatment minus holdout difference in percentage points with a
Newcombe 95% interval. Empty samples have null estimates. No covariate adjustment.

## Kill switch

The Churn lead verifies an empty roster and coordinates the authorized flag
writer for `omi_flags/pendant-reconnect-nudge` in the Omi flag store. Enable
for all eligible clients. The app assigns the 50% holdout locally. An absent,
inactive or unreadable rule suppresses enrollment, events and display.
