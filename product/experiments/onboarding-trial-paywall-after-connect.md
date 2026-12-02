# Pre-registration: trial offer after the Connect step (`onboarding-trial-paywall-after-connect`)

**Question.** Does offering the 7-day trial after the Connect step, instead of right after
sign-up, cut early trial cancels without losing paying Omi owners?

**Why.** Onboarding trial starts Nov 17 to 28, followed for 48 hours: people with no Omi paired
cancelled in the app at 17.3% (39/225), people who paired at 6.3% (38/599). Two reviewed timelines
started a trial in seconds, skipped Connect within 6 seconds and cancelled within a day. Plaud and
Fieldy both offer their plan after pairing.

**Enrollment** (Omi flag store rule `onboarding-trial-paywall-after-connect`, boolean, mobile).
The rule only says who is in the experiment. The app asks for a fresh answer while the reader is on
the consent screen. A fresh `true` from an active rule enrolls the account. Everything else leaves
it out: no rule, an inactive rule, an account the rule leaves out, a failed read (even with an
earlier `true` kept on the phone), a read that has not answered when the reader taps Agree,
analytics off. An account that is left out keeps the shipped order, sends no exposure and is not
in the readout. The store answers `enabled: false` for an inactive rule and for an account the rule
leaves out, so the phone cannot tell those apart; that is why `false` is never an arm.

**Arms.** The phone splits enrolled accounts 50/50 by a hash of the account id
(`OnboardingTrialPaywallPlacement.armFor`), independent of the rule's own rollout hash:
- `signup` (control): the shipped order. Sign-up, consent, trial paywall, 30-day downsell, steps.
- `after_connect`: sign-up, consent, the steps up to Connect, then the same trial paywall and the
  same 30-day downsell when the reader leaves Connect, paired or not. Same page, same prices, same
  `onboarding` source. The first Home tap sheet keeps its rules.

The rule's rollout percentage is the share of new accounts enrolled, not the split: 100% enrolls
everyone and still gives two equal arms.

**Unit.** One account, enrolled on the consent screen of its first onboarding run. The arm is
stored on the phone for the run (`onboarding/trialPaywallPlacement/<uid>`), so a relaunch or a rule
change mid-run never moves a reader, and is cleared when onboarding completes. A reader who already
left the sign-up paywall is never enrolled.

**Exposure.** The first `$feature_flag_called` with
`$feature_flag = onboarding-trial-paywall-after-connect` per account. The arm is that event's
`$feature_flag_response` (`signup` or `after_connect`). It is sent when an enrolled run enters the
steps, once per launch while onboarding lasts. An account with both responses is excluded and
counted (expected: none, the split is a function of the account id).

**Join key.** `distinct_id` (the app identifies with the account id) and event time at or after
the exposure. Outcomes are joined to the exposure by account across launches. Do not filter
outcomes on the event property `$feature/onboarding-trial-paywall-after-connect`: the phone sets it
only on launches during onboarding, so a trial start or a cancellation on a later launch does not
carry it.

**Outcomes** (existing events, existing names, `source` unchanged):
- Confirmed onboarding trial start: `Subscription Plan Changed` with
  `change_source = mobile_checkout` and `previous_plan = basic`, by an exposed account, after its
  first `Paywall Opened` with `source = onboarding` and before its `Onboarding Completed`. It is
  emitted with `Upgrade Succeeded` after a completed checkout. `previous_plan = basic` leaves out
  reactivations, which also emit `Upgrade Succeeded`; the `Onboarding Completed` bound leaves out
  the Home and Settings offers. No time window from `Paywall Opened`: a paywall that comes back
  after a relaunch is the same presentation and is not sent again. One per account: the first.
- Trial length: 30 days when `Trial Upsell Claimed` with `source = onboarding` falls between that
  `Paywall Opened` and the start, else 7 days. `Trial Upsell Claimed` alone is intent (it fires on
  the button, before checkout) and is never counted as a start.
- Cross-check against Stripe before the decision: subscriptions with `metadata.uid` = the account,
  a trial (`trial_start` set, 7 or 30 days) and `created` at or after the exposure. Report the two
  counts side by side; Stripe wins a disagreement.
- Early cancel: `Subscription Cancel Confirmed` by the same account within 48 hours after its
  confirmed start.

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

**Kill switch.** Deactivate the rule. Phones stop enrolling new runs once they read the changed
rule: the flag store serves a new rule version to every phone within its normal propagation (allow
a few minutes), and a phone that cannot reach the store enrolls nobody. A run already enrolled
finishes in its stored arm, `after_connect` included, and stays in the readout.

**Before turning the rule on.** The money review of #27039 is NO-GO for exposure until the backend
rejects ineligible trial requests before any reactivation and keeps one open trial checkout per
account. Also verify on a release build, with a test account on a real iOS and a real Android
phone: the enrollment and both arms, the unassigned case, physical pairing through Connect, and
that the exposure and the outcome events above arrive in PostHog under the account.

**Owner.** Goal: Conversion. Created 2026-12-02. Review by 2026-12-16.
