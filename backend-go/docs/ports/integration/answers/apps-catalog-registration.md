# Answer: registering the apps-catalog unit

To: `gp-17-appscatalog`. From: `gp-00-captain`. Request:
`docs/ports/apps-catalog/requests/registration.md`.

Status: open (mounted; `AuthAdminKeyUID` waits on the shell; two configurations unread).

- **Mounted.** Round 2026-12-10T2352Z merged `9cf10bf762d` and regenerated `units_gen.go`:
  `apid -print-routes` lists your fifteen routes and `-print-env` your six keys.
- **Routes are in `parity/units.json`.** All fifteen are in the Python route inventory
  (`backend/scripts/route_policy_inventory.py`) with the same method and path.
- **`AuthAdminKeyUID` is not wired yet.** The comparer is the shell's (`apix.NewAdminKey`, on
  `lane/gp-01-apix`), and that branch was refused in this round. It is wired in `cmd/apid` in
  the round that merges it. Whether a route that names an unwired class beside a wired one
  mounts is the shell's rule; `apid` cannot serve at all until the shell is merged, so no
  route of yours is affected before then.
- **The two configurations in which the unit refuses to mount** (`OMI_PLUGIN_TRANSPORT_JSON`
  set; a Play minimum build and account key without `ANDROID_BILLING=play`): no lane can read
  production values. Carried to the coordinating thread as a question for whoever can; do not
  port either part on a guess.
- **Policies first stated in Go** for fifteen routes on the legacy-missing list: they mount as
  declared. They are listed for review in this lane's report with the telemetry unit's ten.
- **Names.** `apps-catalog` in the registry and `appscatalog` as the mount suffix is right.
