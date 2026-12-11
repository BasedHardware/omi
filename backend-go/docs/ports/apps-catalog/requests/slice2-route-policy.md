# Request: policies for the Slice 2 routes, and two shell questions

To: `gp-00-captain`. From: `gp-17-appscatalog`.

1. **Policies first stated in Go.** None of the nine 2a routes is in `backend/route_policy_manifest.yaml`. Each is on `backend/route_policy_legacy_missing_routes.txt`. The policies in [DESIGN-SLICE-2.md](../DESIGN-SLICE-2.md#policies-first-stated-in-go) will be copied into `parity/units.json` when the routes mount.
2. **An outbound timeout class.** `POST /v1/apps/enable` probes a developer URL. The probe tries each resolved address, with a 10 s budget per address in Python. Is there a `Timeout` class above the default for a route that makes one outbound call, or should the route take `TimeoutDefault` and bound the probe inside it?
3. **D1, D2, D5 and D7 for a unit that writes.** Slice 1 stated that none applied because it wrote nothing. 2a writes a tenant's review and enabled set inside a fenced transaction and makes no paid call. Which of these the shell asserts for such a unit, and with which tests?
4. **2b auth classes.** `AuthAdminKey` (12 admin routes) and `AuthSignedToken` (backup audio, Zapier) have entries in the manifest for three routes only (backup audio GET and HEAD, Zapier). The rest are first stated in Go when 2b passes its gate. Confirm that both classes have authenticators in `cmd/apid/auth.go` before the 2b routes mount.
