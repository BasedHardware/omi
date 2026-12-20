# pushd Deployment

The chart renders nothing by default. With `enabled: true` it renders a Deployment of the
published workerd image's `/pushd` binary at `replicas: 0`, its KSA and a PodMonitoring, and
**no Service** by default. The release is `<env>-omi-pushd` in
`<env>-omi-backend`.

For an L5 shadow mirror, set `enabled: true`, pin `image.digest`, choose a positive
`replicas` count and set `service.enabled: true`. This adds a ClusterIP Service at
`<env>-omi-pushd.<env>-omi-backend:8080` targeting the pod's `http` port. The sender
must still opt in to mirroring. Keep fixed settings and custody off.
Independently, `sharedSecretName` can name an existing Secret in the release namespace.
Its `PUSHER_SHARED_SECRET` key must be nonempty for pushd to verify `X-Pusher-Secret`
on trigger streams. With the default empty name no shared secret is injected.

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

## Protected dark dispatch

Release runs `gcp_backend.yml` from main with `environment=prod`, `requested_by`,
the full admitted `release_sha` and `pushd_digest=sha256:<64 lowercase hex>`.
Use the workerd digest whose OCI revision **and** backend-go tree match that
source. A reused tree tag with a different revision will fail admission.

- `mode=pushd-install` installs or upgrades one shadow replica.
- `mode=pushd-rollback` resets an existing release to zero replicas. Supply the
  verified source and digest to retain at rest. To restore the previous one-pod
  shadow, use install with its previously verified pair.

Both modes reset Helm values, disable the Service and live adapters, and refuse
the release-named Service or any namespace Service whose nonempty selector
matches the pod template or existing release pods. Both checks assume any
`pod-template-hash` can match the template because the controller assigns it.
Neither mode changes Listen mirroring.
After rollout, record the running pod image ID and effective Helm values on the Release issue.
