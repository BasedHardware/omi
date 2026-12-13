# Pre-registration: a push on every silent day of an owner's first week (`first-week-daily-silence-push`)

**Status: built, not enabled.** `FIRST_WEEK_SILENCE_PUSH_MODE` is `dry_run` in prod (logs, writes and
sends nothing) and the Omi flag store rule is absent (nobody enrolled). Asked for by Nik on
2026-12-12: today a silent owner gets one push, after 24 to 72 hours of silence, at most once per 7
days, and nothing after; in the first week he wants a push on every day we received no conversation,
to build the habit, run as an experiment in PostHog.

**Question.** Does a push on every silent day of a new owner's first week make the owner record
again, the next day and over the first two weeks?

**Audience.** Accounts that first signed in to the app within 28 days, on any plan, whose first
proven Omi-pendant conversation ended 1 to 7 local days ago. The pendant proof is the 24 h
silent-device push's: a pendant's source, relayed by the phone app as a pendant's (on the
conversation, or on every recording the server cut it from).

**Due moment, the same for both arms.** In the 10:00 hour of the account's stored time zone, on
days 1 to 7 after the local day the first pendant conversation ended, when no conversation of the
account ended in the previous 24 hours, notifications are on, the account has a push token and is
not being deleted. At most one per local day, 6 per account, 2000 per UTC day across both arms.
No stored time zone, no due moment. Both arms take the same Redis claims in the same order.

**Arms.** Halves by `sha1("first-week-daily-silence-push-arm.{uid}")`, independent of the rollout
hash, so a rollout change never moves an account (the mechanism of `yearly-switch-price-test`).
- `control`: nothing new is sent. The 24 to 72 h silent-device push applies as today (paying
  owners, once per 7 days).
- `test`: at each due moment one push, title "Omi heard nothing yesterday", body "Put it on today.
  Tap to check it's connected.", opening the device page. During its first week a test-arm account
  never also gets the 24 to 72 h push.

**Enrollment.** Omi flag store rule `first-week-daily-silence-push`, read only by the notifications
job (`backend/utils/other/first_week_silence_push.py`). The rollout percentage is the share of new
owners enrolled; absent, inactive or 0% enrolls nobody.

**Unit and exposure.** One account. Exposure is `$feature_flag_called` with
`$feature_flag = first-week-daily-silence-push` and `$feature_flag_response` = the arm, sent by the
server for both arms at the due moment, before anything is sent to the phone. The app is not
involved: a control account may never open the app again, so no app event could record it.

**Events (server, distinct id = uid, each carries `$feature/first-week-daily-silence-push`).**
- `First Week Silence Day Recorded`, once per due moment, 24 hours or more after it:
  `recorded_within_24h` (a conversation started within 24 hours after the due moment), `day`.
- `First Week Recording Days`, once per exposed account from day 15: `days_with_conversation`
  (days 1 to 14 with a conversation started), `rows_truncated`.

**Primary metric.** Share of exposed accounts with at least one `First Week Silence Day Recorded`
where `recorded_within_24h = true`.

**Secondary.** Mean `days_with_conversation` per exposed account (`First Week Recording Days`).

**Guardrails.** By arm, read from the account store: accounts that turned notifications off and
accounts left with no push token two weeks after their first due moment; paid conversions and
cancellations.

**Size (prod read, 2026-12-12, read-only).** Of 7,615 accounts that signed in within 28 days, 3,912
have a proven pendant conversation and a time zone. Replaying the rule over the last seven days gave
337 to 597 due moments per UTC day across both arms (365 on 2026-12-12), from 1,080 accounts with
at least one. That replay has no 6-per-account cap, token or deletion check, so it is an upper
estimate. At 100% that is about 540 accounts per arm per week; two weeks give about 1,000 per arm,
enough to see a difference of about 6 points in the primary metric.

**Decision rule.** Ship the daily push to every new owner if the primary metric is at least 5 points
higher in `test` and `days_with_conversation` is not lower. Nik decides any ship.

**Safety stop.** Set the rule inactive if notification opt-outs or push token invalidations in
`test` exceed `control` by more than 2 points.

**Before `on`.** The notifications job has no PostHog capture key and no flag store binding today:
`on` refuses to run without the key, and enrolls nobody without the binding. Both go on the job in
`backend/deploy/runtime_env/prod.overlay.yaml` in the switch-on change (`POSTHOG_PROJECT_API_KEY`
secret; `OMI_FLAGS_FIRESTORE_PROJECT`, `OMI_FLAGS_FIRESTORE_DATABASE`). The PostHog experiment is
created with this key, arms `control` and `test` at 50/50, and the two metrics above.

**Kill switch.** Set the rule inactive (`backend/scripts/omi_flags.py --project based-hardware
--database omi-flags set first-week-daily-silence-push --inactive --reason "<why>" --yes`) or set
`FIRST_WEEK_SILENCE_PUSH_MODE` to `off` and redeploy the job. Nothing is sent from the next pass.

**Owner.** MUX / Nik. Created 2026-12-12. Review by 2027-02-12.
