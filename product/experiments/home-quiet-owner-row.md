# Quiet-Omi Home row for every owner and pendant wear time

**Closed as successful on 2026-12-25 by Nik's decision** and shipped to every enrolled eligible owner.
From the build or patch that carries this change there is no control arm and the app records no
exposure. The Omi rule stays at 100% and is the row's kill switch. Older builds keep the split below
until they update. No readout was made at close, because the 14-day window had not passed. The rest of
this page is the test as it ran.

Home's quiet row ("No recordings in 5 days", "Check your Omi.", a chevron, tap opens the device
page; `QuietPayerRow`) shows today only to paying monthly readers. This test shows the same row to
half of every other owner in the same situation. No new card, copy, dismiss control, push or email.

`mobile-home-quiet-owner-row-v2` splits each account 50/50 using the first byte of SHA-256 over
`mobile-home-quiet-owner-row-v2.arm.v1.<uid>` (below 128 is `control`) after the Omi store admits the
account. PostHog records results under the same key with its assignment flag at 0%.

**Why v2.** The first build of this test (key `mobile-home-quiet-owner-row`, already in the store
pipeline with 1.0.610) showed the row to owners whose Omi did record but whose recordings were held
on the server, for example a free owner over the allowance with the pendant disconnected at app open.
The row now also hides for server-held or deferred audio and for a pendant connected in the last 5
days, and reads the new key. The old key is retired and was never enabled; it stays off for good (no
Omi flag store rule, no PostHog rollout), so older builds never show the unguarded row to owners.

| Account | In the test | Home |
|---|---|---|
| Paying monthly: a Stripe subscription the yearly-switch answer calls a paid monthly price | no, no exposure | today's row, unchanged |
| Every other owner whose plan is read: the free plan, or a Stripe subscription that is yearly, in a trial or discounted | yes | `test` the same row, `control` nothing (today) |
| A paid plan whose interval the app cannot read (billed by Google Play, set to cancel, not active, subscription screens hidden), an unread or failed plan read, a payment issue | no | nothing (today) |

**Eligible opportunity.** All of today's non-plan conditions hold: no payment issue; an Omi pendant
is paired (a remembered pairing counts) and is neither connected nor connecting; the app has not seen
the pendant connect in the last 5 days (the pendant connection time it already stores, recorded for
the consumer pendant); the conversation list has loaded, unfiltered and without failing, and its
newest conversation is older than 5 days; the subscription read shows no audio held or deferred on
the server (held audio, processing backlog held audio or deferred conversations, cloud-held audio);
nothing is being recorded or on its way to a conversation (capture, processing, held recordings,
pendant audio waiting to sync, a live v3 window). In addition the plan is read and is not a paid
monthly price, the account is signed in, the rule is on, and the Home tab is selected with the app
in the foreground. The rule is read at that moment with a 5-second limit. An on answer holds for
the app session; an off, failed or late answer shows nothing and is read again at the next
opportunity (entering Home or returning to the app).

**Exposure.** Both arms emit `$feature_flag_called` (`$feature_flag` =
`mobile-home-quiet-owner-row-v2`, response `control` or `test`) once per app session at the
opportunity. The test arm draws the existing row; control draws nothing. The row leaves by itself
when a conversation arrives or the Omi connects. `Subscription Quiet Row Shown` and `Tapped` carry
`owner_audience=1` for an owner in the test arm; the property is absent for a paying monthly reader
and on older builds, which show the row only to them. The event registry admits only optional
integer additions to released events, so `owner_audience=1` stands for audience `owner` and its
absence for `payer`.

**Other Home prompts.** The quiet row is the fallback of the Home discovery cards
([record](home-discovery-prompts.md)), which shipped to every eligible account on 2026-12-21: a card
takes the slot on its day and ineligible slots fall through to this row. The cards do not read this
key, so a card pre-empts both arms of this test equally and the test stays balanced. Earlier Home
prompts and the yearly-switch row decide before either arm. Server pushes do not read this key.

**Primary metric:** mean pendant-connected hours per exposed account over the 14 days after
exposure, including accounts with zero hours. Use `Mobile Device Health Daily` and sum
`connected_hours` per account, deduplicated by account and reported day.
[The readout](../../contracts/analytics/consumers/home-quiet-owner-wear.hogql) measures the 14
complete days after exposure and reports observed zeroes separately from accounts that never report.
Wait two days for telemetry after the window. Check coverage, arm counts and sample ratio first.

**Secondary metric:** reconnects after exposure: the share of exposed accounts with any connected
hour in the 7 days after exposure (same readout).

**Guards:** conversations per exposed account over the same 14 days do not fall in the test arm
(count them from each account's server conversation list; PostHog keeps a 2% sample of
`Memory Created`), and Home crash-free sessions do not fall on builds carrying the test
(Crashlytics against the previous build, with no new crash in `quiet_payer_row.dart`).
Taps by audience come from `subscription-quiet-row-by-audience.sql` and are descriptive only.

**Why this audience:** of about 5,700 owners whose app sent a health report Dec 7-11, 1,713 wore
the pendant 0 hours; 901 of those wore it in Oct-Nov.

**Production hold:** the production rule stays off until Nik confirms the 50/50 split for this
test (Chief of staff for Nik, 2026-12-13). Development, QA-only rules and readout preparation
continue.

**Release:** verify on a device with a QA-only Omi rule (debug builds can force the test arm with
`--dart-define=OMI_HOME_QUIET_OWNER_ROW=1`). Start the PostHog readout and enable the Omi rule at
100% enrollment on a qualifying public build. Disable the rule to stop enrollment; an on answer
already read holds until the app restarts.
