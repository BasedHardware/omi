# G1 uses evidence and an apid startup guard

Status: open.

Choose option (a). With `ACCOUNT_CUTOVER_ENFORCEMENT` on, apid refuses
startup if a mounted route can authenticate a tenant. It uses the apix
auth class's principal kind, including signed and support credentials that
can carry a tenant. Optional Firebase audience also refuses startup.

Before any affected route takes traffic, put the rendered setting for every
serving Python revision on the tracking issue. State the Firestore budget
there before running one collection-group aggregation for
`account_cutover/state` documents with non-legacy state. Production evidence
is pending. Keep traffic on Python until it confirms the fence is off.
