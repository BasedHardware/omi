# Slice B3 request: export admission and size-cap statuses

To: Captain. These are user-visible statuses on a DSAR route, so a Gatekeeper `ASK David` is needed if the Captain cannot rule. Gates B3.

Go B3 admits an export under three bounds (DESIGN-SLICE-B X1, X2):

- at most one concurrent export per uid (a single-flight lease);
- a hard byte cap on the `stream=false` spool;
- fail closed: an export that cannot complete within these bounds returns an error before headers, never a partial 200.

Two statuses need a decision:

1. **A second concurrent export for the same uid.** Recommendation: `429` with `Retry-After` equal to the remaining lease time and `{"code":"export_in_progress"}`. Alternative: wait for the first export to finish, bounded by the request deadline.
2. **A spool-mode export over the cap.** Recommendation: `413` `{"code":"export_too_large","retry_with":"stream=true"}`, sent before headers. Alternative: switch to streaming transparently. That alternative is rejected, because it changes the completion contract without the client opting in.

Also requested: the cap value, measured against the largest recent export size from an aggregate read. Do not guess it.
