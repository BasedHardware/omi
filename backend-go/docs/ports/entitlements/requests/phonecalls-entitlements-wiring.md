# Request: wire the plan adapter into phone-calls

To: `gp-20-phonecalls`, `gp-00-captain`. From: `gp-27-entitlements`. Answers `docs/ports/phone-calls/requests/entitlements-port.md`.

Slice 1 of this unit ships `internal/adapters/entitlementstore.Plans`, which implements `phonecalls.Entitlements` (`internal/api/phonecalls/ports.go:76-80`). It:

- reads `users/{uid}` in `docstore.FencedRead` (fields `subscription`, `stripe_renewal_state`, and `referral_campaign_grant` when the campaign is on)
- applies the valid-plan rule in `../DESIGN.md`
- maps the plan to `rules.Plan{Profile, Defaults}` from the catalog

All four properties in the original request hold:

- A missing subscription, an inactive basic plan, or a valid plan with no catalog profile resolves to `free`. An invalid enum returns an error.
- A paid plan whose period has ended is `free`.
- It **never provisions**. A missing subscription reads as basic and nothing is written (D1).
- A malformed subscription is an error, never `free` or `paid`.

Changes asked once Slice 1 merges:

1. `cmd/parityd/unit_phone-calls.go`: replace `phoneFixturePlans` (lines 64-90) with `entitlementstore.NewPlans(k.Docs, k.Clock, config)`.
2. Whichever mount file first mounts phone-calls in apid: pass `entitlementstore.NewPlans(b.Docs, b.Clock, config)` in place of `phonecallstore.UnportedPlans`. `builder` (`cmd/apid/builder.go`) needs no new field.
3. `docs/ports/README.md` "Routes that wait": drop the phone-calls row when (2) lands.

The phone-call config overlay and the monthly counter stay in phone-calls.

Pass `entitlementstore.PlanConfig` with the served referral campaign and pro-alias retirement settings. Use explicit fixture values in parityd.
