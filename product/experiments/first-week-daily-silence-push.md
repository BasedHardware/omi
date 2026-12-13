# Pre-registration: a push on every silent day of an owner's first week (`first-week-daily-silence-push`)

**Status: built, not enabled.** `FIRST_WEEK_SILENCE_PUSH_MODE` is `dry_run` in prod (logs and sends
nothing; its only write is its own de-dup key) and the Omi flag store rule is absent (nobody
enrolled). Asked for by Nik on 2026-12-12: today a silent owner gets one push, after 24 to 72 hours of
silence, at most once per 7 days, and nothing after; in the first week he wants a push on every day we
received no conversation, to build the habit, run as an experiment in PostHog.

**Question.** Does a push on every silent day of a new owner's first week make the owner record
again, the next day and over the first two weeks?

**Audience.** Accounts whose first app sign-in was at most 28 local days before the day, on any plan,
whose first proven Omi-pendant conversation ended 1 to 7 local days ago. The pendant proof is the 24 h
silent-device push's: a pendant's source, relayed by the phone app as a pendant's (on the
conversation, or on every recording the server cut it from).

**Due moment, the same for both arms.** In the 10:00 hour of the account's stored time zone, on
days 1 to 7 after the local day the first pendant conversation ended, when no conversation of the
account ended in the previous 24 hours, notifications are on, the account has a push token and is
not being deleted. At most one per local day, 6 per account, 2000 per UTC day across both arms.
No stored time zone, no due moment. Both arms take the same Redis claims in the same order. The
account and its newest conversation are read again right before the claims.

**Connected, no conversation: excluded from both arms (2026-12-13).** An owner whose audio reached
the server without a conversation had the pendant connected and must not be told to put it on:
an offline upload that arrived in the previous 24 hours or one since the newest conversation that
is not completed yet (upload ledger), or a capture socket opened in the previous 24 hours whose row
was not kept (`database.notifications.capture_since`, the same read as `skip-day-silence-push`). Such
an account is no due moment in either arm and keeps the 24 to 72 h push as today; the pass line
counts it as `connected_no_conversation`. It misses a pendant connected over BLE that sent no audio
and audio still on the phone, and neither record names the device.

**Arms.** Halves by `sha1("first-week-daily-silence-push-arm.{uid}")`, independent of the rollout
hash, so a rollout change never moves an account (the mechanism of `yearly-switch-price-test`).
- `control`: nothing new is sent. The 24 to 72 h silent-device push applies as today (paying
  owners, once per 7 days).
- `test`: at each due moment one push, title "Omi heard nothing yesterday", body "Put it on today.
  Tap to check it's connected.", opening the device page. The 24 to 72 h push is held back only on a
  day the pass will serve the account (it can run, the day's cap has room, the account is in its
  sign-in window, on day 1 to 7 and under its 6), and for 7 days after each push this rule sends, so a
  test-arm account never gets a 24 to 72 h push within 7 days of its last daily push (day 8 included).

**Enrollment.** Omi flag store rule `first-week-daily-silence-push`, read only by the notifications
job (`backend/utils/other/first_week_silence_push.py`). The rollout percentage is the share of new
owners enrolled; absent, inactive or 0% enrolls nobody.

**Unit and exposure.** One account. Exposure is `$feature_flag_called` with
`$feature_flag = first-week-daily-silence-push` and `$feature_flag_response` = the arm, sent by the
server for both arms at the due moment, before anything is sent to the phone, with `day`,
`due_index` (1 for the account's first exposure PostHog took, then 2, 3, ...) and `first_due`
(`due_index = 1`). The send waits for PostHog's answer: if PostHog does not take the exposure,
nothing is sent for that due moment in either arm, no outcome is owed, and it is counted in
`omi_first_week_silence_push_exposure_not_accepted_total{arm}`. The app is not involved: a control
account may never open the app again, so no app event could record it.

**Events (server, distinct id = uid, each carries `$feature/first-week-daily-silence-push`).**
- `First Week Silence Day Recorded`, once per due moment, 24 hours or more after it:
  `recorded_within_24h` (a conversation started within 24 hours after the due moment), `day`,
  `due_index`, `first_due`.
- `First Week Recording Days`, once per exposed account from local day 15: `days_with_conversation`
  (days 1 to 14 with a conversation started), `rows_truncated`.

Both are reported for every exposed account, from a Redis index of them, whenever its first week was
(also after its sign-in window has passed).

**Primary metric.** `recorded_within_24h` on each exposed account's first due moment: the share of
`First Week Silence Day Recorded` events with `first_due = true` where `recorded_within_24h = true`.
Only the first due moment is comparable between the arms: whether an account has a second one depends
on whether it recorded after the first, which is what the test arm's push changes.

**Secondary.** Mean `days_with_conversation` per exposed account (`First Week Recording Days`).
Descriptive only: `recorded_within_24h` over all due moments, by `due_index`.

**PostHog.** Experiment 711648 is the results view. Its primary metric is the one above (filter
`first_due = true`), its secondary `First Week Recording Days`. Its own flag stays at 0% and is never
evaluated: the server assigns the arm and sends the exposure itself.

**Guardrails.** By arm, read from the account store: accounts that turned notifications off and
accounts left with no push token two weeks after their first due moment; paid conversions and
cancellations.

**Size (prod read, 2026-12-12, read-only).** Of 7,615 accounts that signed in within 28 days, 3,912
have a proven pendant conversation and a time zone. Replaying the rule over the last seven days gave
337 to 597 due moments per UTC day across both arms (365 on 2026-12-12), from 1,080 accounts with
at least one. That replay has no 6-per-account cap, token or deletion check, so it is an upper
estimate. At 100% that is about 540 accounts per arm per week, each with one first due moment; two
weeks give about 1,000 per arm, enough to see a difference of about 6 points in the primary metric.

**Power (prod replay of UTC days 2026-12-06..12, read-only, 2026-12-13).** With the connected
exclusion (15.7% of due moments), about 215 accounts a arm have their first due moment on the first
day (the stock of owners already in their first week), then about 31 a arm a day; the 540 a arm a
week above counted that stock as weekly flow. The primary metric's base rate is about 12.5% (control
12.4%, test 12.7%, no push in either). A 5-point difference at two-sided alpha 0.05 and power 0.8
needs about 800 a arm: about 20 days of enrolment. At a 28 to 33% base it needs 1,328 to 1,434 a arm,
37 to 41 days. Half and half stays.

**Decision rule.** Ship the daily push to every new owner if the primary metric is at least 5 points
higher in `test` and `days_with_conversation` is not lower. Nik decides any ship.

**Safety stop.** Set the rule inactive if notification opt-outs or push token invalidations in
`test` exceed `control` by more than 2 points.

**Before `on`.** The prod Secret Manager `POSTHOG_PROJECT_API_KEY` holds `disabled` (it keeps flag
rollouts dark), so the notifications job records these events with its own capture token,
`POSTHOG_EXPERIMENT_CAPTURE_TOKEN` (the public project token), which admits the three events above
and nothing else; the job's other product events stay off. The job also gets the flag store binding
(`OMI_FLAGS_FIRESTORE_PROJECT`, `OMI_FLAGS_FIRESTORE_DATABASE`). Both are in
`backend/deploy/runtime_env/prod.overlay.yaml` with the mode kept at `dry_run`; `on` is a one-line
change after the dry run is read. Then the rule is set active at the chosen percentage.

**Kill switch.** Set the rule inactive (`backend/scripts/omi_flags.py --project based-hardware
--database omi-flags set first-week-daily-silence-push --inactive --reason "<why>" --yes`) or set
`FIRST_WEEK_SILENCE_PUSH_MODE` to `off` and redeploy the job. Nothing is sent from the next pass.

**Owner.** MUX / Nik. Created 2026-12-12. Review by 2027-02-12.
