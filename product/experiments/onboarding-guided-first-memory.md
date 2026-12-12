# Pre-registration: guided first memory (`onboarding-guided-first-memory`)

**Status:** planned; no Omi flag rule is created by this change. The rule stays absent or at 0% until the owner approves enrollment.

**Question.** For new users who connect a pendant, does a guided first recording that shows what Omi saved improve day-7 retention compared with today's first-memory step?

**Population.** New mobile users who connected a pendant. Phone-microphone users are excluded. The gate also requires a connected pendant when the flow is entered.

**Assignment.** The Omi flag store assigns the control or guided group 50/50, consistently per account. The client only reads the boolean enrollment flag and fails closed when the flag is missing, unreadable, or slow. The PostHog row is a readout only; it does not assign users.

**Control.** Today's first-memory step, unchanged.

**Variant.** The proposed guided first recording followed by a “What Omi saved” screen. This registration does not authorize enrollment or change the app flow.

**Primary metric.** Day-7 retention, compared by assigned group. Omi owns the exact retention definition and read window.

**Early signs.** Percent finishing the questions; percent reaching the saved screen with at least one memory; time to first see a saved memory; memory edits and deletes.

**Guardrails.** Onboarding completion; time in setup; successful voice-profile creation; paywall results unchanged.

**Exposure.** When the experiment is wired into onboarding, count both groups when the first-memory step opens, with the control reported as `control`. This gate-only change emits no exposure event because it is not yet used by a flow.

**Rollback.** Deactivate the Omi flag rule or set its rollout to 0%. The control remains today's behavior.

**Owner.** Goal: Retention. Created 2026-12-11. Review by 2027-01-11.
