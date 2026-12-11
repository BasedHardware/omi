# Exercise the phone plan port in entitlements mutation replay

The entitlements mutation generator selects files from all lane-owned Go paths. That includes `entitlementstore.Plans` and the plan rules it calls. The registered entitlements replay drives six billing and usage GETs. Those routes do not resolve a phone plan. The phone-calls unit mounts the real adapter, with the referral campaign disabled in its parity configuration.

The seed-1 HTTP replay killed 10 of 20 source mutants. Nine survivors change P1-only code. The tenth changes a `strconv.ParseFloat` bit size from 64 to 65, which both select float64 parsing.

Run a P1 observation for the entitlements mutation gate. Use the real Python subscription and phone profile readers and the Go `Plans.Plan` adapter on the emulator, or replay applicable phone-calls fixtures against the same Go overlays. Cover projected paid access at its inclusive expiry, the expired fallback row, pending cancellation, malformed stored fields, referral start and end, covered referrals, and a deletion marker. Keep the six-route replay and the 80% gate.

The shared recorder and mutation runner are captain-owned. The lane keeps the plan tests in `entitlementstore` and preserves the recorded HTTP oracle.
