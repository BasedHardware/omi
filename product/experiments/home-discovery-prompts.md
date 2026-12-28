# Home prompts and pendant wear time

**Closed 2026-12-21 and shipped to all.** Nik closed the three experiments as successful and
shipped the cards to every eligible account (owner's decision). PostHog experiments 711680, 711681
and 711682 are closed as won and the three Omi rules stay active at 100%. The readout at close
showed no measured gain in connected hours on small samples: tasks 100 test vs 107 control, Mac 33
vs 28, agent 36 vs 35.

Three cards share the existing Home prompt slot. Every account its Omi rule admits gets the card on
its days. There is no control arm and no exposure event. The Shown, Tapped and Dismissed events
remain.

| Key | Local days | Eligible opportunity | Action |
|---|---|---|---|
| `mobile-home-ai-card` | 2, 5, 8, then every 3 days | Existing Connect an Agent eligibility | Open Connect an Agent |
| `mobile-home-mac-card` | 3, 6, 9, then every 3 days | At least one loaded conversation, no desktop conversation in that history, no prior tap or dismissal | Share the Mac download link |
| `mobile-home-tasks-card` | 4, 7, 10, then every 3 days | At least 5 open tasks in a complete unfiltered task list and no tap or dismissal in 14 days | Open Tasks |

Day 1 is the first local day this install reaches the slot while signed in with a remembered
Omi pendant and at least one rule on. Day 1 is quiet when all three rules are on. The same schedule
applies to free and paid users. Earlier Home prompts and the yearly switch have priority. Ineligible
slots use the existing quiet-payer fallback. Settings has the Mac row whatever the rules say.

**Kill switches.** Each key stays as its card's switch, read on the selected Home tab in the
foreground. With all three rules off the agent row uses its previous schedule. If only Mac or Tasks
is on, the agent row remains the fallback. Turning Mac off leaves its days in the rotation without
moving the other cards. A failed or late read shows the fallback until the next read.

Without a remembered pendant the rules are not read and the agent row keeps its ordinary schedule.
That includes an account an earlier build held in the agent control arm.

**Agent card text (December 2026).** For an account whose pendant asks on one press (a consumer Omi, button actions on, the question not moved to the double press) the agent card says "Press your Omi, ask ChatGPT",
shows ChatGPT's logo and opens Integrations with ChatGPT's setup started. Its X closes it for good. Any other
account, or a rule with its own title, keeps the plain card that opens Integrations.

## Changing a card from the server

Each rule can carry a JSON payload, which the app reads together with the rule. No payload keeps
the card exactly as described above. Every field is optional.

| Field | Changes | Built in |
|---|---|---|
| `text.title`, `text.subtitle` | The card's line and a second line under it. One string for every language, or a map by locale (`pt_BR`, then `pt`); a language the map lacks keeps the app's own string. `{count}` in the tasks card's text is the number of open tasks | The app's strings; a second line only on the agent card described above |
| `first_day`, `every_days` | The first local day the card owns and how often it returns | Agent 2, Mac 3, tasks 4; every 3 days |
| `show_days` | The exact local days the card owns; replaces the two fields above | None |
| `max_shows` | Local days on screen after which the card stops, counted from the first build that reads payloads | No limit |
| `quiet_days_after_dismiss` | Days before a dismissed card may return; for tasks also after a tap | Agent and Mac never return; tasks 14 |
| `min_open_tasks` | Open tasks the tasks card needs | 5 |
| `percent` | Share of admitted accounts that get the card, by a hash of the rule key and the account, so the same accounts stay in as it grows. The others keep Home without the card. Below 100 both sides send `$feature_flag_called` (`test` or `control`) once the slot is on screen | 100, no exposure event |

When two cards own the same day, the first eligible one in the order agent, Mac, tasks shows. A
dismissal made before the first build that reads payloads has no time on record and stays final. A
Mac card retired by opening the share sheet never returns.

A payload with a wrong type or an out-of-range number in any known field is ignored whole: the
built-in card shows to everyone the rule admits, and the app sends `fallback_triggered` once for
that payload. Fields a build does not know are ignored. A change reaches a phone at its next rule
read: Home, in the foreground, every two minutes.

```
cd backend
python scripts/omi_flags.py set mobile-home-mac-card --reason "new Mac wording, weekly, four times" \
  --payload '{"text":{"title":"Your Omi notes, on your Mac"},"every_days":7,"max_shows":4}'
python scripts/omi_flags.py set mobile-home-mac-card --no-payload --reason "back to the built-in card"
```

A new card, a new action, another icon or layout and a new eligibility rule still need an app
change: a Shorebird patch when it is Dart only, a store build otherwise.

**Earlier builds.** A build before the payload change (#29493) ignores payloads and shows the built-in card to every admitted account. A build without the
2026-12-21 change keeps the experiment while a rule is on: it
splits accounts 50/50 by the first byte of SHA-256 over `<key>.arm.v1.<uid>` (below 128 is
`control`), shows the card to the `test` half only and sends `$feature_flag_called` for both halves.
An account in `control` gets the cards once its build carries this change, by a store update or a
Shorebird patch.

## Experiment record

Enrolment ran from the first qualifying public build until 2026-12-21. Each key independently
split accounts 50/50 after the Omi store admitted the account, and PostHog recorded results under
the same key with its assignment flag at 0%.

**Primary metric:** mean pendant-connected hours per exposed account over 14 days,
including accounts with zero hours. Connected time is our wear proxy. Use
`Mobile Device Health Daily` and sum `connected_hours` per account. This field counts
established Omi pendant links and excludes days with incomplete link history.
[The readout](../../contracts/analytics/consumers/home-discovery-wear.hogql) deduplicates
reports by account and reported day, measures the 14 complete days after exposure, and
reports observed zeroes separately from accounts that never report. The experiments closed before
that 14-day window completed for any account.

Earlier builds could record a Mac assignment outside the viewport, and builds before the AI
disconnect fix did not remember an AI control assignment. Report those builds separately in any
later analysis of the recorded exposures.

## Server-defined cards

One more rule, `mobile-home-cards`, lists cards the server defines itself, for builds that read it
(first store build after 2026-12-21; not an experiment). It is off by default and shows nothing
until its payload lists a card:

```
cd backend
python scripts/omi_flags.py set mobile-home-cards --active --rollout 100 --reason "new-features note" \
  --payload '{"cards":[{"id":7,"text":{"title":"See what is new in Omi"},"action":"https://www.omi.me/pages/new","end":"2027-01-05","max_shows":3}]}'
```

| Field | Meaning |
|---|---|
| `id` | A whole number that never changes for a card. It names the card in its events and in what the phone remembers about it |
| `text.title`, `text.subtitle` | Required title and optional second line: one string, or a map by locale. A phone whose language the map lacks uses `en`, and skips the card when there is none |
| `action` | `tasks`, `connect_agent`, or an https page on omi.me. Anything else drops the card |
| `start`, `end` | Local dates, both included |
| `first_day`, `every_days`, `show_days`, `max_shows`, `quiet_days_after_dismiss`, `percent` | As for the three cards above. Built in: every day, no limit, a tap or a dismissal is final, 100 percent |

A card uses the existing one-line row in the same slot, for accounts with a remembered pendant. It
shows only on a day none of the three cards above takes, in list order, at most 20 cards. An entry
with a wrong field or a repeated id is left out and reported once (`fallback_triggered`); the others
stay. `Home Remote Card Shown`, `Tapped` and `Dismissed` carry `card_id`. A card below 100 percent
sends `$feature_flag_called` for `mobile-home-cards.<id>`, and its held-out accounts see no other
server-defined card that day.

A new place to open, another layout and a card outside this slot still need an app change.
