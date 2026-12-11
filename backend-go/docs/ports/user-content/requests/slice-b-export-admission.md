# Slice B3 request: export admission and size-cap statuses

To: Captain. These are user-visible statuses on a DSAR route, so a Gatekeeper `ASK David` is needed if the Captain cannot rule. Gates B3.

Python's `GET /v1/users/export` has no rate limit (`route_policy_legacy_missing_routes.txt:203`). In `stream=false` it spools the whole export before headers (`services/users/data_export.py:466-484`).

Go B3 adds a per-uid single-flight lease and a hard spool cap (DESIGN-SLICE-B X1, X2). Two statuses need a decision:

1. **A second concurrent export for the same uid.** Recommendation: `429` with `Retry-After` equal to the remaining lease time and `{"code":"export_in_progress"}`. Alternative: wait for the first export to finish, bounded by the request deadline.
2. **A spool-mode export over the cap.** Recommendation: `413` `{"code":"export_too_large","retry_with":"stream=true"}`, sent before headers. Alternative: switch to streaming transparently. That alternative is rejected, because it changes the completion contract without the client opting in.

Also requested: the cap value, measured against the largest recent export size from an aggregate read. Do not guess it.
