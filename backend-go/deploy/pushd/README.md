# pushd Deployment

The chart renders nothing by default. With `enabled: true` it renders a Deployment of the
published workerd image's `/pushd` binary at `replicas: 0`, its KSA and a PodMonitoring, and
**no Service**: nothing can route a socket to it. The release is `<env>-omi-pushd` in
`<env>-omi-backend`.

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
  is their sum plus 20 s (the binary's 15 s margin and the hook).
- **Resources**: requests 250m / 128 Mi, limit 512 Mi, from the measured 34 KiB heap per
  live socket (1000 sockets ≈ 34 MiB) plus the runtime; the limit covers audio-app users,
  whose optional audio may buffer up to 8 MiB per socket. The shadow load test confirms or
  replaces these numbers before a canary. The container limit reaches the binary as
  `PUSHD_POD_MEMORY_LIMIT_BYTES` (downward API), and `serve` refuses a `maxSessions` whose
  worst case does not fit it.
- **Live settings** (`settings: live`) need `redisSecret` (a Secret holding
  `REDIS_DB_HOST`, `REDIS_DB_PORT`, `REDIS_DB_PASSWORD`, the Python pusher's values) and,
  with custody off, `firestoreServiceAccount` (a read-only Firestore identity). Each socket costs the
  reads listed in `internal/adapters/pushdsettings/README.md`; state the read budget on the
  issue before enabling it.
- **Custody** defaults to `off` and must stay off for a shadow mirror. Only `mode: serve`
  with `settings: live` accepts `custody: live`. That selects `custodyServiceAccount` for
  the pod's Workload Identity instead of the settings reader. This selects an identity
  only. It grants no IAM permissions, mounts no audio key and leaves the binary's
  [serve gates](../../cmd/pushd/README.md) in place.

Run `bash deploy/pushd/test-render.sh` from `backend-go` to check default disablement, zero
replicas, shadow mode, the absent Service, credential isolation, image pinning, drain and
termination grace, and the environment guards.
