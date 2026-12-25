# Pre-registration: a push on each of the first 3 silent days after an owner stops wearing Omi (`skip-day-silence-push`)

**Closed 2026-12-25 by Nik: successful, goes to everyone.** Numbers are in the [ended tests](README.md#ended-tests); the text below is the plan as registered.

**Status: mode on, nobody enrolled.** `SKIP_DAY_SILENCE_PUSH_MODE` is `on` in prod since
2026-12-21 (`dry_run` from 2026-12-13). Nobody is enrolled until the Omi flag store rule
`skip-day-silence-push` is set; until then nothing is sent. Dry run read 2026-12-21: 598, 740 and
967 due accounts on UTC days 2026-12-18, 19 and 20 (control 316, 396, 482; test 282, 344, 485), no
failed account, no ceiling cut; 3 of 285 passes ran out of their 60 seconds in the first tick of a
large 10:00 hour and the next tick read the accounts left. Asked for by Nik on 2026-12-13 for the wear goal (all-owners
hours worn per week from about 4.6 to 10): only 1,228 of 3,338 wearers on 2026-12-07..09 wore the
pendant on all three days, and after a day of 2 hours or more 22% do not wear it the next day.
Today a silent owner gets one push, only on a paid plan, after 24 to 72 hours of silence, at most once
per 7 days.

**Question.** Does a push on each of the first 3 silent days after an owner past their first weeks
stops wearing the pendant make the owner wear it again the next day, and on more days of the week?

**Audience.** Accounts on any plan, past the first-week rule's days (their first proven Omi-pendant
conversation, by that rule's own reading, ended more than 14 local days ago: the first-week rule's
week and the 14 days its day-14 outcome counts never share an account-day with this rule), with a
pendant conversation the phone app relayed that ended in the last 7 days. The pendant proof is the
24 h silent-device push's.

**Due moment, the same for both arms.** In the 10:00 hour of the account's stored time zone, on silent
days 1 to 3: silent day 1 is the first local day whose 10:00 hour comes 24 hours or more after the last
pendant conversation (any pendant row, proven or not) ended. A conversation from the phone's own
microphone, the desktop app or another device does not end the silence. Recording again starts a new
silence. Notifications on, a push token, the account not being deleted. At most one per local day, 3
per silence, 2000 per UTC day across both arms. Both arms take the same Redis claims in the same
order. The account and its newest conversation are read again right before the claims.

**Connected, no conversation: excluded from both arms.** About a quarter of silent owners had the
pendant connected but got no conversation (parked or late audio, #28338 / #28339); they must not be
told to put it on. The server keeps no pairing or BLE record, so the rule reads the records audio
leaves when it reaches the server (`database.notifications.capture_since`, newest first):
- an offline upload that arrived in the previous 24 hours and made no conversation: anything but a
  completed upload whose result created or extended one (upload ledger
  `users/{uid}/sync_content_ledger`, 20 rows). The upload that carried the last conversation does
  not count;
- an upload that arrived since the last pendant conversation ended and before the previous 24 hours
  and is still processing, held or partial (20 rows; a retryable, cancelled or completed one is not
  waiting on anything);
- a capture socket that had audio in the previous 24 hours (its lease is renewed on audio, so a
  resumed socket counts too) whose conversation row was not kept (`users/{uid}/recording_sessions`,
  5 sockets). A socket that kept its row is read by the silence check itself: a pendant's ends the
  silence, a desktop or phone-microphone one is no pendant capture.

A read that comes back full without a sign is no sign. Such an account is no due moment in either
arm and keeps today's pushes; the pass line counts it as `connected_no_conversation`, and the
refusal is kept for its local day so the hour's later ticks read nothing again. What it misses: a
pendant connected over BLE that sent no audio, audio still on the phone, a parked socket older than
the 5 newest; and the upload ledger does not name the device, so a phone-microphone upload counts too
(about 1% of due accounts had a phone conversation in the window).

**Arms.** Halves by `sha1("skip-day-silence-push-arm.{uid}")`, independent of the rollout hash and of
the first-week arm.
- `control`: today's behaviour. Nothing new is sent; a paying owner keeps the 24 to 72 h
  silent-device push (once per 7 days), everyone else gets nothing.
- `test`: at each due moment one push, word for word the first-week push: title "Omi heard nothing
  yesterday", body "Put it on today. Tap to check it's connected.", opening the device page. It
  replaces the 24 to 72 h push: that push is held back on a day this pass serves the account and
  for 7 days after each push this rule sends. "Serves" is read when the 24 to 72 h pass runs, just
  before this one in each tick: this rule's last pass read every account in its 10:00 hour less than
  20 minutes ago (its index caught up, no ceiling cut, nothing left for lack of time: the Redis
  heartbeat), the account's cached time zone is in its 10:00 hour and nothing above refuses it. A
  pass that cannot reach the account leaves the 24 to 72 h push alone. No push goes on a local day
  another silence push already went (it is still a due moment, so the arms stay comparable).

**Enrollment.** Omi flag store rule `skip-day-silence-push`, read only by the notifications job
(`backend/utils/other/skip_day_silence_push.py`). The rollout percentage is the share of accounts
enrolled; absent, inactive or 0% enrolls nobody.

**Unit and exposure.** One account. Exposure is `$feature_flag_called` with
`$feature_flag = skip-day-silence-push` and `$feature_flag_response` = the arm, sent by the server for
both arms at the due moment, before anything is sent to the phone, with `silent_day`, `due_index`,
`first_due`, `paid_plan` and `push_tokens`. If PostHog does not take the exposure, nothing is sent
for that due moment in either arm and it is counted in
`omi_skip_day_silence_push_exposure_not_accepted_total{arm}`.

**Events (server, distinct id = uid, each carries `$feature/skip-day-silence-push`).** Each is read
a day after its window closes, so rows that land late (an offline upload, up to a day after its
audio) count the same in both arms.
- `Skip Day Silence Day Recorded`, once per due moment, 48 hours after it, for the 24 hours after
  it: `visible_conversation_within_24h` (a pendant conversation the app shows started,
  `is_visible_conversation`), `recorded_within_24h` (any pendant row started, a hidden v3 recording
  row included), `rows_truncated` (the read stopped at 500 rows before it found a visible one),
  `silent_day`, `due_index`, `first_due`. The read stops at the first visible pendant conversation.
- `Skip Day Recording Days`, once per exposed account, 8 days after its first due moment, for the
  7 days from it: `days_with_pendant_conversation`, `rows_truncated`, `push_tokens_at_first_due`,
  `push_tokens`, `notifications_enabled`, `mobile_app_active_after_first_silence`.

**What "recorded" counts.** The silence check and `recorded_within_24h` read every conversation
document with no visibility filter (`get_newest_conversation`, `get_conversations_from` in
`backend/database/notifications.py`). Every capture socket writes its row when it opens; on a v3
account that is a hidden recording row (`recording = true`). So `recorded_within_24h` counts the
pendant connecting and streaming, not a conversation the owner sees. The primary metric is the
visible one.

**Primary metric.** `visible_conversation_within_24h` on each exposed account's first due moment
(`first_due = true`). Only the first due moment is comparable between the arms.

**Secondary.** `recorded_within_24h` on the first due moment; mean `days_with_pendant_conversation`
per exposed account.

**Guardrails, read per arm from `Skip Day Recording Days`.**
- Uninstall: `mobile_app_active_after_first_silence = false`: the phone app made no API call from
  24 hours after the last due moment the first silence could have had (first due moment plus 3 minus
  its silent day days) to the report. An uninstalled app calls nothing, and a tap on a push of
  either arm opens the app, so the window starts after the last push the silence could bring.
- Push tokens lost: `push_tokens < push_tokens_at_first_due`. Biased against `test`: a dead token is
  only found when a push is sent to it, and `test` gets more pushes. Read it as an upper bound.
- Notification opt-out at the OS level is not measurable on the server: the app does not report the
  permission and FCM accepts sends to a muted device. `notifications_enabled` is the in-app setting
  only. Opt-out has to be read from the app's own events.

**Size (prod read, 2026-12-13, read-only replay of UTC days 2026-12-06..12, 100% enrolled; the
exclusion and outcome reads are this branch's own `capture_since` and `iter_conversations_seen`).**
- Eligible accounts (past day 14, worn this week, time zone, notifications, token): 1,761 to 1,892
  a day.
- Due moments before the connected exclusion: 402 to 685 a UTC day (control 198 to 344, test 204 to
  341), 3,740 in the week. The exclusion removes 23.9% of them (by the first record found: upload
  arrived 8.9%, upload unfinished 13.4%, capture socket 1.5%), leaving 311 to 553 a day (control 152
  to 269, test 159 to 284). The replay reads each upload's status as it is now, so uploads unfinished
  then and finished since are missed: live, the exclusion will be somewhat larger. The cap of 2000 a
  day only binds in an outage.
- Control accounts the 24 to 72 h push already reaches in the same silence: 69 to 121 a day (103 to
  176 control due moments a day are on a paid plan).
- Overlap with the first-week rule: none by construction; 2,797 silent-day moments in the week fell
  on first-week days 1 to 14 and are left out.
- First-due accounts after the exclusion: about 275 a arm on the first day (the stock of current
  silences), then about 66 a arm a day (674 control, 659 test after 7 days).

**Power.** A 5-point difference, two-sided alpha 0.05, power 0.8, half and half (the arms cost the
same, so equal halves need the fewest accounts). Replay base rates on the first due moment after the
exclusion, no push in either arm, read 48 hours later (1 of 1,191 reads stopped at 500 rows):
- primary, `visible_conversation_within_24h`: 18.4% (control 19.1%, test 17.6%): 1,037 a arm, about
  13 days of enrolment, then 2 days for the last outcomes to be read;
- secondary, `recorded_within_24h`: 20.7% (control 21.1%, test 20.3%): 1,118 a arm, about 14 days;
- at the 28 to 33% next-day wear the pendant health event shows: 1,330 to 1,437 a arm, 17 to 19 days.

**Decision rule.** Ship to everyone past the first-week rule's days if the primary metric is at
least 5 points higher in `test`, `days_with_pendant_conversation` is not lower and the uninstall
guard is not worse. Nik decides any ship.

**Safety stop.** Set the rule inactive if `mobile_app_active_after_first_silence = false` in `test`
exceeds `control` by more than 2 points.

**Redis (`skip_day_silence_push:*`, `backend/database/skip_day_silence_push_claims.py`).** Written
in both modes: the wearer index (`wearers`, `cursor`), each indexed account's time zone (`tz:{uid}`,
24 h), the heartbeat of the last pass that read every account in its 10:00 hour (`heartbeat`, 20
min), each account's first pendant conversation end (`first:{uid}`, 30 days, 1 day for none), a
refusal that holds for the local day (`refused:{uid}:{date}`, 2 h) and the dry run's de-dup
(`dry_run:{uid}:{date}`, 2 h). Live only: the claims and outcome bookkeeping.

**Firestore reads (measured offline from the replay, tick by tick as the pass reads).** About 340k a
day in steady state: about 260k for the index scan (every pendant-source row once) and about 80k
for the accounts in their 10:00 hour (user documents, newest conversations, the 30-hour window
behind a newer non-pendant one, the capture reads, the time zones once a day). Once, when the
switch is first set: about 2.1M to build the index's 8 days and about 0.5M to fill the
first-pendant cache. Without that cache and the kept refusals the same day was about 1M.

**Before `on`.** The job's capture token `POSTHOG_EXPERIMENT_CAPTURE_TOKEN` admits this rule's two
outcome events next to the first-week ones, and both are on the PostHog keep-list
(`contracts/analytics/posthog.json`, applied with `scripts/posthog/apply.py`). Read the dry run's
pass lines first (`skip_day_silence_push pass mode=dry_run complete=True`, about 10 hours after the
switch while the index catches up; `complete=False` in the 10:00 hours means the 24 to 72 h push
keeps every account), then set the mode to `on` and the rule active at the chosen percentage.

**Kill switch.** Set the rule inactive (`backend/scripts/omi_flags.py --project based-hardware
--database omi-flags set skip-day-silence-push --inactive --reason "<why>" --yes`) or set
`SKIP_DAY_SILENCE_PUSH_MODE` to `off` and redeploy the job. Nothing is sent from the next pass.

**Copy without a deploy.** The rule's payload can replace the push's title, body, tap target and
daily cap and add text in other languages (`backend/docs/runbooks/wear-sequences.md`). The send
hour, the days and the split are the design above and stay in code. A payload that does not read
is refused whole: the push keeps the text above and the job counts a `feature_flags` fallback.
Changing the text mid-test changes the treatment; note the date in the readout.

**Owner.** MUX / Nik. Created 2026-12-13. Review by 2027-02-13.
