# Pre-registration: where onboarding offers the trial (`onboarding-trial-paywall-after-connect`)

**Status: built, not enrolling.** No rule exists. The split and the screens are Nik's; the rule is
created only after he approves them and the open preconditions at the end of this page are
accepted or closed. The Dec 2 money review (NO-GO for exposure) still applies to the items marked
open.

**Question.** Does offering the 7-day trial after the Connect step, or at sign-up and again after
Connect, earn more paid subscribers per onboarding entrant than offering it only at sign-up?

**Why.**
- Onboarding trial starters who had not paired cancelled within 48 hours at 24.5%, paired ones at
  8.7%.
- Owner 7-day trials ending Nov 29 to Dec 7 paid 44% (294/668).
- Plaud and Fieldy show their paywall after pairing; Pocket shows it before
  (`~/mobile-ux-agent/runs/2026-12-02/competitors-live/{pocket,plaud,fieldy}/log.md`).
- Nik's variant (Dec 9): "two paywalls, one at the start, one at the end." The trial variant has
  no end-of-onboarding paywall today (`_maybeShowOnboardingPaywall` returns for it), so arm `both`
  is built here.

**Arms** (the server splits enrolled readers in thirds by
`rollout_hash('onboarding-trial-paywall-placement-arm', uid)`, independent of the rule's own hash
and of `paywall-trial-yearly-only`):
- `signup` (control): the shipped order. Sign-up, consent, trial paywall, 30-day downsell, steps.
- `after_connect`: sign-up, consent, the steps up to Connect, then the same trial paywall and the
  same 30-day downsell when the reader leaves Connect, paired or not.
- `both`: the shipped sign-up paywall and downsell, then, for a reader who did not start a trial
  there, the same trial paywall once more when they leave Connect, paired or not. No downsell after
  the second paywall. Skipped when a fresh plan read says the reader is paid or no longer
  trial-eligible.

Same page, prices and `onboarding` source in every arm. The first Home tap sheet keeps its rules.

**Enrollment and eligibility.** `POST /v1/payments/onboarding-paywall-tests`
(`backend/routers/paywall_tests.py`, `backend/utils/onboarding_paywall_tests.py`), asked while the
reader is on the consent screen of their first onboarding run, off the path to the first step. An
active rule enrolls a reader once if they are on a free plan, never billed by Stripe or Google
Play, still trial-eligible, on a build that buys through Stripe, and not reserved by Superwall
on the requesting platform (`utils.omi_flags.superwall_reserves`). The arm is stored on `users/{uid}` (`paywall_tests.placement`), so
a second phone, a reinstall or a rule change never moves the account to another arm. The phone
keeps the arm for the run and the window closes at Agree: an answer that arrives later leaves that
run in the shipped order with no exposure (the account stays stored but unexposed, and is not in
the readout).

Play-billed Android is excluded. Play could carry this test (it changes order, not terms), but
the readout needs provider-confirmed outcomes and Stripe is the one we can verify by uid today.

**Precedence.** Shares traffic with `paywall-trial-yearly-only`, assigned independently; report
Test 1 by placement arm and this test by trial-terms arm as a check (both splits are uniform within
each other). Not exclusive with `paywall-decline-offer`: that test changes what the decline moment
offers, in every arm here.

**Exposure.** `$feature_flag_called`, `$feature_flag = onboarding-trial-paywall-after-connect`,
response `control` (the `signup` arm; PostHog compares every arm against `control`), `after_connect` or `both`, when an enrolled run enters the steps, once per
account and arm per launch while onboarding lasts. When the analytics identity settles late, the
event waits for it and carries the time of entry in `occurred_at`. Order by `occurred_at`.

**Impressions and outcome events** (in `contracts/analytics`, names match the keep-list, not
sampled): `Paywall Variant Shown` / `Paywall Opened` (`source = onboarding`) and `Trial Upsell
Shown` where the route opens, counted once per presentation, a presentation that comes back after
a kill not counted again. The `both` arm's second paywall also sends `Onboarding Second Paywall
Shown` (once) and `Onboarding Second Paywall Answered` (`purchased` | `closed`).

**Join key.** `distinct_id` (the account id) and event time at or after the exposure. Do not filter
outcomes on `$feature/onboarding-trial-paywall-after-connect`: it is set only on launches during
onboarding.

**Primary metric.** Paid subscribers per exposed onboarding entrant: an account with a Stripe
subscription (`metadata.uid`) that has a paid invoice within 21 days of exposure (covers a 7-day
trial started in the first 14 days, and the 30-day downsell started but not yet charged is counted
as not paid at that point, read again at 45 days).

**Secondary / guardrails.** Confirmed trial starts per exposed entrant; early cancels (48 h) per
trial start; `Onboarding Completed` per exposed entrant; connected share of `Onboarding Device
Choice`; refunds and disputes per first charge; `Product Error` per entrant. For `both`, the share
of trial starts that came from the second paywall.

**Sample size.** Plan for 2,100 exposed per arm, the midpoint of the 2,000–2,200 range for paid
subscribers per entrant. Superwall reserves all iOS traffic. In Nov 26–Dec 9, 2026, 1,339 of 1,364
first Android onboarding paywall viewers matched the reconstructed eligibility checks. The other 25 had no
matching Firestore user record. First viewers are a proxy for entrants at consent. At 100%, that
estimates 95.6 eligible/day, or 31.9/arm/day. Allow 66 days of enrolment and 21 days for outcomes.
If the Dec 15 train is live and approved that day, enrolment ends about Feb 19 and the read is
Mar 12 (Feb 21 and Mar 14 for a Dec 17 start). See the [registry](README.md#where-the-numbers-come-from)
for the billing checks and historical limits.

**Decision rule.** Ship an arm when its paid subscribers per exposed entrant beat `signup` at the
read and `Onboarding Completed` is not lower by more than 5% relative. Read at 2,000 exposed per
arm. The registry review date is a checkpoint: renew it while arms are short.

**Safety stop (not a ship decision).** After 700 exposed per arm, switch the rule off when an arm's
confirmed trial starts per exposed entrant are lower than `signup` by more than 20% relative, or
`Onboarding Completed` per exposed entrant is lower by more than 5% relative.

**Kill switch / rollback.** Deactivate the rule. The server then returns no arm to new and stored
readers. Before the second paywall (`both`) the phone asks again, and an inactive rule or a failed
read drops it. An `after_connect` reader already past sign-up has seen no paywall yet, so with the
rule off they still get the deferred paywall once, after Connect (builds with
`onboarding-paywall-hard-position`; earlier builds drop it); only a failed read drops it. The
sign-up paywall is never replayed. No app release needed.

**Superseded by `onboarding-paywall-hard-position`.** An account in that test gets no arm here and
no new assignment; this rule is switched off when that test launches.

**Preconditions** (from the Dec 2 money review and #27039):
1. Account-level arm: **done**, stored server-side per account. Offer answers (presented,
   answered) are still kept per phone, so a second phone mid-onboarding can see the offer again:
   **open**.
2. Provider-confirmed outcomes: **done by design**, the readout uses Stripe by uid and the cohort is
   Stripe-only.
3. Fresh eligibility before each deferred offer: **done** (fresh plan read before the deferred
   paywall and the second paywall). The 30-day downsell after an interrupted checkout has no extra
   read of its own: **open**.
4. Backend: trial requests are refused before both reactivation paths: **done**
   (`backend/routers/payment.py`, with tests). One completable Stripe trial checkout per account:
   **open**; a second completed checkout replaces the first through the existing webhook path.
5. The plan read after Connect can take up to 4 seconds with no feedback, and a slow read drops the
   offer for that launch: **open**; count dropped offers in the guardrails.
6. A test-mode purchase on a real iPhone on a release build through every arm, with physical
   pairing through Connect: **open**.

**Owner.** Goal: Conversion. Created 2026-12-02. Rewritten 2026-12-09 for three server-assigned
arms. Review by 2026-12-16.
