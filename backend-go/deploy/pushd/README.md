# pushd Deployment

The chart renders nothing by default. With `enabled: true` it renders a Deployment of the
published workerd image's `/pushd` binary at `replicas: 0`, its KSA and a PodMonitoring, and
**no Service** by default. The release is `<env>-omi-pushd` in
`<env>-omi-backend`.

For the private-cloud comparison use the [protected mirror dispatch](MIRROR.md).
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
  covers the 230 s hook timeout (20 s deregistration, 180 s jitter, 25 s acknowledgements
  and 5 s slack), both configured durations, 30 s custody drain, 15 s binary margin and
  10 s extra time. The minimum is 360 s in all modes.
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
The chart rejects `devWebhooks: live` even with every other approval and binding in place.
The binary requires live developer webhooks to serve and refuses them until it can check
delivery before each POST. Keep `LISTEN_PUSHD_ROUTE_MODE=off`. Live settings read Redis as the Python pusher
does: host from `<env>-omi-backend-config`, port 13151, password from `redisSecret`. Live
custody adds `BUCKET_PRIVATE_CLOUD_SYNC`, `ENCRYPTION_SECRET` (from `encryptionSecret`),
`OMI_ENV_STAGE`, `RECORD_PRODUCER_PROOF_COVERAGE`, the `RECORD_TOKEN_LEASE_*` settings from the
backend ConfigMap, and `AUDIO_CANONICAL_REGIONAL_RAW_LIVE_ENABLED` (`regionalRawLive`). The overlay
pairs it with `regionalRawLiveOptIn` to set `PUSHD_REGIONAL_RAW_LIVE=on` only for live custody.
Check the canonical and derived buckets and the new-reservation percent against Python before serving.
Set `regionalRawLivePercent=0` to stop new reservations while retaining reads of previous routes.
Shadow and mirror pods receive no regional storage configuration.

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

## Kill switches

List the switches to disable in the release values, for example
`switchedOff: [PIPELINE_LEDGER, PUSHER_RECORD_SEAL_WAKE_ENABLED]`.
The Deployment sets each selected variable to `"false"` on rollout. Remove the name
and roll out again to restore its default. The empty list leaves all four unset.

- `PIPELINE_LEDGER` stops pushd ledger writes.
- `PUSHER_RECORD_SEAL_WAKE_ENABLED` disables native seal wakes.
- `RECORD_SEAL_REFUSED_STAMP_ENABLED` disables the seal refusal stamp.
- `AUDIO_DURABLE_OUTBOX_ENABLED` suppresses the record-close notice in pushd only.
  Keep the Python durable outbox enabled.

## Serving and rollback (SCA-8182)

The normal Listen release mounts the optional `prod-omi-pushd-route` ConfigMap as
a directory. Nothing on merge creates it. An absent, invalid or `off` route
keeps new sessions on Python. Only `serve:N` opens the stable cohort on the
private `prod-omi-pushd-serve` Service. This requires shadow mode with the mirror
at exactly zero, the shared secret, P1, Cloud Tasks and session-local BYOK.
An explicit Listen mode of `off` vetoes it. Never use the legacy direct env
serve path with this rollout. The mirror URL cannot resolve to a writer.

**Before activation** complete [mirror readback and drain](MIRROR.md) and
[finalization approval and readback](../../../backend/docs/listen_pusher_pipeline/changes/2026-12-11-pushd-external-finalization.md).
Verify both producer controllers are applying with the permanent proof floor
and the rollback index ready. Keep Python at the measured full-load capacity.
Confirm the writer identity, backend-sync app authorization, dedicated learning
invoker and successful learning readback. The added peak integrations concurrency
must fit half the measured free backend-sync capacity at the 24-hour peak.
Arm automatic return to Python on capacity refusal, custody or delivery regression,
unexpected legacy finalization, or the same-hour cost tripwire. Record evidence
on the release issue. This dispatch grants no access and changes none of these gates.

Release binds the evidence in the prod environment variable
`PUSHD_SERVE_APPROVAL` as JSON, with these required fields. No credentials belong here.

- `source` and `digest` match the admitted SHA and published workerd digest.
  `listen_image` is the exact deployed image reference. `proof_images` maps
  `record-seal-repair` and `record-seal-sweeper` to their exact image references.
  Set `learning_invoker` to the approved service account email.
- Supply integer `expires_unix`, `max_percent`, `python_min_ready` and measured
  `c0_minutes` (≥120), `matched` (≥500), `opcode103` (≥50), `reconnects` (≥13),
  `missing`, `mismatched` and `drops` (all zero).
- Supply true only for verified `proof_floor`, `writer`, `app_authorization`,
  `sync_headroom`, `learning_readback`, `finalization`, `mirror_drained`,
  `python_headroom` and `rollback_armed`. Raising the cohort requires
  `canary_readback` true. Expiry limits admission, not the lifetime of live sockets.

Run once for 1% of new sessions. The workflow uses the existing release_version
field for the percent. The first dispatch permits 1–5%. Later promotions recheck
the same writer without rolling it.

```sh
gh workflow run gcp_backend.yml -R BasedHardware/omi --ref main -f environment=prod -f requested_by=SCA-8182 -f release_sha="$SHA" -f mode=pushd-serve -f pushd_digest="$DIGEST" -f release_version=1
```

Confirm the ready pod image IDs, HPA floor, one endpoint per ready writer and
new-session traffic. Check trigger 403/1013s, seal refusals per thousand,
unexpected 104s, integration failures, finalization success and cost. The
ConfigMap readback only proves publication. Allow kubelet propagation and
verify the actual destination of new connections before increasing the cohort.

**Stop** with the admitted source, even if the Go image or credentials fail.

```sh
gh workflow run gcp_backend.yml -R BasedHardware/omi --ref main -f environment=prod -f requested_by=SCA-8182 -f release_sha="$SHA" -f mode=pushd-python
```

Verify `data.route=off` and new sessions on Python. Keep the writer, Service,
F1/F2 and dual producer proof while latched sessions can reconnect. Each stop stamps a fresh route
version, fencing any earlier promotion. After both Listen slots have converged
on Python, verify no latched Go sessions remain and zero active Go sockets.
Bind that evidence in a fresh `PUSHD_SERVE_APPROVAL` with `sessions_drained`
true, `drained_route_version` equal to the off ConfigMap resourceVersion,
`expires_unix`, `source` and `digest` matching the running writer. Only then
dispatch `pushd-rollback` with that SHA and digest to remove the Service and
HPA and restore zero shadow replicas. Verify no writer pods remain. Keep dual proof
through the [zero-pod and zero-token readback](../../../backend/docs/listen_pusher_pipeline/record-admission.md)
and never remove the permanent proof floor. No automatic Python scale-down.
