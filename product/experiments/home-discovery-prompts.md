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

**Earlier builds.** A build without this change keeps the experiment while a rule is on: it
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
