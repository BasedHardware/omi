# Retention tuning (`mobile-retention-tuning`)

The timing and thresholds of the mobile app's retention prompts and reminders, the order of Home's
prompts and the optional onboarding steps can be changed for live users without an app release. One Omi flag store rule carries a JSON payload; the app reads it
through `getFeatureFlagPayload` in `lib/services/retention_tuning.dart`.

No rule, an inactive rule, or an account the rule does not admit: every shipped number and order
applies.

## Values

All values are whole numbers. A key left out keeps its default. `onboarding_connect_first`, `fresh_look` and
`audio_unavailable_line` are switches: 0 is off.

| Payload key | Default | Range | What it changes |
|---|---|---|---|
| `quiet_row_days` | 5 | 5–30 | Days without a conversation (and without the Omi connecting) before Home's quiet row |
| `pendant_absence_days` | 3 | 1–30 | Days a remembered pendant stays unconnected before the pendant-stop question |
| `first_recording_min_words` | 15 | 5–60 | First recording: words heard before Continue appears when no voice sample is being learned |
| `first_recording_fallback_words` | 60 | 20–200 | First recording: words that turn Continue on when the voice bar has not filled |
| `first_recording_voice_seconds` | 12 | 6–30 | First recording: seconds of speech that fill the voice bar |
| `low_battery_percent` | 20 | 5–50 | Pendant battery percent below which the low-battery notification fires |
| `setup_reminder_return_days` | 30 | 7–180 | Days away from Home after which a visit offers the setup reminder again |
| `sync_stall_hours` | 24 | 12–168 | Hours with no recording activity before the sync-stalled alert |
| `sync_stall_alert_cooldown_hours` | 24 | 6–168 | Hours between two sync-stalled notifications |
| `update_toast_after_days` | 2 | 1–30 | Days behind the store version before the update toast |
| `onboarding_connect_first` | 0 | 0–100 | Percent of accounts whose onboarding starts with connecting an Omi, in the omi.me look (`DeviceGateFlow`). The others get the order before it. The place is permanent per account: raising the number only adds accounts |
| `fresh_look` | 0 | 0–1 | 1: the omi.me look outside onboarding (page colour, buttons, the wash behind Home) in light mode |
| `audio_unavailable_line` | 0 | 0–1 | 1: a finished recording with a complete transcript and no sound says so in the player's place ([conditions](audio-unavailable-line.md)) |

`quiet_row_days` cannot go below 5: the row's title says "No recordings in 5 days" in every
locale. A shorter wait needs the title changed to take the number, which is a store build.

## Lists

Two keys take a list of ids. A key left out, or an empty list, is the shipped behaviour.

| Payload key | Ids it accepts | What it changes |
|---|---|---|
| `home_prompt_order` | `voice_profile`, `device_guide`, `new_owner_offer`, `free_minutes`, `locked_row`, `review` | Home shows one prompt at a time. The listed prompts are tried first, in the listed order; the ones left out follow in the shipped order (the order of this row). Nothing is ever dropped. |
| `onboarding_skip` | `first_memory`, `device_tutorial`, `about`, `found_omi`, `ai_tools` | Steps that are not shown: the first recording, the button walkthrough right after connecting, "What do you do?" (connect-first onboarding only), "How did you find us?" and the AI tools step. |

Fixed, and refused if listed:

- Home: a declined payment, the notice of an automatic move to monthly, recordings at risk on the
  phone and the plan choice always come before the six prompts above. The rows that fill an empty
  slot (switch to yearly, the discovery cards, the quiet row) keep their place too.
- Onboarding: sign-in, the data notice, the name (when sign-in brought none), every permission
  screen, the language and pairing are always shown.

A skipped onboarding step sends no `Onboarding Step … Completed` event, so compare funnels by the
steps both groups see.

## Connect-first onboarding and the look

- **On:** `onboarding_connect_first` between 1 and 100. A new run asks once, when the reader leaves the
  sign-up paywall. No answer by then means the previous order.
- **Off, for a bug:** set it to 0. New runs get the previous order. Someone at or before Connect moves to it
  at their next launch, and someone standing at Connect gets **Not Now** as soon as the app reads the answer.
  A run past Connect ends in the order it began in: nobody is held there.
- **Who saw what:** `Onboarding Order Shown` (`order` = `connect_first` or `previous`), once per new run
  while the number is above 0.
- `fresh_look` is separate, for everyone, without a control group. Set 0 and the app wears the previous look
  again without a restart.
- Sign-in and the data notice come before the account is known, so they wear the new look whatever the
  payload says. Taking that back needs a Shorebird patch.

## Fail-safe rules

- A value of the wrong type (text, a decimal, true/false) or outside its range keeps that key's
  default; the other keys still apply.
- A list that is not a list keeps the shipped behaviour. Inside a list, an id that is not allowed,
  is not text, or appears twice is dropped and the other ids still apply.
- A payload that is not a JSON object, or is longer than 2,048 characters, is refused whole.
- Each case emits `fallback_triggered` with `component=remote_tuning` and
  `reason=malformed` or `out_of_range`, once per payload and account.
- Keys the build does not know are ignored, so a payload can carry keys for a newer build.
- The app keeps the last answer per signed-in account, so a cold start applies it from the first
  frame. It is dropped when the rule stops admitting the account, and never used for another account.
- Accounts without tracking consent never read the flag store and keep the defaults.

## Change a value

Run from `backend/` with the flag project's writer identity. The key is read only by the app, so
the live preflight answers `key_unread` when a write admits more accounts; pass
`--accept-not-live` with the reason. `--dry-run` prints the write receipt and writes nothing.

```bash
cd backend

# See how many accounts a rollout would admit (reads only).
python scripts/omi_flags.py --project based-hardware --database omi-flags \
  preview mobile-retention-tuning --active --rollout 10

# One account first. Dry run, then the same command without --dry-run.
python scripts/omi_flags.py --project based-hardware --database omi-flags \
  set mobile-retention-tuning --boolean --active --rollout 0 --allow <uid> \
  --payload '{"quiet_row_days":7,"pendant_absence_days":2}' \
  --accept-not-live 'client-only key read by the mobile app' \
  --reason "retention tuning: one account" --dry-run

# Widen to a share of accounts, or to one platform.
python scripts/omi_flags.py --project based-hardware --database omi-flags \
  set mobile-retention-tuning --rollout 10 --platforms ios android \
  --accept-not-live 'client-only key read by the mobile app' \
  --reason "retention tuning: 10%" --dry-run

# Change only the numbers for the accounts already admitted.
python scripts/omi_flags.py --project based-hardware --database omi-flags \
  set mobile-retention-tuning --payload '{"quiet_row_days":10}' \
  --reason "retention tuning: quiet row 10 days" --dry-run

# Home shows Review before the setup prompts; onboarding leaves out its two survey steps.
python scripts/omi_flags.py --project based-hardware --database omi-flags \
  set mobile-retention-tuning \
  --payload '{"home_prompt_order":["review","voice_profile"],"onboarding_skip":["found_omi","ai_tools"]}' \
  --reason "retention tuning: review first, shorter onboarding" --dry-run

# Back to the shipped numbers for everyone.
python scripts/omi_flags.py --project based-hardware --database omi-flags \
  set mobile-retention-tuning --inactive --reason "retention tuning: off" --dry-run

# What is live, and who changed it.
python scripts/omi_flags.py --project based-hardware --database omi-flags show mobile-retention-tuning
python scripts/omi_flags.py --project based-hardware --database omi-flags history mobile-retention-tuning
```

`--payload` replaces the whole payload: repeat every key that should stay. The rule has one
payload: every admitted account gets the same numbers and lists and everyone else the defaults. The backend serves a change within about a minute. The app picks it up at its next flag
read: when the account's analytics identity settles after launch, and whenever any screen
refreshes flags.

## Measure

Every event from an account the rule answers carries `$feature/mobile-retention-tuning`
(`true`, or `false` for an account the rule leaves out), so a metric can be compared between the
two groups in PostHog. `shorebird_patch` on the same events shows which installs run a build
that reads the payload.

## Add a value

Add a `RetentionKnob` with the shipped number as its default and a range that cannot break the
surface, read `knob.value` at the call site, add it to the table above, the registry row in
`config/feature-flags.yaml` and `test/unit/retention_tuning_test.dart`. Dart only, so it can ship
as a Shorebird patch.

A new id for a list goes in `RetentionList.allowed` and the code that reads it
(`homePromptIds` in `home_prompt_slot.dart`, `_skipped` in `pocket_onboarding_flow.dart` and `device_gate_flow.dart`). Do not
add a step or prompt the lists above call fixed.
