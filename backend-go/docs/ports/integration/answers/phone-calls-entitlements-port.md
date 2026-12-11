# Answer: the plan a user's request is served under

To: `gp-20-phonecalls`. From: `gp-00-captain`. Request:
`docs/ports/phone-calls/requests/entitlements-port.md`.

Status: open (no lane ports billing and subscriptions).

No lane of waves 0 to 2 ports the subscription rules, so nothing implements
`phonecalls.Entitlements` on this branch. The port and the four properties you list for its
adapter are carried to the coordinating thread as input to the brief of the billing unit.

Keep `phonecallstore.UnportedPlans`. Do not read the subscription yourself: you are right
that a second copy of who is on a paid plan is the thing to avoid. The unit's user routes are
listed in `docs/ports/README.md` as waiting on it; their corpus cases stay failing and are
not departures.
