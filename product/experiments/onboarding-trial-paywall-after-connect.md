# Pre-registration: trial offer after the Connect step (`onboarding-trial-paywall-after-connect`)

**Status: not ready to enable.** The code is in the app, dormant. Two things must both be true
before any account is enrolled: the build has `OnboardingTrialPaywallPlacement.enrollmentBuilt`
(a constant, `false` today), and the rule below is active. With the constant `false` the app never
asks the rule, stores nothing and runs the shipped onboarding, even if someone activates the rule.
The constant is turned on only by the change that lands every item under "Blocking preconditions"
at the end of this page. Do not activate the rule before that.

**Question.** Does offering the 7-day trial after the Connect step, instead of right after
sign-up, cut early trial cancels without losing paying Omi owners?

**Why.** Onboarding trial starts Nov 17 to 28, followed for 48 hours: people with no Omi paired
cancelled in the app at 17.3% (39/225), people who paired at 6.3% (38/599). Two reviewed timelines
started a trial in seconds, skipped Connect within 6 seconds and cancelled within a day. Plaud and
Fieldy both offer their plan after pairing.

**Enrollment** (Omi flag store rule `onboarding-trial-paywall-after-connect`, boolean, mobile).
The rule only says who is in the experiment. In a build with enrollment, the app asks for a fresh
answer while the reader is on the consent screen. A fresh `true` from an active rule enrolls the
account. Everything else leaves it out: no rule, an inactive rule, an account the rule leaves out,
a failed read (even with an earlier `true` kept on the phone), a read that has not answered when
the reader taps Agree, analytics off. The window closes at Agree: an answer that arrives later
assigns nothing. An account that is left out keeps the shipped order, stores nothing for the
experiment, sends no exposure and is not in the readout. The store answers `enabled: false` for an
inactive rule and for an account the rule leaves out, so the phone cannot tell those apart; that
is why `false` is never an arm.

**Arms.** The phone splits enrolled accounts 50/50 by a hash of the account id
(`OnboardingTrialPaywallPlacement.armFor`), independent of the rule's own rollout hash:
- `signup` (control): the shipped order. Sign-up, consent, trial paywall, 30-day downsell, steps.
- `after_connect`: sign-up, consent, the steps up to Connect, then the same trial paywall and the
  same 30-day downsell when the reader leaves Connect, paired or not. Same page, same prices, same
  `onboarding` source. The first Home tap sheet keeps its rules.

The rule's rollout percentage is the share of new accounts enrolled, not the split: 100% enrolls
everyone and still gives two equal arms.

**Unit.** One account, enrolled on the consent screen of its first onboarding run on this phone.
The arm is stored on the phone for the run (`onboarding/trialPaywallPlacement/<uid>`), so a
relaunch or a rule change mid-run never moves a reader, and is cleared when onboarding completes.
A reader who already left the sign-up paywall is never enrolled. The phone is the only place the
arm lives today: a second phone, a reinstall or signing out and back in starts a new run. That is
blocking precondition 1.

**Exposure.** The first `$feature_flag_called` with
`$feature_flag = onboarding-trial-paywall-after-connect` per account. The arm is that event's
`$feature_flag_response` (`signup` or `after_connect`). It is recorded when an enrolled run enters
the steps, once per account and arm per launch while onboarding lasts. When the analytics identity
has not settled on the account yet, the exposure waits for it and is sent with the time of entry
in `occurred_at`; it is dropped if a different identity settles. Order by `occurred_at`, not by
ingestion time. An account with both responses is excluded and counted (expected: none on one
phone, the split is a function of the account id).

**Impressions.** In both enrolled arms the paywall is stored as presented at the moment its route
opens, which is where `Paywall Variant Shown` and `Paywall Opened` are sent, and the write is
checked first. The same presentation coming back after the app was killed is not sent again,
whether or not a price had rendered. The downsell does the same with `Trial Upsell Shown`. Closing
a paywall counts as an answer only when the page had rendered a price the reader could buy.

**Join key.** `distinct_id` (the app identifies with the account id) and event time at or after
the exposure. Outcomes are joined to the exposure by account across launches. Do not filter
outcomes on the event property `$feature/onboarding-trial-paywall-after-connect`: the phone sets it
only on launches during onboarding, so a trial start or a cancellation on a later launch does not
carry it.

**Outcomes.** Not final: the readout needs outcomes confirmed by the payment provider (blocking
precondition 2). The app events below are what exists today and are kept as a cross-check only.
- Onboarding trial start (app side): `Subscription Plan Changed` with
  `change_source = mobile_checkout` and `previous_plan = basic`, by an exposed account, after its
  first `Paywall Opened` with `source = onboarding` and before its `Onboarding Completed`. Known
  gaps: a full-price Google Play purchase emits the same event, Play trial lengths are set in Play
  and are not always 7 days, and a checkout that completes after the app was killed emits nothing.
- Trial length (app side): `Trial Upsell Claimed` with `source = onboarding` is intent. It fires on
  the button, before checkout, and says nothing about the length of a later successful start.
- Early cancel (app side): `Subscription Cancel Confirmed` fires before the cancellation request
  succeeds and misses cancellations made in Google Play.
- Provider side, required for the decision: trial start, trial length and cancellation time from
  Stripe (subscriptions with `metadata.uid` = the account) and from Google Play, joined to the
  exposed account within the windows below. If only Stripe can be reconciled, enrollment and the
  decision are limited to a Stripe cohort that can be verified.

**Primary metrics.** Early cancels per confirmed onboarding trial start, and confirmed onboarding
trial starts per exposed account (7-day window after exposure).

**Secondary / guardrails.** Paid conversion at trial end per exposed account (Stripe); `Onboarding
Completed` per exposed account; `Onboarding Device Choice` connected share; 30-day share of
confirmed starts; `Product Error` per account.

**Baseline (Nov 17 to 28, sign-up order).** 2,945 readers saw the sign-up paywall; 2,263 (76.8%)
left the Connect step within 48 hours (1,185 connected, 1,078 skipped) and 682 never did. 797
started a trial within 30 minutes of the paywall: 524 connected, 238 skipped, 35 never left Connect.

**Decision rule.** Ship `after_connect` when its early cancel rate (early cancels per confirmed
onboarding trial start) is lower and paid conversion at trial end per exposed account (Stripe) is
not lower than `signup` by more than 5% relative. Read it once each arm has 2,000 exposed accounts. The registry review date (2026-12-16) is a checkpoint: if an arm is
short of 2,000 by then, renew the date and keep running.

**Safety stop (not a ship decision).** Switch the rule off when, after 1,000 exposed accounts per
arm, confirmed onboarding trial starts per exposed account are lower by more than 15% relative, or
`Onboarding Completed` per exposed account is lower by more than 5% relative. This check only stops the arm. It
never ships it.

**Kill switch.** Two levels. A build without `enrollmentBuilt` ignores the rule and any stored arm
completely. In a build with it: deactivate the rule. Phones stop enrolling new runs once they read the changed
rule: the flag store serves a new rule version to every phone within its normal propagation (allow
a few minutes), and a phone that cannot reach the store enrolls nobody. Required release
behaviour (blocking precondition 1, not built): once a phone reads the inactive rule it also
suppresses deferred offers that are still pending, without replaying the sign-up offer; such a
run stays in the readout. Today's code, reachable only in debug builds, does not do this: a run
already enrolled finishes in its stored arm, `after_connect` included. Until precondition 1
lands, the kill switch for a released build is the build gate itself.

**Blocking preconditions.** All of these land before `enrollmentBuilt` is turned on and before
the rule is activated. None of them is in #27039.
1. Account-level first order and offer history. The first order an account got, a sign-up order
   it entered by default included, is kept for the account before any surface can change it, and
   is honoured across devices, a reinstall and sign-out. An inactive rule suppresses deferred
   offers that are still pending, without replaying the sign-up offer. Today the arm and the
   answers live on one phone, and an enrolled run finishes in its stored arm.
2. Provider-confirmed outcomes: trial start, trial length and cancellation from Stripe and Google
   Play, or an experiment limited to a Stripe cohort that can be verified. Checked with a
   full-price purchase, a failed cancel, a cancel made outside the app and a checkout completed
   after the app was killed.
3. Fresh eligibility before each deferred offer, the 30-day downsell after an interrupted checkout
   included, and the current Google Play trial terms before the page promises them.
4. Backend, `backend/routers/payment.py`: reject an ineligible trial request before both
   reactivation paths (lines 924-940, 964 and 543), and keep one completable Stripe trial checkout
   per account (lines 960-982 and 1782-1824).
5. The plan read after Connect gives no feedback for up to 4 seconds, and a failed or slow read
   drops the deferred offer for that launch. Show progress or move the read earlier, and count
   the dropped offers in the guardrails.
6. A test-mode purchase on a real iOS and a real Android phone, on a release build: enrollment,
   both arms, the unenrolled case, physical pairing through Connect, the exposure and the outcomes
   arriving under the account, and the rule switched off after it has propagated.

**Owner.** Goal: Conversion. Created 2026-12-02. Review by 2026-12-16.
