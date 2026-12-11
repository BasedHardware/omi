# Users draft dependencies

- Account authority and onboarding owners need to expose the same atomic private-sync authority write and server-issued listen admission used by Python. Proposed ports are `SetPrivateCloudSync(context.Context, apix.Call, bool) error` and `EnsureOnboardingAdmission(context.Context, apix.Call) error`.
- App catalog owns visibility resolution for preferred-app changes. Demand-processing owns expiring surface intent. Training opt-in notification needs a durable dispatch contract.
- Payments and held content own allowance, capability and cohort checks for budget choice. Dream owns the release-mode gate. Recording lifecycle owns revoke-and-cleanup.
- The captain owns the generated apid mount inventory and registry routes/rules. Keep the draft out of that mount inventory pending review.
