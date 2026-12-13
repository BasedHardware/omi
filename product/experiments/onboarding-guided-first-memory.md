# Pre-registration: guided first memory (`onboarding-guided-first-memory`)

**Status:** planned; no Omi flag rule is created by this change. The rule stays absent or at 0% until the owner approves enrollment.

**Question.** For new users who connect a pendant, does a guided first recording that shows what Omi saved improve day-7 retention compared with today's first-memory step?

**Population.** New mobile users who connected a pendant. Phone-microphone users are excluded. The gate also requires a connected pendant when the flow is entered.

**Assignment.** The Omi flag store assigns the control or guided group 50/50, consistently per account. The client only reads the boolean enrollment flag and fails closed when the flag is missing, unreadable, or slow. The PostHog row is a readout only; it does not assign users.

**Control.** Today's first-memory step, unchanged.

**Variant.** The proposed guided first recording followed by a “What Omi saved” screen. Shown only with the flag on; the rule stays absent or at 0% until the owner approves enrollment.

**Primary metric.** Day-7 retention, compared by assigned group. Omi owns the exact retention definition and read window.

**Early signs.** Percent finishing the questions; percent reaching the saved screen with at least one memory; time to first see a saved memory; memory edits and deletes.

**Guardrails.** Onboarding completion; time in setup; successful voice-profile creation; paywall results unchanged.

**Exposure.** `$feature_flag_called` for `onboarding-guided-first-memory`, response `guided` or `control`, once per identity, when the first-memory step first opens for a reader with a connected pendant whose flag answer names the rule. A reader without an answer, or with no rule, is not counted (not the control group). The choice is kept on the phone until onboarding finishes, so a relaunch never swaps the version.

**Events.** Guided group only, counts and choices, no text (`contracts/analytics/consumers/onboarding-guided-first-memory.json`): Onboarding Guided First Memory Questions Finished, Save Shown and Left.

**Rollback.** Deactivate the Omi flag rule or set its rollout to 0%. The control remains today's behavior.

**Owner.** Goal: Retention. Created 2026-12-11. Review by 2027-01-11.
