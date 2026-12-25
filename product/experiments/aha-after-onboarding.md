# Pre-registration: the trial offer right after the first summary (`aha-after-onboarding`)

**Status: off, no rule.** Asked for by Nik's experiments consultant on Dec 25 2026. Nothing starts before
Nik approves the start and the split, and the consultant writes "go".

**Question.** Do more new owners start a trial when the offer opens right after their first summary, instead
of waiting until 72 hours have passed since the onboarding paywall?

**What changes.** Today the first-summary offer (`source = aha_first_summary`) waits until no paywall was
shown for 72 hours. In the test arm the onboarding paywall no longer counts for this one offer. The paywall,
prices and trial terms are the same in both arms.

**Who.** Free, trial-eligible accounts with an Omi that closed the onboarding paywall, saw no other paywall
in the last 72 hours and have not seen this offer. Accounts stored in the onboarding paywall test
(`users.paywall_tests.hard_position`) are not assigned. An account with a prepaid code is not on the free
plan, so it never gets the offer.

**Arms.** `control`: today's 72 hours. `test`: the offer opens. 50/50 by account proposed. The house rule for
new tests is 90/10, so the split is Nik's call. Assigned by the server, independently of `pro-moments`.

**What still holds the offer back, in both arms:** any other paywall in the last 72 hours, including the
Home trial sheet; Home's free-minutes row in the same session; a store-review request in the same session; a
recording, a call or a pendant update; subscription screens hidden.

**Exposure.** `$experiment_exposure` with `$feature_flag = aha-after-onboarding`, the arm and
`source = aha_first_summary`, sent by the app once per account and phone, in both arms, at the point where
the offer would open. The server's `$feature_flag_called` marks assignment, which comes earlier and includes
accounts that never reach the point: do not use it as the denominator.

**Primary metric.** Trial starts within 7 days of the exposure, per exposed account (Stripe).

**Also read.** First payments, cancellations within 48 hours, refunds, app opens, days with a pendant
recording. All results also by the account's `pro-moments` arm.

**Size.** About 340 exposed accounts per arm to see 9.7% become 17%, about 600 for 15% (80% power, 5%
two-sided).

**Decision.** Ship when trial starts are clearly higher and first payments are not lower. Otherwise keep the
72 hours.

**Stop.** The paywall breaks or cannot be closed, or refunds, cancellations or app opens get clearly worse:
`omi_flags.py ... set aha-after-onboarding --inactive`. The app returns to the 72 hours at its next read, at
most 15 minutes of use later.

**Known limits**
- It needs a store build. The app must know that the last paywall was the onboarding one, and a new install
  runs onboarding before any patch can apply. A paywall recorded without its opener counts as another
  paywall, which keeps today's hold.
- The offer opens after the reader leaves a summary they looked at for 3 seconds. If the arm has not
  arrived yet, that visit follows today's rule and is not counted; the next one is.
- While `onboarding-paywall-hard-position` draws every new account of a platform, that platform has no
  readers for this test.
