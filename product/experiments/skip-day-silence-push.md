# Pre-registration: a push on each of the first 3 silent days after an owner stops wearing Omi (`skip-day-silence-push`)

**Status: built, not enabled.** `SKIP_DAY_SILENCE_PUSH_MODE` is `dry_run` in prod (it keeps its
wearer index, logs and sends nothing; its only other write is its own de-dup key) and the Omi flag
store rule is absent (nobody enrolled). Asked for by Nik on 2026-12-13 for the wear goal (all-owners
hours worn per week from about 4.6 to 10): only 1,228 of 3,338 wearers on 2026-12-07..09 wore the
pendant on all three days, and after a day of 2 hours or more 22% do not wear it the next day.
Today a silent owner gets one push, only on a paid plan, after 24 to 72 hours of silence, at most once
per 7 days.

**Question.** Does a push on each of the first 3 silent days after an owner past their first week
stops wearing the pendant make the owner record again the next day, and on more days of the week?

**Audience.** Accounts on any plan, past the first-week rule's days (their first proven Omi-pendant
conversation, by that rule's own reading, ended more than 7 local days ago, so the two rules never
share an account-day), with a pendant conversation the phone app relayed that ended in the last 7
days. The pendant proof is the 24 h silent-device push's.

**Due moment, the same for both arms.** In the 10:00 hour of the account's stored time zone, on silent
days 1 to 3: silent day 1 is the first local day whose 10:00 hour comes 24 hours or more after the last
pendant conversation (any pendant row, proven or not) ended. A conversation from the phone's own
microphone, the desktop app or another device does not end the silence. Recording again starts a new
silence. Notifications on, a push token, the account not being deleted. At most one per local day, 3
per silence, 2000 per UTC day across both arms. Both arms take the same Redis claims in the same
order. The account and its newest conversation are read again right before the claims.

**Connected, no conversation: excluded from both arms.** About 28% of silent owners had the pendant
connected that day but got no conversation (parked or late audio, #28338 / #28339); they must not be
told to put it on. The server keeps no pairing or BLE record, so the rule reads the records audio
leaves when it reaches the server (`database.notifications.capture_since`): an offline upload that
arrived in the previous 24 hours or one since the last pendant conversation that is not completed
yet (upload ledger `users/{uid}/sync_content_ledger`: processing, held, partial), or a capture socket
opened in the previous 24 hours whose row was not kept (`users/{uid}/recording_sessions`). A socket
that kept its row already counts as a pendant conversation (the v3 recording row). Such an account
is no due moment in either arm and keeps today's pushes; the pass line counts it as
`connected_no_conversation`. What it misses: a pendant connected over BLE that sent no audio, audio
still on the phone, and neither record names the device, so a phone-microphone upload counts too
(about 1% of due accounts had a phone conversation in the window).

**Arms.** Halves by `sha1("skip-day-silence-push-arm.{uid}")`, independent of the rollout hash and of
the first-week arm.
- `control`: today's behaviour. Nothing new is sent; a paying owner keeps the 24 to 72 h
  silent-device push (once per 7 days), everyone else gets nothing.
- `test`: at each due moment one push, word for word the first-week push: title "Omi heard nothing
  yesterday", body "Put it on today. Tap to check it's connected.", opening the device page. It
  replaces the 24 to 72 h push: that push is held back on a day this pass serves the account and
  for 7 days after each push this rule sends. No push goes on a local day another silence push
  already went (it is still a due moment, so the arms stay comparable).

**Enrollment.** Omi flag store rule `skip-day-silence-push`, read only by the notifications job
(`backend/utils/other/skip_day_silence_push.py`). The rollout percentage is the share of accounts
enrolled; absent, inactive or 0% enrolls nobody.

**Unit and exposure.** One account. Exposure is `$feature_flag_called` with
`$feature_flag = skip-day-silence-push` and `$feature_flag_response` = the arm, sent by the server for
both arms at the due moment, before anything is sent to the phone, with `silent_day`, `due_index`,
`first_due`, `paid_plan` and `push_tokens`. If PostHog does not take the exposure, nothing is sent
for that due moment in either arm and it is counted in
`omi_skip_day_silence_push_exposure_not_accepted_total{arm}`.

**Events (server, distinct id = uid, each carries `$feature/skip-day-silence-push`).**
- `Skip Day Silence Day Recorded`, once per due moment, 24 hours or more after it:
  `recorded_within_24h` (a pendant conversation started within 24 hours after the due moment),
  `silent_day`, `due_index`, `first_due`.
- `Skip Day Recording Days`, once per exposed account, 7 days after its first due moment:
  `days_with_pendant_conversation` (of the 7 days from the first due moment), `rows_truncated`,
  `push_tokens_at_first_due`, `push_tokens`, `notifications_enabled`, `mobile_app_active_after_day_1`.

**Primary metric.** `recorded_within_24h` on each exposed account's first due moment (`first_due =
true`). Only the first due moment is comparable between the arms.

**Secondary.** Mean `days_with_pendant_conversation` per exposed account.

**Guardrails, read per arm from `Skip Day Recording Days`.**
- Uninstall: `mobile_app_active_after_day_1 = false` (the phone app made no API call from day 2 to
  the report; an uninstalled app calls nothing). Symmetric between the arms.
- Push tokens lost: `push_tokens < push_tokens_at_first_due`. Biased against `test`: a dead token is
  only found when a push is sent to it, and `test` gets more pushes. Read it as an upper bound.
- Notification opt-out at the OS level is not measurable on the server: the app does not report the
  permission and FCM accepts sends to a muted device. `notifications_enabled` is the in-app setting
  only. Opt-out has to be read from the app's own events.

**Size (prod read, 2026-12-13, read-only replay of UTC days 2026-12-06..12, 100% enrolled).**
- Eligible accounts (past week one, worn this week, time zone, notifications, token): 2,335 to 2,480
  a day.
- Due moments before the connected exclusion: 544 to 915 a UTC day (control 267 to 473, test 277 to
  442). The connected exclusion removes 25.8% of them (upload arrived 9.7%, upload unfinished 19.4%,
  capture socket 4.2%, overlapping), leaving 420 to 690 a day (control 203 to 349, test 212 to 341).
  The cap of 2000 a day only binds in an outage.
- Control accounts the 24 to 72 h push already reaches in the same silence: 81 to 146 a day (127 to
  220 control due moments a day are on a paid plan).
- Overlap with the first-week rule: none by construction; 1,680 silent-day moments in the week fell
  on first-week days and are left to that rule.
- First-due accounts after the exclusion: about 345 a arm on the first day (the stock of current
  silences), then about 82 a arm a day.

**Power.** A 5-point difference in the primary metric, two-sided alpha 0.05, power 0.8. The replay's
base rate after the exclusion is about 21% (control 19.3%, test 22.4% with no push in either; the
gap is noise at about 760 a arm): 1,091 a arm at 20%, about 11 days of enrolment. At the 28 to 33%
next-day wear the pendant health event shows: 1,328 to 1,434 a arm, 13 to 15 days. Half and half
stays: the arms cost the same, so equal halves need the fewest accounts.

**Decision rule.** Ship to everyone past week one if the primary metric is at least 5 points higher in
`test`, `days_with_pendant_conversation` is not lower and the uninstall guard is not worse. Nik
decides any ship.

**Safety stop.** Set the rule inactive if `mobile_app_active_after_day_1 = false` in `test` exceeds
`control` by more than 2 points.

**Before `on`.** The job's capture token `POSTHOG_EXPERIMENT_CAPTURE_TOKEN` admits this rule's two
outcome events next to the first-week ones, and both are on the PostHog keep-list
(`contracts/analytics/posthog.json`, applied with `scripts/posthog/apply.py`). Read the dry run's
pass lines first (`skip_day_silence_push pass mode=dry_run`, about 10 hours after the switch while
the index catches up), then set the mode to `on` and the rule active at the chosen percentage.

**Kill switch.** Set the rule inactive (`backend/scripts/omi_flags.py --project based-hardware
--database omi-flags set skip-day-silence-push --inactive --reason "<why>" --yes`) or set
`SKIP_DAY_SILENCE_PUSH_MODE` to `off` and redeploy the job. Nothing is sent from the next pass.

**Owner.** MUX / Nik. Created 2026-12-13. Review by 2027-02-13.
