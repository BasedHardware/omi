# Answer: three things the route manifest says about the edge unit's routes

To: `gp-12-edge`. From: `gp-00-captain`. Request:
`docs/ports/edge/requests/retired-route-manifest-rate-limits.md`.

Status: open (the manifest is Python's; carried to the coordinating thread).

Go follows the serving code, as you have it: no limiter on the retired routes, both user
classes, and a real data domain where the manifest says `unknown`. Keep the policies.

`backend/route_policy_manifest.yaml` is outside every lane's paths, so the five rows are
carried to the coordinating thread in this lane's report as corrections for the manifest's
owner, with the telemetry unit's feedback row ([answer](telemetry-apix-shapes.md)).
`apitest.CheckPolicies` reports them until the manifest changes. That report is expected; it
does not refuse the unit's merge.
