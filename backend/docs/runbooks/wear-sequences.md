# Wear push sequences: change copy and timing without a deploy

The two wear push sequences read what they send and when from the payload of their Omi rule, every
pass of the notifications job (every 15 minutes). A written payload is live at the next pass.

| Sequence | Rule | Code |
|---|---|---|
| Trial lessons | `wear-trial-morning-v1` | `utils/other/wear_morning.py`, sent by `utils/other/silent_device_push.py` |
| Reactivation | `wear-reactivation-v1` | `utils/other/wear_reactivation.py` |

Reader and built-in values: `utils/other/wear_sequence_config.py`. A field the payload leaves out
keeps its built-in value. The payload is one JSON text and a write replaces all of it, so a change
carries every field that should stay changed (`daily_cap` too).

## Payload

Reactivation (`wear-reactivation-v1`):

```json
{
  "daily_cap": 10000,
  "entry_silent_hours": 72,
  "send_hours_local": [10, 14],
  "repeat_every_days": 14,
  "steps": [
    {"id": "whats_new", "title": "...", "body": "...", "route": "/conversations"},
    {"id": "omi_for_mac", "title": "...", "body": "...", "route": "/settings", "after_days": 4},
    {"id": "connect_ai", "title": "...", "body": "...", "route": "/settings", "after_days": 7}
  ],
  "rotation": [
    {"id": "meeting", "title": "...", "body": "...", "route": "/conversations"}
  ]
}
```

| Field | Meaning | Limits |
|---|---|---|
| `daily_cap` | steps per UTC day, both arms | 0 and up; above 30,000 is 30,000 |
| `entry_silent_hours` | silence before step 1 | 24 to 2,160 |
| `send_hours_local` | `[from, until)` in the owner's time zone | from 8 to 21, until at most 22 |
| `repeat_every_days` | days between rotation steps | 1 to 90 |
| `steps` | the numbered steps, in order | 1 to 12; each after the first has `after_hours` or `after_days` (24 hours to 90 days) |
| `rotation` | sent round and round once the steps are done; `[]` ends the sequence after the last step | 0 to 24 |

Trial lessons (`wear-trial-morning-v1`):

```json
{
  "send_hour_local": 10,
  "window_days": 31,
  "lessons": [{"id": "wear_all_day", "title": "...", "body": "...", "route": "/conversations"}],
  "tips": [{"id": "tip_1", "title": "...", "body": "...", "route": "/settings/device"}]
}
```

| Field | Meaning | Limits |
|---|---|---|
| `send_hour_local` | the local hour a trial member's push goes out in | 8 to 21 |
| `window_days` | days of a trial that get a lesson | 1 to 60 |
| `lessons` | one per trial day, in order | 1 to 31 |
| `tips` | sent in turn after the lessons; `[]` sends nothing after them | 0 to 31 |

Every entry: `id` (lower-case letters, digits and `_`, at most 40, unique in its list), `title` (at
most 50 characters), `body` (at most 150), `route` (one of `/conversations`, `/chat`,
`/action-items`, `/memories`, `/search`, `/settings`, `/settings/device`), and optionally text in
other languages, matched to the account's stored `language` (`es-MX` reads `es`); every other
account gets the default text:

```json
{"id": "whats_new", "title": "What's new in Omi", "body": "...", "route": "/conversations",
 "text": {"es": {"title": "...", "body": "..."}, "ja": {"title": "...", "body": "..."}}}
```

## The single-message retention pushes

Four more pushes of the same job read their values the same way (reader and built-in values:
`utils/other/retention_push_config.py`; the switch: `utils/other/retention_push_rule.py`).

| Push | Rule | Hard switch (env) | The rule is |
|---|---|---|---|
| 24 h silent-device | `silent-device-push` | `SILENT_DEVICE_PUSH_MODE` | the normal switch and the values |
| Summary ready | `summary-ready-push` | `SUMMARY_READY_PUSH_MODE` | the normal switch and the values |
| First-week daily silence | `first-week-daily-silence-push` | `FIRST_WEEK_SILENCE_PUSH_MODE` | the experiment's enrollment (unchanged) and the values |
| Skip-day silence | `skip-day-silence-push` | `SKIP_DAY_SILENCE_PUSH_MODE` | the experiment's enrollment (unchanged) and the values |

The switch of the first two: the env var `off` is off whatever the rule says. With the env var on,
no rule leaves the push on with its built-in values, an inactive rule (`--inactive`) turns it off
at the next pass, `--variant dry_run` makes it a dry run (logs who would get it, writes nothing)
and `--active` with any other variant is on. The rollout percentage is not read. `set` refuses to
create one of these two rules without `--active` or `--inactive`, because a new rule is inactive.

```json
{"title_one_day": "Omi hasn't heard anything for a day", "title_days": "Omi hasn't heard anything for {days} days",
 "body": "Tap to check it.", "route": "/settings/device", "send_hour_local": 10, "daily_cap": 300,
 "silent_after_hours": 24, "silent_until_hours": 72,
 "text": {"es": {"title_one_day": "...", "title_days": "... {days} ...", "body": "..."}}}
```

| `silent-device-push` field | Meaning | Limits |
|---|---|---|
| `title_one_day`, `title_days` | the title under two whole days of silence, and from two (`{days}` once) | 50 characters |
| `body`, `route` | the body and the tap target | 150 characters; the route list above |
| `send_hour_local` | the local hour it goes out in | 8 to 21 |
| `daily_cap` | pushes per UTC day | 0 to 5,000 |
| `silent_after_hours`, `silent_until_hours` | the silence that earns it, `[after, until)` | after 24 to 168; until from after + 24 to after + 168 |

```json
{"title": "Your summary is ready", "body": "Tap to read it.", "body_from_summary": true,
 "route": "/conversation/{id}", "send_hours_local": [8, 22], "daily_cap": 1000,
 "text": {"es": {"title": "...", "body": "..."}}}
```

| `summary-ready-push` field | Meaning | Limits |
|---|---|---|
| `title`, `body` | the title, and the body when the summary says too little | 50 and 150 characters |
| `body_from_summary` | `true` builds "3 topics and 2 tasks from <title>" (English) when the summary has them | `true` or `false` |
| `route` | `/conversation/{id}` opens the conversation; or one of the route list | |
| `send_hours_local` | `[from, until)` in the account's time zone | from 8 to 21, until at most 22 |
| `daily_cap` | pushes per UTC day | 0 to 20,000 |

An account that reads a `text` language gets that body as written, never the English counts.

`first-week-daily-silence-push` and `skip-day-silence-push` take `title`, `body`, `route`,
`daily_cap` (0 to 20,000; due moments per UTC day, both arms) and `text`. Their 10:00 send hour,
their days and their split stay in code: they are the experiments' design.

The three commands under "Change it" work with each of these rules. In the dry run receipt
`next_pass` lists each value that would change (`now` and `proposed`), `same_push_as_now`, and
with the Redis variables set the pushes taken today and the room left under the cap now and then.
`push_switch` says what the write does to the switch (`off`, `dry_run` or `as the env var says`).

Each pass logs the values it ran on:

```
silent_device_push config source=payload fingerprint=fe6e004c9835 send_hour_local=10 daily_cap=300 silent_hours=24-72
summary_ready_push config source=payload fingerprint=5c87ffeeff89 send_hours_local=8-22 daily_cap=1000 body_from_summary=True languages=0
first_week_silence_push config source=payload fingerprint=312408e38e8f daily_cap=2000 languages=0
skip_day_silence_push config source=payload fingerprint=312408e38e8f daily_cap=2000 languages=0
```

A payload that does not read is refused whole: `<push> payload_refused field=...` at error level,
`omi_fallback_total{component="feature_flags",from_mode="<push>_payload"}`, and the pass runs on
the built-in values. One wear push a day holds whatever the payload says: the 7-day claim of the
24 h push and the 20-hour rule between wear pushes are not the payload's to change.

## What an edit does to people already in a sequence

- An `id` is a person's place. Change the words under an `id` freely; give new content a new `id`.
- A numbered reactivation step and a trial lesson are never sent to the same person twice,
  whatever the list says later: the ids each person was sent are stored. The rotation and the
  tips repeat by design, once a round.
- A reactivation owner gets the first numbered step on the list they have not had. A step added
  after the ones they had comes next, after its own wait. A step added at the front has no wait of
  its own and comes one `repeat_every_days` after their last step.
- A longer wait holds an owner already waiting. A shorter wait starts with the next step taken:
  an owner already waiting keeps the day they were given.
- Never two wear pushes in one local day: the per-day claims of both sequences and the 20-hour
  rule between wear pushes do not depend on the payload, and a wait under 24 hours is refused.
- A trial that started before 2026-12-23 is taken to have had the built-in lesson of each earlier
  trial day (ids were not stored before that).

## Change it

From `backend/`, with the flag project's writer identity:

```bash
export OMI_FLAGS_FIRESTORE_PROJECT=based-hardware OMI_FLAGS_FIRESTORE_DATABASE=omi-flags

# 1. The values live now, as a payload file to edit.
python scripts/omi_flags.py set wear-reactivation-v1 --reason "read" --dry-run \
  | python -c 'import json,sys; print(json.dumps(json.load(sys.stdin)["payload_reading"]["values"], indent=1, ensure_ascii=False))' \
  > reactivation.json

# 2. Edit reactivation.json, then look before writing. Nothing is written.
python scripts/omi_flags.py set wear-reactivation-v1 --payload "$(cat reactivation.json)" \
  --reason "step 2 copy" --dry-run

# 3. Write it.
python scripts/omi_flags.py set wear-reactivation-v1 --payload "$(cat reactivation.json)" \
  --reason "step 2 copy" --yes
```

The same three commands with `wear-trial-morning-v1` change the lessons. `set` keeps the rule's
switch, variant and rollout unless told otherwise; `--no-payload` returns a sequence to its
built-in values (for reactivation that includes the built-in cap of 3,000 a day).

The dry run prints one JSON receipt. Two parts are the sequence's:

- `payload_reading`: `source`, a 12-character `fingerprint` of the values and the `values` as the
  pass will read them, every field written out.
- `next_pass`: counts only. For reactivation, owners waiting by steps taken, with the step each
  group gets next now and under the proposed payload, how many are looked at within 24 hours and
  how many the proposed wait holds longer. It reads the sequence's Redis state, so it needs
  `REDIS_DB_HOST`, `REDIS_DB_PORT` and `REDIS_DB_PASSWORD`; without them it says so and the rest of
  the receipt is unchanged. For the lessons, trials on the roster by trial day, with the lesson
  each gets now and under the proposed payload (both arms; a day is 24 hours from the trial's
  start, since the roster carries no time zone).

`set` refuses a payload the sequence would refuse, with and without `--dry-run`: exit 2, the field
at fault on stderr, nothing written.

## Check a pass used it

Each pass logs the values it ran on (`gcloud logging read` on the `notifications-job` Cloud Run
job):

```
wear_reactivation config source=payload fingerprint=26082ba159c3 steps=3 rotation=9 entry_silent_hours=72 send_hours_local=10-14 repeat_every_days=14
wear_morning config source=payload fingerprint=df4a789e9618 lessons=8 tips=7 send_hour_local=10 window_days=31
```

`fingerprint` equals the dry run's `payload_reading.fingerprint`. The lessons line is logged when
the pass has a trial roster. The steps and lessons sent are in the pass lines
(`wear_reactivation pass ... outcomes={'sent:r1': ...}`, `silent_device_push pass ...`) and in the
`step_id` / `lesson_id` of the result events.

## A payload that does not read

Read whole or not at all. Not JSON, an unknown field, a wrong type, a value outside its limits, a
route not on the list, an `id` used twice, a first step with a wait or a later one without: the
pass logs `wear_reactivation payload_refused field=...` or `wear_morning payload_refused field=...`
at error level (the field, never its text), counts
`omi_fallback_total{component="feature_flags",from_mode="wear_reactivation_payload"}` (or
`wear_trial_lessons_payload`) and runs on the built-in values, with the built-in cap of 3,000 for
reactivation. The CLI refuses the same payloads before they are written, so this only happens to a
rule written some other way.

## Needs a deploy

- A tap target that is not on the route list (the app must route it first), and any limit above.
- For the single-message pushes: who gets one (plans, windows, the first three conversations), the
  7-day gap of the 24 h push, the send hour and the split of the two silence experiments, and
  the summary counts in a language other than English.
- Who is in a sequence, the holdout (10% by the same hashes) and the experiment keys.
- The rules between wear pushes, the per-day claims and the 15-minute schedule.
- A cadence other than one lesson per trial day.
- Moving owners who are already waiting to an earlier day.
