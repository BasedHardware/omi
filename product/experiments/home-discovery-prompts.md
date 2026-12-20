# Home prompts and pendant wear time

Three experiments share the existing Home prompt slot. Each independently splits accounts
50/50 using the first byte of SHA-256 over `<key>.arm.v1.<uid>` after the Omi store admits
the account. PostHog records results under the same key with its assignment flag at 0%.

| Key | Local days | Eligible opportunity | Test action |
|---|---|---|---|
| `mobile-home-ai-card` | 2, 5, 8, then every 3 days | Existing Connect an Agent eligibility | Open Connect an Agent |
| `mobile-home-mac-card` | 3, 6, 9, then every 3 days | At least one loaded conversation, no desktop conversation in that history, no prior tap or dismissal | Share the Mac download link |
| `mobile-home-tasks-card` | 4, 7, 10, then every 3 days | At least 5 open tasks in a complete unfiltered task list and no tap or dismissal in 14 days | Open Tasks |

Day 1 is the first local day this install reaches the slot while signed in with a remembered
Omi pendant and the experiment program enabled. Day 1 is quiet when all three experiments are on. The same schedule applies to
free and paid users. Earlier Home prompts and the yearly switch have priority. Ineligible
and control slots use the existing quiet-payer fallback. With all three rules off the
agent row uses its previous schedule. If only Mac or Tasks is running, the agent row remains
the fallback. Settings has the Mac row in both Mac arms.

Both variants emit `$feature_flag_called` at the same eligible opportunity on the selected
Home tab in the foreground. The separate Shown events count impressions.

On builds with the AI disconnect fix, Home remembers an AI control assignment for
that account on that installation. Forgetting the pendant keeps the fallback while
the AI rule is active or unreadable. A confirmed off result restores the ordinary
agent card. Unpaired users without a recorded control assignment keep the existing
card behavior and receive no new assignment. Earlier builds did not persist AI
control, so an upgrade alone cannot recover an earlier assignment.

Mac and Tasks each wait for their insertion point to enter the viewport before
choosing either arm, even when the control fallback has zero height. If a higher-priority
prompt takes the slot before it becomes visible, neither arm gets an exposure.
A test impression still requires the card itself to render. Disabling a card leaves
its days in the rotation. AI keeps its original assignment timing.

Track the two visibility fixes separately. For delivery checks, use the platform
and build of each card's first exposure by event time. Verify the public build's
source includes that card's fix before counting it with visible-slot builds.
A build with only the Mac fix still uses early assignment for Tasks. Keep unverified
builds separate and never credit a later build's impression to an earlier build.
Keep the original fixed_days_v1 assignment for wear, including accounts without a
Shown event. An upgrade does not start a new cohort or reset the first day.

**Primary metric:** mean pendant-connected hours per exposed account over 14 days,
including accounts with zero hours. Connected time is our wear proxy. Use
`Mobile Device Health Daily` and sum `connected_hours` per account. This field counts
established Omi pendant links and excludes days with incomplete link history.
[The readout](../../contracts/analytics/consumers/home-discovery-wear.hogql) deduplicates
reports by account and reported day, measures the 14 complete days after exposure, and
reports observed zeroes separately from accounts that never report. Wait two days
for telemetry after the window. Check coverage, arm counts, sample ratio and prompt dismissals.
Report separate effect sizes and confidence intervals and account for three comparisons
when declaring a winner.

**Release:** verify on a device with QA-only Omi rules. Start the PostHog readouts and
enable the Omi rules at 100% enrollment on a qualifying public build. Disable an Omi rule
to stop enrollment.
