# Go rollout readiness

**Hold a uniform Cloud Run service rollout.** Use the worker and relay charts with the
budget checks below, put a private proxy in front of the API, keep the gateway off live
traffic, and schedule maintenance as a job.

Paths start at `backend-go/`. The probe inventory below covers current commands.
The detailed review focuses on workerd, listend, apid, gatewayd and maintd.
Historical API, gateway and maintenance references use `2021762329d8`,
`d05f8448e23a` and `2e802b51ebfd`. Shared API paths abbreviate
`internal/platform/apix/` as `apix/`.

## F1. Scope

`pushd` serves push WebSockets and `batchshadowd serve` runs the batch shadow
worker. Both have their own deployment and drain contracts. Their probe paths
are inventoried here, but neither is approved for rollout by this review.
Comparison tools, replay and the conformance server are outside the five targets.

## F2. Native build

Build production listend with `CGO_ENABLED=1` and `-tags libopus,silero` using
`Dockerfile.listend` and its pinned libopus and ONNX Runtime libraries.
The portable CGO-disabled check only exercises the fallback build.
Run `make test-listend-native` with the native libraries before promotion.

## F3. GET probe matrix

A dash means the binary does not register that probe. Use the exact paths
below. A successful dependency check alone cannot establish liveness during drain.

| Binary | Liveness | Readiness | Listener or behavior |
| --- | --- | --- | --- |
| apid | /healthz | /readyz | Batch ops :9090. The candidatescontrol demo serves both on the API listener and checks the deletion marker for readiness. |
| apiddiff | — | — | Local comparison CLI |
| apidreplay | — | — | Test-only package: replays the recorded-Python W1 corpus against apid units |
| audiomerged | /healthz | /readyz | Opt-in worker. Ops port defaults to 9090. Readiness checks for drain only. |
| batchcompare | — | — | Offline comparison CLI |
| batchreplayd | — | — | Replay protocol only |
| batchshadowd | /health | /ready | Serve mode checks startup, dependencies and shutdown |
| gatewayd | /healthz | /readyz | Ops :9091. Proof configuration has no registered dependency checks. |
| gpufeed | — | — | Pod-local GPU feeder CLI (no HTTP listener; drives local Python workers over Unix socket) |
| jobd | /healthz (store ping) | — | A store failure also fails this check. No separate process probe. |
| internal | — | — | Shared command configuration and playback adapters. No executable or listener. |
| listend | /healthz | /readyz | :8080. /livez aliases liveness. Drain keeps liveness at 200 and flips readiness to 503. |
| maintd | — | — | One-shot maintenance job |
| pushd | /health | /ready | Readiness fails during drain |
| workerd | /healthz | /readyz | :8080. /health and /ready are aliases. Readiness checks the queue and shutdown. |

## Release matrix

| Target | Scrape | Logs | Drain and exit | Image |
| --- | --- | --- | --- | --- |
| workerd | :9090 /metrics | JSON plus default slog | 25s workers + up to 3s refund + 25s join, 0/1 | Dockerfile, static |
| listend | :8080 /metrics | JSON with severity and message | 80s then 8s HTTP overlapping <30s WS jitter, session wait, 0/1 | Dockerfile.listend, native CGO |
| apid batch | :9090 /metrics, also edge API route below | JSON + request_id, address on stdout | 0s delay + 10s API + 2s ops, 0/1 | Dockerfile.apid, static |
| gatewayd | :9091 /metrics | JSON + request_id | 5s delay + 30s API + 2s ops, 0/1 | absent |
| maintd messaging-cleanup | none, terminal log counts | JSON, text usage | 540s run + 10s drain then Stop, 0 success, 1 failure, 2 usage | absent |

## P0 before first prod traffic

- **Gateway is a proof build.** `cmd/gatewayd/config.go:72-93,119-134` requires
  loopback listeners, a loopback Firestore emulator and an HTTP provider stub.
  `cmd/gatewayd/main.go:68-89` gives startup 30s and fails on open/mount errors but
  registers no readiness dependencies. A 200 proves only that the shell isn't draining.
  Keep proof defaults isolated. Add a separately validated production mode with real
  project credentials, required caller/provider configuration, HTTPS provider and a
  bounded non-mutating Firestore check via AddReadiness before Serve. Never spend a
  provider request on a probe. No Redis or Postgres wiring.
- **Ingress cannot reach either loopback API directly.** `cmd/apid/main.go:47-49,74-80,121-151`
  and `cmd/gatewayd/config.go:28-32,68-80` reject wildcard listeners. EXPOSE does not
  change that. Use a same-instance ingress proxy listening on the platform port, forward
  only API traffic, and bridge private probes/scrapes separately. Require explicit apid
  mode and allowlist. Cloud Run startup must gate on readiness, not TCP accept. Keep
  worker controls private too (`cmd/workerd/http.go:64-73`). Assign distinct ports if
  sharing a network namespace with Python or other binaries.
- **Protect the relay scrape before routing ingress.** `cmd/listend/main.go:82-93`
  serves unauthenticated metrics on the WS listener, without a scrape concurrency cap.
  Allowlist WS routes at ingress and keep the chart scraper internal
  (`deploy/listend/templates/listend.yaml:52-61,123-130`). Use /healthz for liveness
  and /readyz for readiness.
- **Size termination before deploying.** Cloud Run sends SIGTERM and allows 10s before SIGKILL.
  Every Go unit deployed there must finish its entire drain, including finalizers,
  within 10s. The service defaults above exceed that window. Use GKE with measured headroom or implement a shorter
  platform-specific total deadline including cleanup. Do not count preStop twice.
  - Worker chart gives 35s with SHUTDOWN_SECONDS=25
    (`deploy/workerd/templates/deployment.yaml:21,64,118-127`). The two separate
    deadlines and refund can consume ~53s (`cmd/workerd/http.go:85-122`,
    `internal/queue/drain.go:68-88,105`). Raise grace to at least 60s and test with
    held leases. Stop routing before drain since HTTP shutdown follows worker drain.
  - Relay chart gives 120s (`deploy/listend/templates/listend.yaml:44`).
    `cmd/listend/main.go:25-30,95-129` and `cmd/listend/server.go:287-307` leave
    roughly 8s after preStop and worst relay jitter. HTTP Shutdown cannot join hijacked sockets.
    Test long sessions and bound relay cancellation before closing the shared model.
    On Cloud Run even an idle listener normally outlasts SIGKILL.
  - For apid allow >12s and gatewayd >37s plus proxy and cleanup time
    (`cmd/apid/batch.go:95-96`, `cmd/gatewayd/config.go:30-31`,
    `apix/serve.go:47-95` API and `apix/serve.go:37-85` gateway).
    Verify readiness fails first and long requests end before the grace expires.
- **Build the right target.** Neither gateway nor maintenance snapshot contains its
  own Dockerfile. The default `Dockerfile:18-24` starts workerd. Add dedicated static
  non-root entrypoints on those streams using `Dockerfile.apid:6-16` as template.
  Schedule `maintd messaging-cleanup` as a Job/CronJob, never as an HTTP service
  (`cmd/maintd/main.go:52-86`). Keep explicit exec-form entrypoints for signals.

## P1 before 100% cutover

### Probes, failure handling and shutdown

- **Fixed here.** Worker GET aliases share the original handlers
  (`cmd/workerd/http.go:16-41`). The relay chart uses the split probes in F3. Both pinned
  API shells could answer 200 if a dependency finished after drain started.
  Pick up main's second drain check in `apix/server.go:202-225` before shipping.
- **Worker readiness covers the queue only.** `cmd/workerd/main.go:22-64,78-136`
  checks config, opens PostgreSQL, checks exact schema and starts adapters/workers
  under a 30s startup context for store initialization. The 2s readiness check uses
  `internal/queue/migrate.go:103`. Keep chart probe timeout 3s. HTTP header/read/write/idle
  limits are 3/5/5/30s, read/write 35s with shared session intake
  (`cmd/workerd/http.go:44-74`). Gate enabled dependencies separately with
  `workerd preflight` (15s each, 45s overall, `cmd/workerd/preflight.go:19-20,197-201`,
  `cmd/workerd/preflight_probes.go:165-255`). No Redis readiness check.
- **Relay readiness is local.** `cmd/listend/config.go:18-43` rejects invalid origins,
  percentages and missing required model settings. `cmd/listend/main.go:131-179`
  constructs optional auth and loads the configured model before bind. Direct
  initialization can fall back to the proxy. Readiness probes neither the database
  nor the upstream. Header/idle limits 5/30s, Python handshake 5s per
  attempt (`cmd/listend/server.go:110-114,195-196`). Gate rollout with a synthetic Python
  handshake and alarm on failure independently of liveness.
- **API checks are sequential.** `cmd/apid/batch.go:66-126,132-156` validates selection,
  requires Redis for desktop or docs-backed units and opens Firestore for edge,
  updates or appscatalog. Startup context 30s, no Postgres. Redis PING and primary
  Firestore marker read get 2s each. Set probe timeout ≥5s. Check the separate flags
  database when required or monitor it independently. Client construction alone does
  not verify access (`internal/platform/docstore/docstore.go:104-130`). Both API shells
  use 3s header and 30s idle, no global write deadline. Set scrape timeouts externally.
  The demo-only candidatescontrol path instead shares /healthz and /readyz on API,
  checks Firestore for 2s, omits metrics and drains for 10s
  (`cmd/apid/main.go:144-158,196-244`). Exclude it from production manifests.
- **Maintenance cancellation is a failed run.** `cmd/maintd/config.go:38-45,70-76`
  permits 1–3600s. `cmd/maintd/messaging_cleanup.go:27,78-108,120-154,159-177`
  opens Firestore and Postgres, requires migrated schema, then admits and polls.
  No Redis. A signal cancels the workers' parent before detached Drain, despite
  `internal/queue/drain.go:65-67`. Drain failure only warns and Stop has no deadline.
  Use a live worker parent like `cmd/workerd/main.go:123-129,148-153`, propagate drain
  failure and test claim return under SIGTERM. Give the job more than run + drain +
  refund + close time. Alert on nonzero exit and missing terminal success.
- **Ops shutdown can hide failure.** In API `apix/serve.go:79-84` and gateway
  `apix/serve.go:69-74`, successful forced Close drops opsErr. Join opsErr alongside
  Close and test a stalled scrape. API shutdown timeout already propagates failure.

### Logs and metrics

- **Normalize at collection first.** `cmd/workerd/main.go:24-31`,
  `cmd/apid/main.go:32-39,147-150`, `cmd/gatewayd/main.go:35-42` and
  `cmd/maintd/main.go:60-86` emit JSON without Cloud Logging's message, severity
  or logging.googleapis.com/trace. Map msg to message and level to severity
  (WARN to WARNING), preserve time and original fields. Listend already emits these JSON keys
  on stderr. Parse worker global slog separately
  (`cmd/workerd/finalization_runtime.go:290`).
  Filter CLI stdout/usage separately. No common request ID outside apix.
- **Bound log fields.** Pinned shells pass unmatched request methods through
  `apix/pipeline.go:80,108`. This patch maps unknown methods to other in
  `apix/rules/logline.go:30-36,55-62`. Bring that fix into both streams.
  Request logs use generated request_id, route patterns and truncated HMAC tenant
  (`apix/pipeline.go:339-382`). Treat hashes as pseudonymous. No direct bearer,
  body or raw UID logging found in reviewed request paths. This is not a guarantee
  about SDKs or startup errors. The four service mains above stringify propagated
  errors, including relay model file paths (`cmd/listend/main.go:157-170`).
  Use closed startup reasons and sentinel redaction tests before adding correlation.
  Maintenance already uses reasonOf (`cmd/maintd/main.go:101-114`).
- **Avoid duplicate series.** The apid edge unit also mounts /v1/health and
  bearer-protected GET /metrics (401 on missing/invalid secret) on the API port
  (`internal/api/edge/routes.go:23-36`, `internal/api/edge/hash.go:41-48`,
  `cmd/apid/registry.go:61-62`). Scrape only ops. Gateway's MetricsSecret comment
  (`internal/api/gateway/ports.go:72`) does not protect ops. Both shells expose
  GET /metrics with two concurrent gathers allowed (`apix/server.go:192-198`).
  Keep job, instance and service labels when aggregating shared omi_api_* families.
- **Gateway naming.** Rename gatewayd_provider_close_errors_total,
  gatewayd_requests_total and gatewayd_ledger_attempts_total with omi_ prefix
  (`cmd/gatewayd/ports.go:45-70`) or supply recording rules. Route/reason and
  delivery are finite. Do not add gateway outcomes to shell request counts.

## P2 polish and verification evidence

- No duplicate collector names found within a process. Private registries isolate
  the same API names. `apix/metrics.go:34-65` checks registration and bounds methods,
  patterns, status classes and reasons. Request series budgets are 10,000 and 500
  (`cmd/apid/batch.go:27`, `cmd/gatewayd/config.go:32`). Worker counters use _total,
  durations _seconds and unknown fallbacks (`cmd/workerd/metrics.go:29-105,128-143,167-171`).
  Two gathers max, 2s DB collector contexts. Also retain session and billing dimensions
  (`cmd/workerd/session_runtime.go:105-134`, `cmd/workerd/finalization_firestore_metrics.go:12-26`).
  Relay has bounded admission, refusal and close counters, optional shadow outcomes,
  plus standard go_* and process_* (`cmd/listend/main.go:134-142`,
  `internal/adapters/firebaseauth/shadow.go:130-147`). Maintenance reports counts
  via logs only. Derive a success/freshness metric without tick as a label.
- Preserve single-owner close. Queue delegates to two pools
  (`internal/queue/store.go:122-125`), Silero clears its pointer after serial close
  (`internal/adapters/silero/engine_cgo.go:26-31`). Firestore delegates without a
  once guard (`internal/platform/docstore/docstore.go:133-138`). Keep one deferred
  closer per client (`cmd/apid/batch.go:40-59`, `cmd/gatewayd/main.go:75`,
  `cmd/maintd/messaging_cleanup.go:84-90,111-115`, `cmd/workerd/main.go:91-104`).
  Pinned apid Redis Close tolerates serial repeats but races concurrent callers
  (`internal/platform/redisx/redisx.go:107-122`). Retain main's pool lock at
  `internal/platform/redisx/redisx.go:111-121` when integrating.
- Verify that `go list -deps ./cmd/... | grep -x testing` prints nothing.
  Worker and API static images use UID/GID 65532 (`Dockerfile`, `Dockerfile.apid`).
  Build the relay from repository root as described in F2 and smoke-test the native image.
- Empty-environment executions confirmed service exit 1, maintenance usage 2 and
  maintenance configuration 1. Race tests cover the changed packages. Image builds,
  live cloud termination, production IAM and end-to-end log ingestion remain unverified.
