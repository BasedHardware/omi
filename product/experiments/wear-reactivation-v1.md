# Wear reactivation sequence (`wear-reactivation-v1`)

**Closed 2026-12-25 by Nik: unsuccessful, rule off.** Numbers are in the [ended tests](README.md#ended-tests); the text below is the plan as registered.

Nik asked for this on 2026-12-17: everyone who stops wearing the pendant gets a separate sequence
of pushes and emails about what is new, Omi for Mac and integrations, always on, until most of
them wear it again. This file covers the push half. Omi Support owns the emails and uses the same
arm rule, so the holdout gets neither channel.

Code: `backend/utils/other/wear_reactivation.py`, run by the notifications job every 15 minutes
after the other wear passes.

## Who

Every account with proven pendant history, on any plan, whose newest pendant recording ended 72
hours ago or more: the owners who had already stopped at launch (about 21,000 by a 1,500-account
sample on 2026-12-17) and everyone who stops later.

Proven means a conversation of a pendant source (`omi`, `friend`) that the phone app relayed and
named its platform on, or one cut from a recording it relayed. A client that names no source is
tagged `omi` by default, so the source alone proves nothing. The phone app has named its platform
since 2026-06-25: an owner whose last recording is older than that cannot be told from a
phone-microphone user and is left out.

Owners from before that date come from the owner list Omi Support keeps (every account that ever
sent a pendant device event to PostHog, about 30,000 on 2026-12-17): at launch a one-off run put
them into the index, about 12,100 with an older pendant conversation and about 2,300 with none,
whose silence is counted from their last device event. An indexed owner stays one, with or without
a pendant conversation.

The server keeps no pairing record, so a sweep walks `users` in key order, a slice per pass, reads
each account's 5 newest pendant rows and keeps owners in a Redis index (`wear_reactivation:*`).
The first sweep takes 8 to 15 hours; later ones take about a day and find new owners and new
recordings. A pass has 100 seconds: 40 for the sweep, or 10 when more than 300 owners wait for a
step.

## Steps

Counted from the end of the owner's newest pendant recording. Each goes out between 10:00 and
13:59 in the owner's stored time zone, at 10:00 unless that hour's passes had no time for it. A
pass that runs out of time takes first the owners whose send hours end soonest; the rest are still
waiting at the next pass, 15 minutes later.

| Step | When | `step_id` | Title | Body | Opens |
|---|---|---|---|---|---|
| 1 | 72 hours silent | `whats_new` | What's new in Omi | Omi now keeps recording through reconnects, and recordings upload on their own. Put it on today. | Home |
| 2 | 4 days after step 1 | `omi_for_mac` | Omi for Mac | Omi also runs on your Mac and records your calls there. Get it at macos.omi.me with the same account. | Settings |
| 3 | 7 days after step 2 | `connect_ai` | Use Omi in ChatGPT and Claude | Connect them in Settings. They can then answer from your Omi conversations and memories. | Settings |
| 4 on | every 14 days | rotation | | | |

The rotation, in order, then round again:

| `step_id` | Title | Body | Opens |
|---|---|---|---|
| `meeting` | Wear Omi to your next meeting | Omi writes the summary and picks out the tasks. You can read them right after. | Home |
| `daily_recap` | A recap of your day | Wear Omi today. In the evening it sends you a recap of what you talked about. | Home |
| `whats_new` | as step 1 | | |
| `ask_about_today` | Ask Omi about your day | Wear Omi today, then open chat tonight and ask what you talked about. | Chat |
| `tasks` | Let Omi keep your tasks | Wear Omi today. It picks out the tasks you mention and lists them in Tasks. | Tasks |
| `omi_for_mac` | as step 2 | | |
| `memories` | Omi remembers for you | Wear Omi today. It saves the facts you mention, and you can read them in Memories. | Memories |
| `search` | Find anything you said | Wear Omi today. Later, search a name or a topic and Omi shows the conversation. | Search |
| `connect_ai` | as step 3 | | |

No step carries anything the owner said, a price, a plan or an offer. The claims are the shipped
product's: recording through reconnects and automatic upload (release notes 1.0.568 and 1.0.603),
Omi for Mac at macos.omi.me with the same account, Connect AI in Settings, the evening recap.

A new pendant recording ends the sequence. A later silence starts at step 1 again. There is no
last step.

## Not sent

A step is not taken, and is looked at again later, when:

- notifications are off or there is no push token (looked at again in 7 days);
- the account has no time zone (the next day);
- another wear push went in the last 20 hours: the trial lesson, the 24 to 72 hour silent-device
  push, the first-week push or the skip-day push (the next day). This pass runs after those, so on
  a day one of them serves the owner it wins;
- the first-week experiment enrolls the owner and they are in its 15 days (the next day);
- audio reached the server in the last 24 hours without making a conversation: the pendant is
  connected, so the owner is not told to put it on (the next day);
- the account is gone or being deleted (it leaves the index).

A step holds back the 24 to 72 hour silent-device push for 7 days, as the other wear pushes do.

## Arms

`control` when `int(sha256("wear-reactivation-v1:" + uid), 16) % 100 < 10`, else `test`. Control
gets no push. Both arms take the same steps on the same days and the same claims, so `step` means
the same in both.

## Switch and limits

The Omi rule `wear-reactivation-v1` in the flag store:

| Rule | Effect |
|---|---|
| absent or inactive | off: nothing is read |
| active, variant other than `on` | dry run: the sweep and the counts; no claim, no exposure, no push |
| active, variant `on` | the sequence runs |

Payload `{"daily_cap": N}` sets the steps per UTC day, both arms together: 3,000 without a
payload, at most 30,000. About nine in ten steps are pushes.

The same payload can replace everything in the Steps section without a deploy: the steps and the
rotation (id, title, body, tap target, text in other languages), the silence before step 1, the
wait before each later step, the days between rotation steps and the send hours. What is written
above is the built-in value of each, used for any field the payload leaves out. A payload that does
not read is refused whole: the pass logs `wear_reactivation payload_refused`, counts a
`feature_flags` fallback and runs on the built-in values and the cap of 3,000. The ids an owner was
sent are stored, so an edited list never sends a numbered step twice. Fields, limits, commands and
what an edit does to owners already waiting:
[`backend/docs/runbooks/wear-sequences.md`](../../backend/docs/runbooks/wear-sequences.md).

One step per owner per local day. While more owners wait for step 1 than the day has room for (the
launch), each is let in that day by a draw with the same odds in every time zone, and the rest wait
for their next 10:00. Owners already in the sequence are not drawn: they keep their days.

Launch: dry run for a day of passes, then on at 3,000 a day, then towards 10,000 a day while FCM
errors and lost push tokens stay flat.

The first steps went out from the Studio on 2026-12-17 and 18, before the server took over, so
about 18,000 owners fall due for step 2 on the same UTC day (2026-12-22), about 3,600 of them in
one time zone's morning. That is why the ceiling is above 10,000 and a step has four hours to go
out in.

## Events

Server, distinct id = uid. All three carry `channel` = `push`; the email sequence reports under the
same key with `channel` = `email`.

- `$feature_flag_called`, once per owner, both arms, at their first step and before anything is
  sent: `$feature_flag`, `$feature_flag_response`, `$feature/wear-reactivation-v1`, `step`,
  `silent_days`, `push_tokens`. No exposure, no push.
- `Wear Reactivation Push Result`, once per step taken, both arms: `$feature/wear-reactivation-v1`,
  `experiment`, `arm`, `step` (1, 2, 3, ...), `step_id`, `outcome` (`sent`, `not_delivered`,
  `control_held`, `past_cutoff`), `accepted` (FCM took it for at least one device, which is not a
  screen impression), `silent_days`.
- `Wear Reactivation Recorded`, when an owner who took a step records with the pendant again, both
  arms, timed at the end of that recording: `$feature/wear-reactivation-v1`, `arm`, `steps` (taken
  in that silence), `last_step_id`, `silent_days`, `hours_since_last_step`.

PostHog keeps `$feature_flag_called` in full. The two `Wear Reactivation` events are not on the
keep list of `contracts/analytics/posthog.json` (adding one needs a signed waiver), so PostHog
stores them for its stable 2% per-account sample, with `omi_sample_pct`. The full counts are in the
job's pass line, which is logged for every pass and names no account:

```
wear_reactivation pass mode=on daily_cap=3000 owners=N waiting=N in_hour=N steps=N sent=N recorded_again=N duration_s=N outcomes={...}
```

`outcomes` counts `sent:r1`, `sent:r2`, `sent:r3`, `sent:later`, `control_held:<step>`,
`not_delivered:<step>`, `recorded_again:test`, `recorded_again:control`, the same with a `sweep_`
prefix when the sweep saw the recording, and each reason a step was not taken.

## Decision

Primary: share of exposed owners with a pendant recording after exposure, test against control, at
14 and 30 days (`Wear Reactivation Recorded` over `$feature_flag_called`; from the pass lines,
`recorded_again:<arm>` over first steps by arm). Secondary: pendant-connected hours per exposed
owner over the 14 days after exposure. Guardrails: lost push tokens and notifications turned off
after a step, by arm. Report email overlap by arm: both channels share the holdout, so the
comparison is sequence against no sequence.
