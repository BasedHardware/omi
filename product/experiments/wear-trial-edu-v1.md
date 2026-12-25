# Trial education sequence (`wear-trial-edu-v1`)

**Closed 2026-12-25 by Nik: successful, goes to everyone.** Numbers are in the [ended tests](README.md#ended-tests); the text below is the plan as registered.

Nik asked for this on 2026-12-17: every new trial owner gets a sequence of pushes and emails that
teaches the product, always on. This file covers the push half. Omi Support owns the emails and
uses the same arm rule, so the holdout gets neither channel.

It replaces the frozen-cohort test [`wear-trial-morning-v1`](wear-trial-morning-v1.md). The pass,
the roster and the Omi rule are the same; the audience, the copy and the measurement key changed.

## Who

A Stripe trial owner on the published roster (`wear_experiments/wear-trial-morning-v1` in the flag
database), from the trial's start to its end, for at most 31 days. A "trial" that runs for months
(about 100 of the 652 roster members on 2026-12-17 had one of a year or more) is an ordinary
account after that. The roster is rolling: every current renewing trial
with a proven pendant recording, a time zone and a push token is admitted. The job refuses a roster
that is missing or older than 90 minutes, logs `wear_morning roster_stale` or `roster_unavailable`
at error level and counts a fallback (`component=feature_flags`), and every trial owner then keeps
the usual reminders.

The Omi rule `wear-trial-morning-v1` is the one switch. Deactivate it to stop the sequence. No
rule named `wear-trial-edu-v1` is read.

## Arms

| Trial started | Key | Control |
|---|---|---|
| before 2026-12-18 00:00 UTC | `wear-trial-morning-v1` | bottom tenth of SHA-256(`uid:subscription_id`), as before |
| at or after it | `wear-trial-edu-v1` | `int(sha256("wear-trial-edu-v1:" + uid), 16) % 100 < 10` |

Control keeps the 24 to 72 hour silent-device push and gets no lesson. Test gets one lesson every
trial morning at 10:00 local, whether or not Omi recorded the day before. It is education, not a
reminder: a lesson needs no silence, and the newest conversation is not asked to prove the pendant
again (the roster did that).

## Lessons

Picked by local trial day. Day 1 is the first local day whose 10:00 hour begins at or after the
trial started.

| Day | `lesson_id` | Title | Body | Opens |
|---|---|---|---|---|
| 1 | `wear_all_day` | Wear Omi all day | Put Omi on this morning and keep it on. It writes a summary of each conversation on its own. | Home |
| 2 | `ask_about_yesterday` | Ask Omi about yesterday | Open chat and ask what you talked about yesterday. Omi answers from your conversations. | Chat |
| 3 | `tasks` | Omi keeps your tasks | Omi picks out the tasks you mention. Open Tasks and check one off. | Tasks |
| 4 | `memories` | Omi remembers for you | Omi saves facts about you from your conversations. Open Memories to see what it has learned. | Memories |
| 5 | `omi_for_mac` | Omi for Mac | Get it at macos.omi.me and sign in with the same account. It records your calls on the computer. | Settings |
| 6 | `connect_ai` | Use Omi in ChatGPT and Claude | Connect them in Settings. They can then answer from your conversations and memories. | Settings |
| 7 | `habit` | Make it a habit | Charge Omi overnight and put it on in the morning. Each evening Omi sends a recap of your day. | Home |
| 8 | `search` | Find anything you said | Search a name, a place or a topic. Omi shows the conversations where it came up. | Search |
| 9 on | `tip_1` to `tip_7` | the seven use-case tips of `wear-trial-morning-v1`, in rotation | | Device page |

No lesson carries anything the owner said.

The table is the built-in list. The payload of the Omi rule `wear-trial-morning-v1` can replace the
lessons and the tips (id, title, body, tap target, text in other languages), the send hour and the
31 days without a deploy; a field it leaves out keeps the value above. A payload that does not read
is refused whole: the pass logs `wear_morning payload_refused`, counts a `feature_flags` fallback
and sends the built-in lessons. The lessons a member was sent are stored by id, so an edited list
never sends one twice. Fields, limits and commands:
[`backend/docs/runbooks/wear-sequences.md`](../../backend/docs/runbooks/wear-sequences.md).

## Limits

One lesson per account per local day and at least 20 hours after any other wear push. Each lesson
starts the 7-day gap of the silent-device push. Lessons have their own count of 4,000 per UTC day,
above the 3,000 members the publisher refuses a roster at, and do not use the 300 a day of the
silent-device push: trial owners are handled first, and a day that has used up its usual reminders
still sends lessons. A lesson expires in the delivery queue after an hour and replaces the previous
one on the phone. Notifications off, no token, no time zone, a cancelled or changed subscription
and a deleting account are refused at send time. After the trial the account is an ordinary one:
there is no 28-day tail, and a pendant that goes quiet is served like every other owner's.

## Events

Server, distinct id = uid.

- `$feature_flag_called`, once per member and key, both arms, on the first eligible trial morning
  before anything is sent: `$feature_flag`, `$feature_flag_response`, `$feature/<key>`,
  `starter_type` = `trial`, `assignment_day`, `trial_day`. No exposure, no lesson.
- `Wear Morning Push Experiment Result`, once per send attempt: `$feature/<key>`, `experiment`
  (the key), `arm`, `lesson` (trial day), `lesson_id`, `outcome` (`sent`, `not_delivered`,
  `past_cutoff`), `accepted` (FCM took it for at least one device, which is not a screen
  impression), `treatment`, `daily`. A control attempt is its usual reminder: `treatment` false,
  `lesson` null.

## Decision

Primary: mean pendant-connected hours per assigned owner over local days 1 to 7 after assignment,
zeroes included, from `Mobile Device Health Daily`, as in the v1 spec. Guardrails: notification
opt-outs, lost push tokens and cancellations by arm. Report email overlap by arm: both channels
share the holdout, so the comparison is sequence against no sequence.
