# Home prompts and pendant wear time

Three experiments share the existing Home prompt slot. Each independently splits accounts
50/50 using the first byte of SHA-256 over `<key>.arm.v1.<uid>` after the Omi store admits
the account. PostHog records results under the same key with its assignment flag at 0%.

## Eligibility-first scheduling, 2026-12-15

| Key | Eligible opportunity | Test action |
|---|---|---|
| `mobile-home-ai-card` | Existing Connect an Agent eligibility, including the connection check and dismissal | Open Connect an Agent |
| `mobile-home-mac-card` | At least one loaded conversation, no desktop conversation in that history, no prior successful share or dismissal | Share the Mac download link |
| `mobile-home-tasks-card` | At least 5 open tasks in a complete unfiltered task list and no tap or dismissal in 14 days | Open Tasks |

Free and paid owners with a remembered Omi pendant qualify on their first eligible Home
visit. Keep the 24-hour pause set by onboarding. Installing an update starts no new pause.
Earlier Home prompts and the yearly switch retain priority. The Home tab must be selected,
the route current and the app in the foreground. Recheck on resume and when identity settles.

Consider only enabled cards with confirmed eligibility. Allow up to two seconds for the AI
connection check and initial task load to join the selection. If none qualify, leave the
day available for late results. Pick the least recently offered card, with unseen cards
first. Break ties in AI, Mac, Tasks order using the first byte of SHA-256 over
`home.discovery.slot.v2.<uid>` modulo the number tied. Only then read the selected arm.

Reserve that card per account and installation for the local calendar day, including control.
A dismissal, eligibility change, flag refresh or relaunch cannot substitute another card.
Control gets the quiet-payer fallback. Outside a reserved day the ordinary agent row stays
available when its experiment is off. Settings keeps the Mac row in both arms.

On builds with the AI disconnect fix, Home remembers an AI control assignment for
that account on that installation. Forgetting the pendant keeps the fallback while
the AI rule is active or unreadable. A confirmed off result restores the ordinary
agent card. Unpaired users without a recorded control assignment keep the existing
card behavior and receive no new assignment. Earlier builds did not persist AI
control, so an upgrade alone cannot recover an earlier assignment.

Both arms emit `$feature_flag_called` with the existing key, response and
`experiment_cohort=eligible_first_v2`. Use the first such event per account and key across
all builds to assign the analysis cohort. A first exposure without this property belongs to
`fixed_days_v1` (quiet first day, then AI, Mac and Tasks in a three-day cycle). Report that
group separately even after an update. The primary analysis uses only `eligible_first_v2`.
AI and Tasks can be assigned when their slot is built off screen. For Mac, wait until the
same insertion point enters the viewport in either arm, even with a zero-height control.
Only then reserve the day and assign the arm. If another prompt replaces Mac before the
slot becomes visible, neither arm records an opportunity. Shown events still measure
impressions separately.

For delivery checks, separate older builds that could assign Mac off screen from builds
with the visibility fix. Keep all assignments in the wear analysis, including people without
a Shown event. In the fixed-day schedule, disabling Mac leaves its days quiet. In the
eligibility-first schedule, disabled cards never join the draw.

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

**Release:** the existing rules, assignment salts and splits stay unchanged. Record the first
qualifying public build or patch with the readout. Disabling a rule stops new enrollment.
