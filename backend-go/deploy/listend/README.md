# listend

By default the chart has zero replicas, no NEG, zero external canary traffic and
zero edge audio. The protected first-install workflow still pins the relay and
paired receiver, and its inverse only removes the untouched dark revision.
This chart never writes a URL map. No external writer or activation is enabled here.

## Prepare and reverse one relay canary

1. Save the deployed Helm revision and image, then prepare the candidate with a
   pinned relay digest, positive replicas, the private production upstream, Firebase
   project, NEG name and a dedicated backend service with a `listend` name segment. Verify the service points at
   that NEG and the ready pods run the approved image. Keep the incumbent healthy.
   The relay's `edgePercent` controls LEP1 **within** relay sessions. A separate
   `route.canaryPercent` is the intended external share of new /v4/listen sockets.
2. Set `route.podCIDRs` from the relay network and `route.receiverTrustedCIDRs`
   from the receiver in the same order. Record the rendered Service annotation
   `omi.me/listend-route` as a JSON object under `route`. Save the fingerprinted
   production URL map under `before` and the receiver's effective
   `LISTEN_EDGE_TRUSTED_CIDRS` and `LISTEN_EDGE_ENABLED` under `receiver`.
   Keep this admission file immutable for the inverse. Do not include other env.
3. From backend/, run `python -m scripts.listend_routes admission.json`. The
   planner validates canonical networks against receiver readback, refuses a split
   incumbent and outputs only a fingerprinted patch. /v3/listen, web, live words
   and all unrelated paths stay on their original backends. A separately approved
   writer must check the candidate, probes and SLOs before applying that patch.
4. To stop new admissions, run the same command with `--inverse live-map.json`.
   It requires the precise expected post-install map and a fresh fingerprint.
   Apply through the same protected writer. On drift, stop and reconcile.
5. Keep the relay up for established sockets. After route propagation, Release
   runs `python -m scripts.listend_routes admission.json --drained` with its
   authorized read-only context. This is a live read. It reads the production
   URL map and Deployment, lists all relay pods, scrapes each pod's
   `omi_listend_active_sessions` through the Kubernetes API, and rechecks pod
   UIDs and route fingerprint. It accepts no saved counts. Missing, stale or
   nonzero samples and a read exceeding two scrape intervals (30s) block
   removal. Repeat after sessions finish. Only after success restore the saved
   Helm revision and verify readiness, image, route and replica count.
   Never use a timer as proof that sockets are gone.

During pod replacement Kubernetes spends 2s in a native preStop sleep. SIGTERM
then makes /readyz return 503 while /healthz stays live. The 80s removal delay
and up to 30s session jitter overlap the 8s HTTP shutdown after removal, leaving
8s for cleanup under the 120s grace period. The distroless image needs no shell.

From the repository root run `helm lint backend-go/deploy/listend` and
`helm template listend backend-go/deploy/listend`. Route fixtures live in
`backend/tests/unit/test_listend_routes.py`.
