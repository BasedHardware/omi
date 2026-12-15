# Dark apid

The Deployment starts at zero replicas. A selectorless ClusterIP reserves a
private name. No route or pod endpoint is published, even on scale-up.
Positive replicas require an immutable image digest and a Redis for the
read-only desktop unit's readiness check (`redisHost`, default placeholder
`redis-dark`, at `redisPort`, default 6379). The dark chart admits only the desktop unit; an
enabled canary admits `canary.allowlist` (below). The tag is only for zero-replica renders.

The API and ops listeners bind to loopback ports 8080 and 9090. Kubelet runs
the binary's own `--probe` command inside the container. The 35-second grace
covers HTTP shutdown and the final ops shutdown. `trafficEnabled` stays false:
the only traffic admission is the canary below. To return to dark idle, set
`replicaCount=0`.

## Update-policy canary

The first Go API route is `GET /v2/desktop/update-policy` on `api.omi.me`. It
is off in chart defaults (`canary.enabled: false`, `canary.weight: 0`), and
the chart refuses any other method or path, a weight outside 0, 1, 10, 50 and
100, or a positive weight while disabled (`test_canary.py`).

`canary.enabled=true` requires at least two pinned replicas, a NEG name, an
existing Kubernetes service account with read access to
`desktop_update_policy/current` and the flag store, the primary Firestore
project and database (prod `based-hardware` / `omi-uc1`; apid refuses any
other prod database at startup), and the flag store project and database
(prod `based-hardware` / `omi-flags`). The flag store feeds the
`maintenance_notice` overlay that Python applies on this route; seed an active
notice in the parity cohort. It also requires a real Redis: the chart refuses the `redis-dark` placeholder
unless `redisHostConfigMap` (or another `redisHost`) is set. It then:

- serves `--mode=read-only --allowlist=<canary.allowlist>` on `0.0.0.0:8080`
  (default `desktop,updates`; only read-only mode may leave loopback; ops stays on loopback);
- gives the Service a selector and a standalone NEG annotation;
- renders `<release>-canary-route`, the declared stage and revision.

Enabling sends no traffic. Only the api.omi.me URL map routes requests, and
only `canary.py plan` changes it, one stage at a time behind the map
fingerprint. The path rule matches all methods. apid mounts only GET and
handles CORS preflights before routing.

### Prod wiring

The prod release is `prod-omi-apid` in `prod-omi-backend`, publishing the NEG
`prod-apid-neg`; the load balancer health check is `prod-apid-healthcheck`.
It uses the backend's existing Redis, so there is no new Redis to provision,
and wires it the way the other `prod-omi-backend` pods do (`pusher`,
`llm-gateway`, `backend-listen`):

```yaml
redisHostConfigMap: {name: prod-omi-backend-config, key: REDIS_DB_HOST}
redisPasswordSecret: {name: prod-omi-backend-secrets, key: REDIS_DB_PASSWORD}
redisPort: "13151"  # literal in every prod chart; the ConfigMap has no port key
```

`values-prod.yaml` carries that wiring at two replicas with the canary enabled at
weight 0, and loads waves 2A to 2C (below). Release installs it only through
`.github/workflows/gcp_backend.yml`:

1. `mode=apid-image-only` builds `Dockerfile.apid` for linux/amd64 from the admitted
   SHA and pushes `gcr.io/based-hardware/apid` (`<sha7>` and a `tree-v1-<tree20>` tag
   reused while `backend-go/` is unchanged). The run summary names the digest.
2. `mode=apid-install` with `apid_digest` checks that the image carries the admitted
   revision or backend-go tree and that the `prod-omi-apid` account exists, then runs
   `helm upgrade --install prod-omi-apid` with `--set canary.weight=0
   --set trafficEnabled=false` after `values-prod.yaml`, and verifies 2/2 ready pods
   on that digest and the `prod-apid-neg` annotation. It changes no URL-map rule.
3. `mode=apid-rollback` with `apid_helm_revision` restores an earlier weight-0 revision.

Both run as a rolling update under live traffic (ruling `event:ev-df168545de37282ef240`,
2026-12-14T22:35Z). The Deployment rolls with `maxUnavailable: 0, maxSurge: 1`, and a new pod
takes traffic only once Ready. Readiness requires Redis and Firestore to be reachable, and
apid mounts every allowlisted unit before it listens, so a unit that cannot build never becomes
Ready. The PodDisruptionBudget keeps one pod. After the roll the job reads the running pods. Every
live pod must be Ready, on the release's image digest (`status.containerStatuses[].imageID`) and
the release's allowlist. On an install, Helm `--rollback-on-failure --wait` reverts a roll that
never becomes Ready, and a failed pod check restores the prior revision (a first install has none
to restore). A rollback runs `helm rollback --wait` only: if it fails, the old pods keep serving
under `maxUnavailable: 0`, the job fails, and Release dispatches the next step itself.

The one refusal (`wave_plan.py guard`, run before the Helm write) is physical. The release about
to run, the rendered chart for an install or the stored manifest for a rollback, must load every
unit that a live URL-map rule routes to apid. update-policy needs `updates`, and a wave at 10 or
100 needs its route units. It also refuses an apid rule that matches no reviewed stage, since
the units that rule needs are unknown. To drop a routed unit, first plan its routes to 0.

Install and rollback hold `prod-train`; the image publish does not.

Firestore access is read-only. The canary route reads
`desktop_update_policy/current` in `based-hardware` / `omi-uc1` and the
`omi_flags` collection (for `maintenance_notice`) in `based-hardware` /
`omi-flags`. The loaded `updates` unit may also read `desktop_update_channels`,
`desktop_release_manifests`, `desktop_preview_pointers` and
`desktop_preview_manifests`, but the URL map routes no other path to apid.
Redis serves the readiness check; any `updates` cache entries use Python's own
`cache:` keys (`internal/adapters/updatesstore/README.md`).

### Rate limits follow the incumbent's boost

Python serves `max(1, int(base × RATE_LIMIT_BOOST))` for every policy outside its exempt list
(`backend/utils/rate_limit_config.py`, `get_effective_limit`). The prod `backend` runs
`RATE_LIMIT_BOOST=100`, with `RATE_LIMIT_BOOST_EXEMPT` and `RATE_LIMIT_SHADOW_MODE` unset
(revision `backend-p715f3b8-04994`, read at `ro-prod` 2026-12-15T04:40Z). apid takes the boost
as a typed flag, never from the environment: the chart's `rateLimitBoost` becomes
`--rate-limit-boost`. `values-prod.yaml` sets it to 100. At 1 (apid's default) the chart omits
the flag. The exempt list is compiled in, copied from Python's default; `cmd/apid`'s
`TestBoostExemptIsPythonsDefault` fails when Python's list changes. Both services charge the
same `rl:{policy}:{uid}` counters, so a split route never doubles anyone's allowance.

Install order: an apid binary older than `--rate-limit-boost` rejects the flag and exits, so
the install rolls back. Run the image-only step at this change's merge SHA or later before an
`apid-install` with `rateLimitBoost` other than 1.

### Prerequisites, each separately approved

1. Workload Identity binding for the service account: IAM, David's approval.
2. LB operator creates the NEG backend service
   `custom-domains-api-omi-me-apid-49a4-be` with the API Cloud Armor policy,
   full request logging and an HTTP health check on `/health` port 8080
   (the desktop unit's fixed answer, no store read).
3. Release names the deployer and the 1% window; the receipt-wait runbook's
   operator commands apply with `canary.py plan` in place of its planner.

### Stages and rollback

`omi-deployer` steps `0 → 1 → 10 → 50 → 100`. Each step: read the live map,
`python3 canary.py plan MAP.json --from-weight F --to-weight T`, apply the
patch, set `canary.weight=T`. After each window it runs
`python3 canary.py gate OBS.json --revision <omi_image_revision> --weight T`.
The observation covers one window for exactly one apid revision, split into
the canary and incumbent arms by backend service:

| Check | Limit (`canary.json`) |
| --- | --- |
| 5xx share | ≤ 0.1%, and ≤ incumbent + 0.05 points |
| p99 latency | ≤ 1000 ms and ≤ max(1.25 × incumbent, incumbent + 50 ms) |
| Parity (body and headers against Python, `scripts/parity`) | 0 mismatches; `Content-Type: application/json` |
| Non-GET on the canary arm | 405, with an exception for OPTIONS at 200 or 400 |
| Data | ≥ 60 min, ≥ 300 canary requests, ≥ 1 parity sample, else HOLD |

From that same load-balancer window, supply
`canary.non_get` as `{"requests": 5, "status_405": 3, "options_status_200_or_400": 2}`.
Count every non-GET request in `requests` and every non-GET 405 in `status_405`.
For `options_status_200_or_400`, count only entries with
`httpRequest.requestMethod = "OPTIONS"` and `httpRequest.status` equal to 200
or 400. Include the field with a zero count when there are no such entries.
The gate uses this count for preflights. Plain OPTIONS reaching the router
must return 405. The arm-wide request, 5xx and latency measurements still
include preflights.

At 100% the incumbent arm is empty, so the observation carries `baseline`: the
incumbent's 5xx count, requests and p99 from the last 50% window. Without one,
relative checks cannot run and the gate HOLDs; absolute limits still roll back.
`ADVANCE` names the next stage, `SERVING` means 100% passed. Any breach returns
`ROLLBACK` to weight 0, even on thin data. The inverse from any stage is
`plan --to-weight 0`, which removes the rule so requests fall back to `backend`
at once. The planner verifies that destination at every stage.
`canary.enabled=false` afterwards removes the NEG endpoints.

### Python handler deletion readiness

Once 100% has passed a full gate window and one more day without rollback,
delete `get_desktop_update_policy_endpoint` (`@router.get("/v2/desktop/update-policy")`)
in `backend/routers/updates.py`, with its `DesktopUpdatePolicyResponse` model
and tests in `backend/tests/unit/test_desktop_updates.py`. Keep
`database/desktop_update_policy.py` while other callers use it. Until then the
Python handler is the inverse and must stay deployable.

## Domain-unit waves

Ruling `event:ev-73f94d3ea8b259915710` (David, 2026-12-14T21:16Z): low-QPS read-only routes
fast-track `10% for 1h, clean -> 100%`, batched by domain unit instead of one route through
four stages. `waves.json` is the contract and `wave_plan.py` stages it (`test_wave_plan.py`).
update-policy keeps its own `canary.py` stages, and no wave may take its path.

### Why most of the 110 cannot move yet

`cmd/apid --dump-routes --mode=read-only` admits 110 routes from 18 units: 7 whole units and 11
mixed ones. The api.omi.me matcher is path-rule only (`canary.py` refuses `routeRules`). A path
rule matches **every method** and either an exact path or a trailing `/*`. A path joins a wave
only if Python serves exactly the wave's methods there, so a write never reaches read-only apid,
and a templated route moves only through a `/*` that holds nothing else. `wave_plan.py audit`
checks both against fresh dumps.

| Disposition | Routes |
| --- | ---: |
| Wave 2A | 10 |
| Wave 2B | 32 |
| Wave 2C | 7 |
| update-policy canary (`canary.py`) | 1 |
| 2D, POST compatibility routes (need a POST-aware gate) | 10 |
| Held: Python serves writes on the same path | 24 |
| Held: templated, and its `/*` prefix holds other Python routes | 10 |
| Held: `appscatalog` refuses the incumbent's `OMI_PLUGIN_TRANSPORT_JSON` (`ErrPluginTransportSet`) | 12 |
| Never routed: `/`, `/health`, `/ready`, `/metrics` | 4 |
| **Total** | **110** |

The two held groups of 34 need a different matcher. Options are `routeRules` with
`pathTemplateMatch` plus a method match, or a Go port of the writes. That needs a separate
design and is not in this rail.

### Waves

Each wave lists its whole cumulative `canary.allowlist`, and each is one path rule.

| Wave | Units added to the allowlist | Routes | URL-map paths |
| --- | --- | ---: | --- |
| 2A | none (`desktop`, `updates` already load) | 10 | `/v2/firmware/{latest,stable,version}`, `/v2/desktop/appcast.xml`, `/v2/desktop/download/{latest,beta,windows}`, `/v2/desktop/update-feed/windows`, `/.well-known/apple-developer-domain-association.txt`, `/v2/agent/status` |
| 2B | `edge`, `entitlements`, `goals`, `insights`, `staged-tasks`, `users`, `action-items`, `user-content`, `telemetry` | 32 | edge: `/v1/health` (GET, HEAD), `/v1/static-map`, `/v1/jit/knowledge-ledger/{prompt,mirror}-snapshot`, `/v1/jit/rollout-decision`, `/v1/jit/trigger-snapshot`, `/v1/proactivity/feed`, `/v1/flags`, `/v1/trends`, `/v1/frame-requests/temporary/*`; updates: `/v2/desktop/releases/*`; entitlements: `/v1/users/me/{paywall,trial,usage}`, `/v1/users/me/llm-usage/{top-features,total}`; goals: `/v1/goals/all`, `/v1/goals/canonical/list`, `/v1/daily-score`, `/v1/scores`; insights: `/v1/knowledge-graph/canonical`; staged-tasks: `/v1/candidates/control`; users: `/v1/users/profile`, `/v1/users/available-languages`; action-items: `/v1/action-items/shared/*`; user-content: `/v1/daily-summaries/*`; telemetry: `/v1/announcements/{changelogs,features,general,all}`, `/v1/telemetry/client/aggregates` |
| 2C | `review`, `chat-sessions`, `conversations` | 7 | `/v1/entities`, `/v1/review/open-loops`, `/v1/review/changes`, `/v2/desktop/messages/reconcile`, `/v1/users/stats/chat-messages`, `/v1/conversations/count`, `/v1/conversations/hidden-noise-counts` |

### Prerequisites per wave

`apid-runtime@based-hardware.iam.gserviceaccount.com` holds two conditioned custom roles.
`apidFirestoreGet` applies on `omi-uc1`: `datastore.entities.get`, plus `datastore.entities.list`
added 2026-12-14T22:37Z for 2B (ruling `event:ev-df168545de37282ef240`).
`apidFlagsRead` (`datastore.entities.get`, `datastore.entities.list`) applies on `omi-flags`.
Firestore IAM is per database, not per collection.
Every secret below is an existing key of the `prod-omi-backend-secrets` Secret, which the
incumbent Cloud Run `backend` also reads. The chart accepts only these names (`canary.secretEnv`,
`canary.env`).

| Wave | IAM | Env | Why |
| --- | --- | --- | --- |
| 2A | none | `GITHUB_TOKEN` (secret ref) | Firmware and desktop feeds refresh GitHub release lists on a shared Redis cache miss. Without the token the anonymous GitHub limit applies. The pointers, manifests and update policy are single-document gets. |
| 2B | `datastore.entities.list` on `omi-uc1` (added, above) | 2A, plus `ADMIN_KEY` (secret ref), `ADMIN_KEY_AUTH_ENABLED=true`, `GOOGLE_MAPS_API_KEY` (secret ref), `MOBILE_BATCH_UPLOAD_HOLD_IOS_MIN_BUILD=1683` | Tenant routes run queries in read-only transactions, and trends and announcements scan. Firebase routes also accept Python's `<ADMIN_KEY><uid>` form (the parity harness's principal), and Python enables it when the variable is unset. Go needs the literal `true`; David approved it for prod-omi-apid in the same ruling. Three routes accept only the admin key. `static-map` calls Google Maps. The two literals are the incumbent's values. |
| 2C | as 2B | 2B, plus `ENCRYPTION_SECRET` (secret ref), `REVIEW_SURFACE_MODE=on` | These units decrypt user content; the chart refuses them without the key. |

Firebase ID tokens need nothing new. Every unit except desktop opens Firestore, which installs
the Firebase verifier for `FIRESTORE_PROJECT` against Google's published keys. The production
build reads no fixture JWKS. Each authenticated request also reads its `account_deletions`
marker, a get.

### Activating a wave

1. On the admitted SHA, from `backend-go`, run
   `go run ./cmd/apid --dump-routes --mode=read-only > apid.json`. Dump the FastAPI routes of
   `backend/main.py` as `[{"method", "path"}]` with `OMI_ROLE=all` under the hermetic bootstrap
   in `backend/scripts/export_openapi.py`. Then run `python3 wave_plan.py audit apid.json python.json`.
   It must say `clean`. The `shadowed` lines are Python templates that read a literal wave path
   as an id: today the PUT and DELETE announcement handlers, PATCH and DELETE goals, and DELETE
   conversations, 12 lines in all. apid answers those nonsense requests 405 where Python looks up
   the id. Review them; they do not block.
2. `values-prod.yaml` already loads waves 2A to 2C (`python3 wave_plan.py values --wave 2C`),
   installed like any apid release, while update-policy serves. Loading units routes nothing. On
   2026-12-14 the production build booted dark with all 14 units, exactly this env and placeholder
   secrets, against the Firestore emulator and Redis. `/readyz` answered 200. A later wave needs
   only the map stages below.
3. `omi-deployer` steps the map one stage at a time:
   `python3 wave_plan.py plan MAP.json --wave 2A --from-weight 0 --to-weight 10`, then `10 -> 100`.
   The plan refuses a skipped stage, drift, and a live rule that already names a wave path or sits
   under a wave `/*`. It also refuses any wave path that does not fall through to `backend`.
   `/v4/listen`, `/v2/sync-local-files/*` and other services' rules are never touched.
4. After each window run `python3 wave_plan.py gate OBS.json --wave 2A --revision <rev> --weight 10`.
   The observation is `canary.py`'s shape with `"wave": "2A"` in place of `path`. It also carries
   `parity.routes_sampled` (`"GET <pattern>"` strings) and `canary.non_get.status_404` (a non-GET
request under a wave `/*` that neither service mounts). The limits are `canary.json`'s, except that
   the content type is left to parity, because a wave mixes XML, redirects and JSON. Here
   `non_get` counts methods other than GET and HEAD. Every GET route needs a parity sample, else
   HOLD. Any breach returns `ROLLBACK`; the inverse from any stage is `plan --to-weight 0`.

Installs and rollbacks roll under live traffic (Prod wiring, above). They refuse only a release
that would drop a unit a live route still needs.
