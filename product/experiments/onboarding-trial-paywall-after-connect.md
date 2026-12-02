# Pre-registration: trial offer after the Connect step (`onboarding-trial-paywall-after-connect`)

**Question.** Does offering the 7-day trial after the Connect step, instead of right after
sign-up, cut early trial cancels without losing paying Omi owners?

**Why.** Onboarding trial starts Nov 17 to 28, followed for 48 hours: people with no Omi paired
cancelled in the app at 17.3% (39/225), people who paired at 6.3% (38/599). Two reviewed timelines
started a trial in seconds, skipped Connect within 6 seconds and cancelled within a day. Plaud and
Fieldy both offer their plan after pairing.

**Arms** (Omi flag store rule `onboarding-trial-paywall-after-connect`, boolean, bucketed by account):
- off (`signup`): the shipped order. Sign-up, consent, trial paywall, 30-day downsell, then the steps.
- on (`after_connect`): sign-up, consent, the steps up to Connect, then the same trial paywall and
  the same 30-day downsell when the reader leaves Connect, paired or not. Same page, same prices,
  same `onboarding` source. The first Home tap sheet keeps its rules.

**Unit.** A signed-in reader who reaches the steps after consent and whose account the rule
answered (on or off). The order is decided once per onboarding run and stored on the phone, so a
relaunch or a rule change mid-run never moves a reader. A reader the rule did not answer (no rule,
a failed or slow read, analytics off) keeps the sign-up order and is not an exposure, so slow
networks do not pile into one arm. A reader who already left the sign-up paywall stays in the
sign-up order, also not an exposure. Exposure = `$feature_flag_called` with
`$feature_flag = onboarding-trial-paywall-after-connect` and the order (`signup` or
`after_connect`) as the response; the reader's later events carry
`$feature/onboarding-trial-paywall-after-connect`.

**Primary metrics.** `Subscription Cancel Confirmed` within 48 hours of `Upgrade Succeeded` per
onboarding trial start, and `Upgrade Succeeded` per exposed reader (7-day window).

**Secondary / guardrails.** Paid conversion at trial end per exposed reader (Stripe); `Onboarding
Completed` per exposed reader; `Onboarding Device Choice` connected share; `Trial Upsell Claimed`
per exposed reader; `Product Error` per reader.

**Baseline (Nov 17 to 28, sign-up order).** 2,945 readers saw the sign-up paywall; 2,263 (76.8%)
left the Connect step within 48 hours (1,185 connected, 1,078 skipped) and 682 never did. 797
started a trial within 30 minutes of the paywall: 524 connected, 238 skipped, 35 never left Connect.

**Decision rule.** Ship `after_connect` when its 48-hour cancel rate (`Subscription Cancel
Confirmed` within 48 hours per onboarding trial start) is lower and paid conversion at trial end
per exposed reader (Stripe) is not lower than `signup` by more than 5% relative. Read it once each
arm has 2,000 exposed readers. The registry review date (2026-12-16) is a checkpoint: if an arm is
short of 2,000 by then, renew the date and keep running.

**Safety stop (not a ship decision).** Switch the arm off when, after 1,000 exposed readers per
arm, `Upgrade Succeeded` per exposed reader is lower by more than 15% relative, or `Onboarding
Completed` per exposed reader is lower by more than 5% relative. This check only stops the arm. It
never ships it.

**Kill switch.** Deactivate the rule. New runs use the sign-up order at once; a run already in
`after_connect` finishes in it.

**Owner.** Goal: Conversion. Created 2026-12-02. Review by 2026-12-16.
