# pushd Deployment

The chart renders nothing by default. With `enabled: true` it renders a Deployment of the
published workerd image's `/pushd` binary at `replicas: 0`, its KSA and a PodMonitoring, and
**no Service** by default. The release is `<env>-omi-pushd` in
`<env>-omi-backend`.

For the private-cloud comparison use the protected mirror dispatch below.
Fixed settings leave private cloud disabled. A Service alone cannot enable sampling.

Defaults are the shadow load step of [the rollout](../../cmd/pushd/README.md#rollout):
`PUSHD_MODE=shadow` (every port counts and drops; no egress),
`PUSHD_SETTINGS=fixed` (no Redis or Firestore reads), and
`PUSHD_APP_INTEGRATIONS=off`. The app integration URL and audience are rendered only
when its explicit mode is `live`; serve mode also requires backend-sync's separate
`PUSHD_APP_INTEGRATIONS_ENABLED=true` gate and dedicated OIDC identity. `serve` is refused
by the binary while any port has no production adapter.

App integrations remain dark until authorization is approved and backend-sync's
24-hour peak concurrency is at most 50% of measured free capacity (`ruling: R-20261215-01`). Set the chart's
`appIntegrations.authorizationApproved` and `appIntegrations.headroomApproved` values only
after those readbacks are recorded.

- **Probes**: readiness `/ready` (503 once draining), liveness `/health`, both on the one
  HTTP port that also serves `/metrics` and the WebSocket.
- **Drain**: the preStop hook runs `/pushd drain`, which POSTs `/__internal/drain` over
  loopback (the image has no curl), so readiness fails before SIGTERM. On SIGTERM open
  sockets get `shutdownGraceSeconds`, are closed 1012, and their queues
  get `drainTimeoutSeconds`. `terminationGracePeriodSeconds`
  is their sum plus 20 s (15 s binary margin and 5 s preStop timeout), plus the binary's
  30 s custody drain for live custody. Defaults give 60 s in shadow and 90 s with live custody.
- **Resources**: requests 250m / 128 Mi, limit 512 Mi, from the measured 34 KiB heap per
  live socket (1000 sockets ≈ 34 MiB) plus the runtime; the limit covers audio-app users,
  whose optional audio may buffer up to 8 MiB per socket. The shadow load test confirms or
  replaces these numbers before a canary. The container limit reaches the binary as
  `PUSHD_POD_MEMORY_LIMIT_BYTES` (downward API), and `serve` refuses a `maxSessions` whose
  worst case does not fit it. For live custody specify the limit in whole Mi or Gi and
  set a positive integer `maxSessions` at most `floor((limitMiB - 128) / 28)`.
  The binary reserves 128 MiB and budgets 20 MiB for custody plus 8 MiB for optional
  audio per socket. At 512Mi set `maxSessions: 13` or lower. The shadow default of
  1000 fails live validation.
- **Live settings** (`settings: live`) need `redisSecret` (the Secret holding
  `REDIS_DB_PASSWORD`, the Python pusher's) and,
  with custody off, `firestoreServiceAccount` (a read-only Firestore identity). Each socket costs the
  reads listed in `internal/adapters/pushdsettings/README.md`; state the read budget on the
  issue before enabling it.
- **Custody** defaults to `off` and must stay off for a shadow mirror. Only `mode: serve`
  with `settings: live` accepts `custody: live`. That selects `custodyServiceAccount` for
  the pod's Workload Identity instead of the settings reader. This selects an identity
  only. It grants no IAM permissions, mounts no audio key and leaves the binary's
  [serve gates](../../cmd/pushd/README.md) in place.

**Serve overlay** (`values-prod-serve.yaml`, margin-50 row 22E): every adapter live, 4Gi
pods at `maxSessions: 140` (140 × 28 MiB + 128 MiB fits 4 GiB; request equals limit), the
ClusterIP Service and a CPU HPA at 10–12 pods (the 10 × 140 floor carries Python's ~1,033 peak sockets plus a reconnect burst).
It refuses to render until the app-integration approvals, the speaker-learning readback and
bindings, and `recordProducerProofCoverage: "pusher,pushd"` are set, and Listen sends pushd no
traffic while `LISTEN_PUSHD_ROUTE_MODE=off`. Live settings read Redis as the Python pusher
does: host from `<env>-omi-backend-config`, port 13151, password from `redisSecret`. Live
custody adds `BUCKET_PRIVATE_CLOUD_SYNC`, `ENCRYPTION_SECRET` (from `encryptionSecret`),
`OMI_ENV_STAGE`, `RECORD_PRODUCER_PROOF_COVERAGE`, the `RECORD_TOKEN_LEASE_*` settings from the
backend ConfigMap, and `AUDIO_CANONICAL_REGIONAL_RAW_LIVE_ENABLED` (`regionalRawLive`). The overlay
sets it true, matching Python, so live custody refuses to start until pushd ports regional raw-live.

Run `bash deploy/pushd/test-render.sh` from `backend-go` to check default disablement, zero
replicas, shadow mode, Service opt-in, live sizing, credential isolation, image pinning, drain and
termination grace, and the environment guards.

## Authenticated shadow comparison (Release only)

Requires the protected dark dispatch in #29035 and the separate mirror dispatch
workflow for SCA-9925. Until both land, leave the release isolated at 0% sampling.

1. Keep Python primary, Listen in shadow at 0% and the isolated replica ready.
   Record the previous values, digest, source and replica count. Verify the existing
   KSA binding to the read-only settings identity in `values-prod-mirror.yaml`,
   Redis access and the existing shared key on both ends. Stop on any missing
   prerequisite. Per socket, budget 2–3 Redis reads, one user document read and
   up to one count query per 30 enabled app IDs.
2. Use the protected prod dispatch with an admitted
   source containing mirror support and `mode=pushd-mirror`. The workerd digest must match both the source revision and backend-go tree. This upgrades the
   existing release using only prod and mirror values. One 512 MiB pod admits
   13 concurrent sockets (28 MiB each plus 128 MiB reserve). Only mirror pods
   carry the additional Service selector, including during rolling updates.
3. Verify the running digest, Ready endpoint and exact internal ClusterIP selector.
   Check missing/wrong credentials get 403 on `/v1/trigger/mirror`, the primary
   trigger path returns 404 and an authenticated private-cloud fixture yields
   matching counts without deliveries, producer tokens or audio writes.
4. Only then release the separate Listen draft. Use
   `http://prod-omi-pushd.prod-omi-backend.svc.cluster.local:8080` as the base.
   Listen appends the route and samples 0.5% by stable owner hash, private cloud
   only. Verify headroom against observed concurrency first. Monitor capacity
   refusals, drops, primary health and unmatched records. Run
   `backend/scripts/join_custody_mirrors.py LISTEN_LOG PUSHD_LOG` on completed
   records. Require zero missing or mismatched records and 500 matched nonempty
   sockets including at least 50 with opcode 103 and 13 successful reconnects
   (R-20261215-01). Report drops separately.
5. On error, primary regression or completion restore the prior Listen values
   (0% and blank URL), verify rollout and drain existing mirrors first. Dispatch
   `pushd-mirror-stop` with the verified pair to restore one isolated fixed
   replica. Verify Service removal, no credential references and no new mirrors.
   Use the original isolated modes only after that, if restoring a prior image
   or zero replicas. Neither mirror dispatch changes Listen.
