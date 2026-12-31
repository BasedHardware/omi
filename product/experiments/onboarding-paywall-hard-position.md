# Pre-registration: a paywall with or without a close, at the start or the end of onboarding (`onboarding-paywall-hard-position`)

**Status: enrolling since 2026-12-22**, Omi rule v327, PostHog 715894 (results only). Nik ordered
the test on Dec 21 2026. The paywall, prices, trial terms and plans are the shipped ones in every
arm.

## 2026-12-30 addendum — hard paywall after pairing

David Zhang approved a new 50/50 comparison on current mobile builds. The proposed weights are
`{"arms":{"hard_start":50,"hard_after_connect":50}}`. Keep the released-version limits. Only builds
sending both `paywall_plan=true` and `paywall_after_connect=true` can enter this split. The app
advertises support at consent even while tuning loads. Turning off Connect-first still allows a
skip without a paywall.

- `hard_start` (v1) shows the hard Pro paywall after consent, before Connect.
- `hard_after_connect` goes straight into Connect-first onboarding. Pairing opens the same hard
  paywall before training, with the same initial confirmation and 20-second safety checks. Anyone
  without an Omi can shop in the Waiting Room and sees the paywall only after pairing later.

Use new assignments from this comparison only. At entry after consent, PostHog derives
`$experiment_exposure` from the single `$feature_flag_called` with the exact arm name. Include
signups that never pair. Judge D14 net paid revenue per signup plus hardware margin, with
`Device Paired` as the guardrail. The planned sample size is about 1,250–1,900 per arm.

## Changes since launch

- **2026-12-24 14:29 UTC, rule v327:** weights went from 25/25/25/25 to `soft_start` 50 and
  `hard_start` 50. `soft_end` and `hard_end` stay in the payload at 0, so they take no new readers
  and keep the ones they have. Nik's experiments consultant asked for it, so the two start arms fill
  twice as fast. The start arms were 1:1 before and after, so their data can be pooled. The
  comparison of start against end stops at the accounts enrolled by then. A pooled hard against
  soft comparison must be split by position or use the start arms only.
- **2026-12-23 23:31 UTC, inside Superwall:** English iOS readers get one of two versions of the
  same paywall, 50/50: a close button, or a text link that closes it. A hard arm hides both.

## Stop and read plan, set Dec 24 2026 before any paid result

This replaces the sample size, the decision rule's enrolment targets and the 300-per-arm safety stop
in the pre-registration below.

- Enrol to 600 exposed accounts in each start arm, about Dec 31, 2026. No winner is called earlier.
- Read paid subscriptions per exposed account on Jan 8, 2027, with connected hours per account.
- Stop earlier only for harm (a broken paywall, crashes, failing purchases) or on the word of Nik or
  his experiments consultant.
- Report the accounts in `soft_end` and `hard_end` separately. Never pool them into the start arms.
- 600 per arm finds only a large paid difference, about 45% relative. A smaller gap
  reads as "not shown", not as "no effect".
- Shipping a hard arm stays Nik's call.

## Pre-registration

**Question.** Two questions in one test, read as two main effects and their interaction:
1. Does a paywall the reader cannot close start more subscriptions per onboarding entrant than the
   same paywall with a close?
2. Does the paywall after the last onboarding step start more than the paywall right after
   sign-up?

**Why.**
- Nik, Dec 21 2026: some readers get a paywall with no close, and the read is total conversion into
  a subscription; a paywall at the very end of onboarding may do better because the reader has
  already put in the work. One test over soft/hard and start/end.
- Most first-time onboarding entrants see the sign-up paywall, and most of those close it. The rates
  are private.
- Test 3 (`onboarding-trial-paywall-after-connect`) moves the paywall to the Connect step on
  Android only. This test moves it past every step and covers iOS, where Superwall draws the
  paywall.

**Arms** (four, weighted by the rule's payload; the server picks by
`rollout_hash('onboarding-paywall-hard-position-arm', uid)`, independent of the rule's own hash and
of every other test):

| Arm | Paywall shown | Close |
|---|---|---|
| `soft_start` (control) | after sign-up and consent, before the first step: the shipped order | yes; the 30-day downsell follows a close, as today |
| `hard_start` | same place | none |
| `soft_end` | nothing at sign-up; after the last step, before Home | yes; the same downsell follows a close |
| `hard_end` | nothing at sign-up; after the last step, before Home | none |

"None" means no close control, the system back and the swipe do not leave the paywall, and a
relaunch during onboarding comes back to it. The reader leaves it by starting the trial, buying,
or restoring a purchase. Restore, terms and the plan picker stay. No downsell in a hard arm,
because it follows a close.

The paywall is the one the reader would get today: Superwall's for an account `superwall-paywalls`
reserves (placement `omi_onboarding_paywall`, including the agency's three designs), the app's
trial page for everyone else. For a hard arm the app passes `omi_hard = true` to the Superwall
placement and each paywall hides its close when it is set; the app itself blocks back and presents
the paywall again if it is dismissed without a purchase.

**The app never holds a reader on a guess.** Before a hard paywall opens, and every 20 seconds
while it is open, the phone asks the server whether the account is still in a hard arm. A "no"
(rule off, arm removed, a version above the rule's `max_version`, a build hidden for App Review,
or the account now has a plan, for example paid in
a checkout the phone saw as left) or two unanswered reads in a row give the reader a close and the
rest of that run behaves as soft. If the first read fails, the paywall opens soft.

**Enrollment and eligibility.** `POST /v1/payments/onboarding-paywall-tests`
(`backend/routers/paywall_tests.py`, `backend/utils/onboarding_paywall_tests.py`), asked while the
reader is on the consent screen of their first onboarding run. An active rule with a valid payload
enrolls a reader once if they are on a free plan, never billed by Stripe or Google Play, still
trial-eligible and on a build that buys through Stripe. Readers Superwall reserves are included.
Only a build that can place and lock the paywall is enrolled: it says so with `paywall_plan=true`.
Store builds from before this test ask the same endpoint without it and get no arm, so the stored
arm always belongs to a run that could show it.
Excluded: Play-billed Android, any app version above the rule's highest released version for its
platform (`max_version`, below: a build under App Review or in testing gets the shipped flow), and
any build or account whose subscription screens are hidden for App Review (`app_review_config`),
which keeps today's behaviour. The arm is stored on
`users/{uid}` (`paywall_tests.hard_position`, with `assigned_at`), so a second phone, a reinstall
or a weight change never moves the account. The phone keeps the answer for the run, and the window
closes at Agree: an answer that arrives later leaves that run in the shipped order, unexposed.

The response carries the arm name and two independent fields, `paywall_position` (`start` |
`after_connect` | `end`) and `paywall_dismissible`. The phone acts on the fields, so a new arm is a payload change.

**Rule payload.** `{"arms": {"soft_start": 25, "hard_start": 25, "soft_end": 25, "hard_end": 25}}`.
Weights are relative; an arm at 0 takes no new readers and keeps the ones it has; an arm removed
from the payload ends for its stored readers too. A new arm is
`"name": {"weight": 10, "position": "end", "dismissible": false}`. No rule, an inactive rule, 0%
or a payload that does not parse enrolls nobody and holds nobody. The rule's `platforms` limits it
to one platform, and `allow_uids` at 0% serves named accounts only (the pre-launch check).

**Highest released version (`max_version`).** Optional, beside `arms`:
`"max_version": {"ios": "1.0.618"}`. It names, per platform, the highest app version that is live in
the store. A phone of that platform whose `X-App-Version` is higher, missing or unreadable is
outside the test for that call: nothing is assigned, a stored arm is not returned (so the account
is not held and sees the shipped flow), and Test 3 treats it as any reader outside this test. The
stored arm is untouched and comes back when the same account asks from a released version. A
platform with no value has no limit; a build number is compared when the limit has one
(`1.0.619+1894`). A `max_version` that is not `{"ios" | "android": "<version>"}` leaves every phone
out. This is what keeps App Review out: a version waiting for review is above the limit whether or
not `app_review_config` hides it. TestFlight and Play internal builds of that version are out too.
The launch owner raises the value when a version becomes `READY_FOR_SALE` (the payload is written
whole, arms included):

```bash
python backend/scripts/omi_flags.py --project based-hardware --database omi-flags \
  set onboarding-paywall-hard-position \
  --payload '{"arms": {"soft_start": 25, "hard_start": 25, "soft_end": 25, "hard_end": 25}, "max_version": {"ios": "1.0.618"}}' \
  --reason "hard/soft paywall test: highest released iOS version 1.0.618" --yes
```

**Precedence.**
- Test 3: an account in this test gets no Test 3 arm and no new Test 3 assignment. An account
  already stored in Test 3 with its paywall decided on the phone keeps that run. The launch owner
  switches Test 3's rule off at launch; a reader already past sign-up in `after_connect` still gets
  its deferred paywall once, and the `both` arm's second paywall is dropped.
- Test 1 (`paywall-trial-yearly-only`) keeps running, assigned independently: report this test by
  trial-terms arm as a check.
- `superwall-paywalls` and the agency's design test inside it are untouched: the design split is
  Superwall's and is uniform within every arm here.

**Exposure.** `$feature_flag_called`, `$feature_flag = onboarding-paywall-hard-position`, response
`control` (the `soft_start` arm), `hard_start`, `soft_end` or `hard_end`, when the enrolled run
enters the steps after consent: the same moment in all four arms, before any paywall. Once per
account and arm per launch while onboarding lasts. When the analytics identity settles late the
event waits for it and carries the time of entry in `occurred_at`. The server stores `assigned_at`
at enrolment and does not send a second exposure (`backend/utils/product_telemetry.py` keeps the
client impression the only one).

**Impressions and outcome events** (kept in full by the PostHog keep-list): `Paywall Variant
Shown` / `Paywall Opened` (`source = onboarding`), `Superwall Paywall Shown`, `Superwall Paywall
Action`, `Trial Upsell Shown` (the downsell), `Billing Subscription Started` (server, from Stripe),
`Billing Subscription Cancellation Scheduled`, `Onboarding Completed`, `Device Onboarding
Completed`, `Mobile Device Health Daily`.

**Join key.** `distinct_id` (the account id), event time at or after the exposure. Do not filter
outcomes on `$feature/onboarding-paywall-hard-position`: it is set only on launches during
onboarding.

**Primary metric.** Accounts that start a trial or a paid Stripe subscription per exposed entrant:
`Billing Subscription Started` within 7 days of exposure, the same definition as "Trial or paid
subscription started" on PostHog experiment 708394.

**Secondary.** Accounts with a paid Stripe invoice within 21 days of exposure, per exposed entrant
(read again at 45 days for the 30-day downsell). Yearly subscriptions started (`interval = year`).
Stripe revenue per exposed account (`stripestripe_invoice.amount_paid`, day 21 and day 45).

**Guardrails, each per arm.**
- `Onboarding Completed` per exposed entrant.
- Pendant connected within 24 hours of exposure (`Device Onboarding Completed`).
- Pendant connected hours in the first 7 days: `Mobile Device Health Daily`,
  `connected_time_fraction` x 24, summed per exposed entrant.
- Cancellation scheduled within 48 hours of a trial start, per trial start.
- Refunds and disputes per first charge, from Stripe (the PostHog events are sampled at 2%).
- `Product Error` per entrant. This event is kept for a stable 2% of accounts, so it only shows a
  large break; read it within the sampled accounts.

A hard arm is expected to finish onboarding less often: a reader who will not start a trial cannot
pass. That cost is read on connected hours, paid invoices and revenue per exposed entrant, not on
`Onboarding Completed` alone.

**Sample size.** The daily count of eligible accounts is private.
- Main effects (two arms against two): 2,600 per side, 1,300 per arm, detects a 15% relative
  change at 80% power, two-sided 5%. About 16 days of enrolment.
- One arm against control, and the interaction: 2,600 per arm, about 32 days.
- A 10% relative change needs 2,900 per arm for a main effect, about 36 days.
Add 7 days for the primary metric and 21 for paid invoices. iOS showed no sign-up paywall on
1.0.615 to 1.0.617 from Dec 19 to Dec 21 21:08 UTC (the App Review hide stayed on for live
versions), so those days are not in the baseline.

**Decision rule.** Read the two main effects at 1,300 exposed per arm and each arm at 2,600. Ship
the arm with the most paid-invoice accounts per exposed entrant at day 21 when its primary metric
also beats `soft_start`, its refunds and disputes per first charge are not higher than
`soft_start` by more than 2 points, and its connected hours per exposed entrant are not lower by
more than 10% relative. Shipping a hard arm is Nik's call whatever the numbers say.

**Safety stop (not a ship decision).** After 300 exposed per arm, set a hard arm's weight to 0, or
switch the rule off, when its trial starts per exposed entrant are below `soft_start`, when its
48-hour cancellations per trial start are more than 15 points above `soft_start`, or on any
dispute or store complaint that names the paywall. Stop a soft arm the same way when its trial
starts are lower than `soft_start` by more than 20% relative.

**Kill switch / rollback.** Deactivate the rule (or set it to 0%). The server then returns no arm
to new and stored readers. A reader held on a hard paywall is freed on the phone's next read, at
most about a minute later (20-second poll, plus the flag store's 15 to 60 second refresh), and
gets a close. A `soft_end` or `hard_end` reader still in the steps keeps the end placement for
that run, with a close, so nobody loses their only paywall. No app release needed.

**Preconditions.**
1. A store build with the app side is live on each platform. A Shorebird patch alone does not
   reach this test's readers: a patch applies on the next cold launch, and a new install runs
   onboarding on its first one. **Open** until the first train after the merge is live.
2. The Superwall onboarding paywalls hide their close when `omi_hard` is true and show it when it
   is absent: iOS 303754 (control), 305300 and 305301 (the agency's designs, version 3), Android
   303787. **Done** Dec 21 2026 21:47 UTC, checked on each `paywall_url`; the audience note on
   campaign 124046 says so. The after-checkout offers (303755, 303788) keep their close: it returns
   the reader to the held paywall.
3. Test 3's rule is switched off at launch. **Open** (launch owner).
4. A purchase through a hard arm on a real phone with a test-mode Stripe key. **Open** until
   checked.
5. Offer answers (presented, closed) are kept per phone, as in Test 3, so a second phone
   mid-onboarding can see the paywall again. **Open**, accepted.
6. The App Review hide must not stay on a version after it is released: on such a version nobody
   is enrolled and no paywall shows at all. **Open** (release train).
7. Versions under App Review are excluded by `max_version`, not by the App Review hide: the rule is
   active only with `max_version.ios` set to the highest iOS version that is `READY_FOR_SALE`, and
   the value is raised when the next version reaches that state. Until it is raised the newly
   released version enrolls nobody. **Open** (launch owner, at every iOS release).

**Owner.** Goal: Conversion. Created 2026-12-21. Review by 2027-01-20.
