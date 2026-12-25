# Pre-registration: a push on every silent day of an owner's first week (`first-week-daily-silence-push`)

**Closed 2026-12-25 by Nik: unsuccessful, rule off.** Numbers are in the [ended tests](README.md#ended-tests); the text below is the plan as registered.

**Status: mode on, nobody enrolled.** `FIRST_WEEK_SILENCE_PUSH_MODE` is `on` in prod since
2026-12-14. Nobody is enrolled until the Omi flag store rule `first-week-daily-silence-push` is set,
which waits for Nik's go on the 50/50 split; until then nothing is sent. Dry run read 2026-12-13: 289
distinct due accounts that day, 147 control and 142 test. Asked for by Nik on 2026-12-12: today a silent owner gets one push, after 24 to 72 hours of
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
the server without a conversation had the pendant connected and must not be told to put it on
(`database.notifications.capture_since`, the same read as `skip-day-silence-push`, newest first): an
offline upload that arrived in the previous 24 hours and made no conversation (the upload that
carried the newest conversation does not count), an upload since the newest conversation ended
and before the previous 24 hours that is still processing, held or partial, or a capture socket
that had audio in the previous 24 hours (opened or resumed) whose conversation row was not kept. A
read that comes back full without a sign is no sign. Such an account is no due moment in either
arm and keeps the 24 to 72 h push as today; the pass line counts it as `connected_no_conversation`.
It misses a pendant connected over BLE that sent no audio and audio still on the phone, and neither
record names the device.

**Arms.** Halves by `sha1("first-week-daily-silence-push-arm.{uid}")`, independent of the rollout
hash, so a rollout change never moves an account (the mechanism of `yearly-switch-price-test`).
- `control`: nothing new is sent. The 24 to 72 h silent-device push applies as today (paying
  owners, once per 7 days).
- `test`: at each due moment one push, title "Omi heard nothing yesterday", body "Put it on today.
  Tap to check it's connected.", opening the device page. The 24 to 72 h push is held back only on a
  day the pass will serve the account (it can run, the day's cap has room, the account is in its
  sign-in window, on day 1 to 7 and under its 6), and for 7 days after each push this rule sends, so a
  test-arm account never gets a 24 to 72 h push within 7 days of its last daily push (day 8 included).
  When another wear push (a trial lesson, a reactivation step, the 24 to 72 h push) went to the
  account in the last 20 hours, the due moment is taken and exposed as usual and nothing is sent
  (`silence_push_today`): those rules can send in an hour before this one's 10:00.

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

**Events (server, distinct id = uid, each carries `$feature/first-week-daily-silence-push`).** Each
is read a day after its window closes, so rows that land late (an offline upload, up to a day after
its audio) count the same in both arms.
- `First Week Silence Day Recorded`, once per due moment, 48 hours after it, for the 24 hours after
  it: `visible_conversation_within_24h` (a conversation the app shows started,
  `is_visible_conversation`), `recorded_within_24h` (any conversation row started, a hidden v3
  recording row included), `rows_truncated` (the read stopped at 500 rows before it found a visible
  one), `day`, `due_index`, `first_due`. The read stops at the first visible conversation.
- `First Week Recording Days`, once per exposed account from local day 16: `days_with_conversation`
  (days 1 to 14 with a conversation started), `rows_truncated`.

Both are reported for every exposed account, from a Redis index of them, whenever its first week was
(also after its sign-in window has passed).

**What "recorded" counts.** The silence check and `recorded_within_24h` read every conversation
document with no visibility filter (`get_newest_conversation`, `get_conversations_from` in
`backend/database/notifications.py`). Every capture socket writes its row when it opens; on a v3
account that is a hidden recording row (`recording = true`). So `recorded_within_24h` counts the
pendant connecting and streaming, not a conversation the owner sees.

**Primary metric (2026-12-13).** `visible_conversation_within_24h` on each exposed account's first
due moment: the share of `First Week Silence Day Recorded` events with `first_due = true` where
`visible_conversation_within_24h = true`. Only the first due moment is comparable between the arms:
whether an account has a second one depends on whether it recorded after the first, which is what
the test arm's push changes.

**Secondary.** `recorded_within_24h` on the first due moment (the metric first registered here);
mean `days_with_conversation` per exposed account (`First Week Recording Days`). Descriptive only:
both 24-hour metrics over all due moments, by `due_index`.

**PostHog.** Experiment 711648 is the results view. Its own flag stays at 0% and is never
evaluated: the server assigns the arm and sends the exposure itself. Its primary metric was set up
on `recorded_within_24h` (filter `first_due = true`) and is switched to
`visible_conversation_within_24h` before `on`, with `recorded_within_24h` and `First Week
Recording Days` as secondaries.

**Guardrails.** By arm, read from the account store: accounts that turned notifications off and
accounts left with no push token two weeks after their first due moment; paid conversions and
cancellations.

**Size (prod read, 2026-12-12, read-only).** Of 7,615 accounts that signed in within 28 days, 3,912
have a proven pendant conversation and a time zone. Replaying the rule over the last seven days gave
337 to 597 due moments per UTC day across both arms (365 on 2026-12-12), from 1,080 accounts with
at least one. That replay has no 6-per-account cap, token or deletion check, so it is an upper
estimate. At 100% that is about 540 accounts per arm per week, each with one first due moment; two
weeks give about 1,000 per arm, enough to see a difference of about 6 points in the primary metric.

**Power (prod replay of UTC days 2026-12-06..12, read-only, 2026-12-13, with the exclusion and
outcome reads of `skip-day-silence-push`'s branch).** The connected exclusion removes 13.5% of the
2,539 due moments (by the first record found: upload arrived 3.2%, upload unfinished 9.5%, capture
socket 0.8%; statuses are read as they are now, so live it will be somewhat larger). About 225
accounts a arm have their first due moment on the first day (the stock of owners already in their
first week), then about 33 a arm a day (409 a arm after 7 days); the 540 a arm a week above counted
that stock as weekly flow. Base rates on the first due moment, no push in either arm: primary
`visible_conversation_within_24h` 12.0% (control 11.4%, test 12.6%), secondary `recorded_within_24h`
13.1% (control 12.8%, test 13.4%). A 5-point difference at two-sided alpha 0.05 and power 0.8 needs
778 a arm on the primary, about 19 days of enrolment, then 2 days for the last outcomes to be read
(826 a arm and about 20 days on the secondary). At a 28 to 33% base it needs 1,330 to 1,437 a arm,
35 to 39 days. Half and half stays.

**Decision rule.** Ship the daily push to every new owner if the primary metric is at least 5 points
higher in `test` and `days_with_conversation` is not lower. Nik decides any ship.

**Safety stop and pause.** Each of these sets the rule inactive within the hour, and CoS is told.
- **Stop (ends the test):**
  - an account gets two sends on one local day, or more than 6 in total;
  - a send goes out outside 08:00-22:00 local time;
  - `test` makes more than 300 sends in one UTC day.
- **Pause (CoS gets the numbers and decides whether it resumes):**
  - notification opt-outs or push token losses in `test` reach `control` + 5 accounts while either arm
    has fewer than 100 exposed, and after that run more than 2 points above `control`. With about 100
    per arm, chance alone moves that gap by about 3 points;
  - any Support complaint.

**Before `on`.** The prod Secret Manager `POSTHOG_PROJECT_API_KEY` holds `disabled` (it keeps flag
rollouts dark), so the notifications job records these events with its own capture token,
`POSTHOG_EXPERIMENT_CAPTURE_TOKEN` (the public project token), which admits the three events above
and nothing else; the job's other product events stay off. The job also gets the flag store binding
(`OMI_FLAGS_FIRESTORE_PROJECT`, `OMI_FLAGS_FIRESTORE_DATABASE`). Both are in
`backend/deploy/runtime_env/prod.overlay.yaml`, with the mode `on`. Then the rule is set active at
the chosen percentage.

**Kill switch.** Set the rule inactive (`backend/scripts/omi_flags.py --project based-hardware
--database omi-flags set first-week-daily-silence-push --inactive --reason "<why>" --yes`) or set
`FIRST_WEEK_SILENCE_PUSH_MODE` to `off` and redeploy the job. Nothing is sent from the next pass.

**Copy without a deploy.** The rule's payload can replace the push's title, body, tap target and
daily cap and add text in other languages (`backend/docs/runbooks/wear-sequences.md`). The send
hour, the days and the split are the design above and stay in code. A payload that does not read
is refused whole: the push keeps the text above and the job counts a `feature_flags` fallback.
Changing the text mid-test changes the treatment; note the date in the readout.

**Owner.** MUX / Nik. Created 2026-12-12. Review by 2027-02-12.
