# Dark apid

The Deployment starts at zero replicas. A selectorless ClusterIP reserves a
private name. No route or pod endpoint is published, even on scale-up.
Positive replicas require an immutable image digest and a Redis for the
read-only desktop unit's readiness check (`redisHost`, default placeholder
`redis-dark`, at `redisPort`, default 6379). The dark chart admits only the desktop unit; an
enabled canary admits `canary.allowlist` (below). The tag is only for zero-replica renders.

The API and ops listeners bind to loopback ports 8080 and 9090. Kubelet runs
the binary's own `--probe` command inside the container. With
`podMonitoring.enabled` (prod), ops binds `0.0.0.0:9090` instead (it serves
`/healthz`, `/readyz` and `/metrics`, and the Service never publishes it), and a Managed Prometheus
`PodMonitoring` scrapes `/metrics` every 15 s, labelled `service_name` and `revision` like
workerd and pushd: six production pods, one target each. The 45-second grace
covers the 25-second preStop, HTTP shutdown and the final ops shutdown. `trafficEnabled` stays false:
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
  (default `desktop,updates`; with `user-migration` the chart selects [route-scoped mode](#user-migration));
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

`values-prod.yaml` carries that wiring at six replicas with the canary enabled at
weight 0, and loads waves 2A to 2C (below). Release installs it only through
`.github/workflows/gcp_backend.yml`:

1. `mode=apid-image-only` builds `Dockerfile.apid` for linux/amd64 from the admitted
   SHA and pushes `gcr.io/based-hardware/apid` (`<sha7>` and a `tree-v1-<tree20>` tag
   reused while `backend-go/` is unchanged). The run summary names the digest.
2. `mode=apid-install` with `apid_digest` checks that the image carries the admitted
   revision or backend-go tree and that the `prod-omi-apid` account exists, then runs
   `helm upgrade --install prod-omi-apid` with `--set canary.weight=0
   --set trafficEnabled=false` after `values-prod.yaml`, and verifies 6/6 ready pods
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

### Environment parity

apid must read what the Python service it takes a route from reads. A variable Python has in
production and apid does not fails silently: the route answers from Go's default. `env_parity.py`
refuses that before a ramp. `env_reads.py` finds the variables each unit can read from the Go
source, and the gate compares them with the composed `prod.overlay.yaml`, `ops/prod.yaml` and
`ops/live_only.yaml` on one side, and `values-prod.yaml` and the template's name lists on the other.

```bash
python3 env_parity.py --route "GET /v3/speech-profile"   # before adding a route to waves.json
python3 env_parity.py --unit speakers                    # what a unit can read, and where
python3 env_parity.py --generate                         # after the Python overlay changes
```

`make check` and the `apid-production-env` check run `--check` over every `waves.json` wave that is
not `blocked`. `wave_plan.py` and other callers can use `check_route_env_parity(routes)`, which
returns the findings and is empty when the routes may move.

- The block between the markers in `values-prod.yaml` is generated from the Python overlay. Change
  the overlay, run `--generate`, and give the last `waves.json` wave the same value. The settings
  below the block are apid's own.
- To clear a finding, add the variable to `shared` in `env_parity.json` and to the template's
  `$envNames`, then run `--generate`. A value only Cloud Run holds must first move into the overlay.
- If the route does not need the variable, add an exemption with the route and the reason. An
  exemption no live route needs fails the check.
- A route Python records activity on needs `APID_READONLY_ACTIVITY=on`, a place in the mounted
  routes file, or an exemption after the accounting under [Prerequisites per wave](#prerequisites-per-wave).

The scan covers names, not meaning. It does not see IAM grants, a Go default that differs from
Python's when both leave a variable unset, or a live-only value that changes on Cloud Run.
`wave_plan.py drift` reads the serving revision for those a wave names.

### Prerequisites, each separately approved

1. Workload Identity binding for the service account: IAM, David's approval.
2. LB operator creates the NEG backend service
   `custom-domains-api-omi-me-apid-49a4-be` with the API Cloud Armor policy,
   full request logging and an HTTP health check on `/health` port 8080
   (the desktop unit's fixed answer, no store read).
3. Release names the deployer and the 1% window; the receipt-wait runbook's
   operator commands apply with `canary.py plan` in place of its planner.

### Stages and rollback

What happened: update-policy went to 100% by `urlMaps.patch` on 2026-12-14 between 21:50 and
21:51Z. No gate observation was taken at any stage, because no collector existed then. The
procedure below is the intended one; `wave_observe.py` (Domain-unit waves) now builds the
status-level part of its observation from load-balancer logs.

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
| Data | ≥ 15 min (`ruling: R-20261215-01`), ≥ 300 canary requests, ≥ 1 parity sample, else HOLD |

From that same load-balancer window, supply
`canary.non_get` as `{"requests": 5, "status_405": 3, "options_status_200_or_400": 2}`.
Count every non-GET request in `requests` and every non-GET 405 in `status_405`.
For `options_status_200_or_400`, count only entries with
`httpRequest.requestMethod = "OPTIONS"` and `httpRequest.status` equal to 200
or 400. Include the field with a zero count when there are no such entries.
The gate uses this count for preflights. Plain OPTIONS reaching the router
must return 405. The arm-wide request, 5xx and latency measurements still
include preflights.

At 100% the incumbent arm holds at most a few leftover requests, so the gate compares against
`baseline`, carried in the observation: the incumbent's 5xx count, requests and p99 from the last
50% window. Without one and with an empty incumbent arm, relative checks cannot run and the gate
HOLDs; absolute limits still roll back.
`ADVANCE` names the next stage, `SERVING` means 100% passed. Any breach returns
`ROLLBACK` to weight 0, even on thin data. The inverse from any stage is
`plan --to-weight 0`, which removes the rule so requests fall back to `backend`
at once. The planner verifies that destination at every stage.
`canary.enabled=false` afterwards removes the NEG endpoints.

### Graduated routes

A graduated route's Python handler is deleted, so apid is its only backend
(`ruling: R-20261222-01`). `waves.json` marks each one `"graduated": true`; `canary.json`
marks update-policy. A route graduates in the PR that deletes its handler, after 100% has run
2 h clean (`ruling: R-20261215-01`).

- There is no inverse to Python. `wave_plan.py plan` and `canary.py plan` refuse
  `--to-weight` below 100 for a graduated route and for a wave that holds one. Roll back apid
  (the previous image), or revert the deletion and deploy `backend` before moving the map.
- A wave is one URL-map rule, so waves 2A, 2B, 2C, 2D and 2E also lose the planner inverse for
  their other routes until the graduated ones have a rule of their own. A `gate` `ROLLBACK`
  on those waves cannot be planned.
- `wave_plan.py restore` (back to the pre-conversion map) refuses a saved map that would send
  a graduated route to a Python that no longer serves it.
- Their app-client contract lives in `backend/scripts/openapi_go_app_client.json`. A contract
  change is made there and in Go.
- The dev project's own Python backend and local Python return 404 or 405 for these routes.
  The public api.omiapi.com host forwards to the production load balancer.
- Wave 2B `GET /v1/candidates/control` and `GET /v1/static-map` graduated on `2026-12-30`
  (`SCA-10339` comment `01a2c867-16db-7574-a254-da002e67e9b9`): `6/6` ready `apid` pods serving
  `1d988d65ba64` (`sha256:3368fcd9030b1df7a64cd9c35921ddef382a77c3e044364125e06df0257a47ed`,
  including `#31632`) ran cleanly at 100% for over 4 hours (`2026-12-30T15:00Z`–`19:22Z`,
  exceeding the 2 h Tier-1 window) with zero `5xx` responses (`p99 = 100 ms` on
  `/v1/candidates/control`, `p99 = 900 ms` on `/v1/static-map`, well within Wave 2B's
  `20000 ms` SLO) and zero matching `GET` requests on Cloud Run `backend`.
- On 2026-12-31 (SCA-10339), four more GETs graduated. The live URL map sent them
  directly to apid at priorities 110 and 190. Its last recorded change was 2026-12-26.
  All six ready pods reported `sha256:901d1c5dfefcc605aeaf5fb85742fd8c21d1b9cbfb2155f55cb5ae4ccfd67414`
  at 06:29 UTC. Cloud Run `backend` logged no matching GETs from 02:00 to 06:25 UTC.
  For the 72 hours ending at 06:25 UTC, apid had no observed 5xx on these routes.
  Wave 2B p99 was 49.75 ms for `/v1/goals/canonical/list` and 472.5 ms for
  `/v1/daily-summaries/{summary_id}/shared` (20,000 ms cap). Wave 2E p99 was
  92.5 ms for `/v1/goals/{goal_id}` and 49.65 ms for `/v2/chat-sessions/{session_id}`
  (1,000 ms cap). Only the shared recap had a sample in the final four hours (p99 99.5 ms).
- Wave 2D `POST /v1/action-items/restore-legacy-conversation-items` graduated on
  `2026-12-31` (SCA-10339). The Go handler validates the query and returns the same inert
  receipt. From `2026-12-28T05:45Z` to `2026-12-31T06:45Z`, apid recorded zero `5xx`
  responses and p95/p99 of 5 ms (1,000 ms cap). Cloud Run recorded no matching requests
  on `backend` or `desktop-backend`. At readback the rule sent 100% to apid, with 6/6
  ready on `63253c49980f` (`sha256:901d1c5dfefcc605aeaf5fb85742fd8c21d1b9cbfb2155f55cb5ae4ccfd67414`).
  The previous image (`1eff1700b5f5`) passed the live map's rollback guard.
- Wave 2B `GET /v1/action-items/shared/{token}` (SCA-10339): the production URL map sent
  the preview directly to apid. In the 72 hours ending `2026-12-31T07:00Z`, apid recorded
  no `5xx` responses and p95/p99 were 160/232 ms (p99 limit 20000 ms). Cloud Logging
  showed no matching Cloud Run `backend` GETs from `2026-12-28T06:00Z` through that cutoff.
  Python still creates and accepts shares. The separate desktop deprecation handler returns 410.

## Domain-unit waves

Ruling `event:ev-73f94d3ea8b259915710` (David, 2026-12-14T21:16Z): low-QPS read-only routes
fast-track `10% for 1h, clean -> 100%`, batched by domain unit instead of one route through
four stages. `ruling: R-20261215-01` (2026-12-15) cut that window to 15 minutes plus the wave's
request minimum. `waves.json` is the contract and `wave_plan.py` stages it (`test_wave_plan.py`).
update-policy keeps its own `canary.py` stages, and no wave may take its path.

### Where the 110 stand

`cmd/apid --dump-routes --mode=read-only` admits 110 routes from 18 units: 7 whole units and 11
mixed ones.

| Disposition | Routes |
| --- | ---: |
| Wave 2A | 10 |
| Wave 2B | 30 |
| Wave 2C | 3 |
| Out of 2B and 2C until Go matches Python (`/v1/conversations/count`, `/hidden-noise-counts`, `/v1/knowledge-graph/canonical`, `/v2/desktop/messages/reconcile`, `/v1/review/open-loops`, `/v1/telemetry/client/aggregates`) | 6 |
| update-policy canary (`canary.py`) | 1 |
| Wave 2D (POST compatibility routes) | 9 |
| Movable once api.omi.me runs on route rules, in a later PR (same-path writes, templated paths, incl. `POST /v3/memories/{memory_id}/use`) | 35 |
| Held: `appscatalog` refuses the incumbent's `OMI_PLUGIN_TRANSPORT_JSON` (`ErrPluginTransportSet`) | 12 |
| Never routed: `/`, `/health`, `/ready`, `/metrics` | 4 |
| **Total** | **110** |

A path rule matches every method, so on path rules a path could join a wave only if Python
served exactly the wave's methods there. Route rules (next section) give each method its own
matchRule, so that limit, and the two hold categories it created, go away.

## Method-aware route rules on api.omi.me

Ruling (David, 2026-12-14T23:12Z): api.omi.me moves to route rules (option A of
`omi-knowledge-base/projects/backend-target-architecture/apid-routing-beyond-path-rules-2026-12-14.md`).
Python `backend` stays the default. Release applies a one-time conversion; this directory only
builds and checks it (`urlmap.py`, `test_urlmap.py`).

- **Matcher modes.** `canary.py` and `wave_plan.py` read either mode. On path rules they behave
  as before. On route rules a managed apid rule is one rule at a fixed priority with a fixed
  description: update-policy is `10` / `apid update-policy`, and wave *n* is `100 + 10n` /
  `apid wave <name>`. It holds one matchRule per (method, path), and the method is an
  `exactMatch` on `:method`. HEAD moves only where apid mounts it (the wave lists it), and
  OPTIONS never moves, so preflights stay on Python. Paths are written `fullPathMatch` for an
  exact path and `prefixMatch` for `prefix*`, at any character (for example
  `/v2/sync-local-files/bp_go_*`); path rules cannot express the latter, and refuse it. A plan
  refuses any change that would move a request outside its own paths. It also refuses a rule that
  does not otherwise reach `backend`, a priority clash and drift. A rule carried by the conversion
  keeps its method-agnostic form until its next plan, which emits the method-scoped form.
- **Audit.** Every wave (method, path) must be mounted read-only in apid and served by Python. A
  prefix may capture no other Python route of a wave method, matched as Starlette templates
  (`{id}` is one segment, `{p:path}` the rest). `path_rule_unsafe` lists literal siblings of
  another method on a wave path. A path rule would move them, so that wave waits for route rules;
  2A to 2C list none. The old `shadowed` lines are gone: on route rules a template that reads a
  literal wave path as an id keeps its other methods on Python.
- **Convert.** `python3 wave_plan.py convert URLMAP.json` emits the whole map, changed only in
  path matcher `api-omi-me` and the api.omi.me `tests`. The `describe` output-only fields (`kind`,
  `id`, `selfLink`, `creationTimestamp`) are dropped because `validate` refuses them; the
  `fingerprint` is kept so the write is fenced (Write path, below). Each apid path rule keeps its current target at
  its managed priority. Every other path becomes one route rule (exact paths first, then
  prefixes longest first, from priority 100000 in steps of 10). The `/*` rule that only repeats
  the default is dropped. One test covers each path predicate that every method sends to one plain
  service, plus the default. Weighted rules and `:method`-scoped apid rules have no single expected
  service and are left to the dry diff. The cap is 100 tests per map.
- **Plans keep the tests true.** Google rejects a URL-map update whose tests fail. On route rules
  every `canary.py plan` and `wave_plan.py plan`, forward or inverse, emits `tests` beside
  `pathMatchers`: other hosts' tests as they are live, api.omi.me's regenerated for the planned
  matcher. The update-policy inverse on the converted map drops its test with its rule.
- **Dry diff.** `python3 wave_plan.py diff BEFORE.json AFTER.json --apid apid.json --python
  python.json` resolves every method (GET, HEAD, POST, PUT, PATCH, DELETE, OPTIONS) on samples:
  each rule's paths in both maps, each apid and Python route, each wave path, `/` and an unmatched
  path. It fails if any request changes backend, if the maps differ outside `api-omi-me` and its
  tests, or if an api.omi.me test disagrees with the converted matcher for any method. Both modes
  match the path without its query string or fragment, as the load balancer does. It prints rule and predicate
  counts against the limits: 1,000 rules, 1,000 predicates (header and query matches count),
  100 `pathTemplateMatch` per matcher and 100 tests per map.
- **URL-map tests and methods.** The URL-map reference (2026-12-14) gives `tests[]` a `headers`
  list of `{name, value}`. It does not say whether a pseudo-header such as `:method` is honoured
  there, while `headerMatches[].headerName` documents `:method` explicitly. The generated tests
  therefore assert host and path only, and the dry diff is the proof for method cases.
- **Query and header predicates (route rules only; no wave uses them yet).** A wave route may
  carry `queryParameterMatches` and `headerMatches` in the URL-map form, each with exactly one of
  `exactMatch`, `regexMatch` (RE2) or `presentMatch: true`. Its matchRule ANDs them with the path
  and `:method`. From the reference: route rules apply "in order of priority, from the lowest to
  highest number", "The first rule that matches the request is applied", matchRules "has OR
  semantics", "predicates within a given matchRule have AND semantics", and a missing parameter
  fails the match ("The query parameter must exist in the request"). A path-rule matcher refuses a
  predicated wave. `resolve` takes a URL with its query and optional headers; path rules never
  read either.
  - **Unverified, kept on Python.** The reference does not say:
    - whether a query value is matched raw or decoded (`+` as a space, `%2B`, `%31`);
    - which value of a repeated parameter or header is matched;
    - whether `regexMatch` must cover the whole value.

    Its only encoding sentence is about paths ("Requests are not percent-encoding normalized").
    The resolver tries every reading, and a request whose readings disagree resolves to
    `unverified`. For `statuses=in_progress&limit=1`:
    - `limit=1&limit=50` and `statuses=in%5Fprogress` are unverified.
    - `in+progress`, `in_progress%2B` and `limit=1+` reach Python under every reading.

    The dry diff adds these shapes for each predicated rule and lists every unverified request
    under `unverified`. A wave that uses predicates must show, by a replay of real traffic, that
    no request of such a shape arrives that Go would answer differently.
  - **Tests and samples.** A URL-map test holds a path with no query, so a predicated request gets
    no test; the bare path's test still asserts `backend`. Samples percent-encode names and values.
  - **Query and header regexes.** `resolve` reads a `regexMatch` already in the map. A wave route
    takes only `exactMatch` or `presentMatch`, and a map holding a `regexMatch` refuses to be
    sampled, so its dry diff and plans stop: no sampler can produce the requests a regex selects,
    and an unsampled rule would pass the checks unseen.
  - **Ownership.** A plan claims a rule on its own paths only when that rule holds no query or
    header predicate. Another owner's predicated rule stays, and the fall-through check refuses it
    if it intercepts the wave's requests.
  - **Limits.** Query matches count as predicates, like header matches.
- **Guards.** A wave may declare `guards`: requests on its paths that stay on Python at every
  weight. A guard is written like a route: `{method, pattern}` plus `queryParameterMatches` or
  `headerMatches`, with `exactMatch` or `presentMatch` only (no regex).
  - **The rule.** A wave's guards become one route rule, `apid wave <name> guards`. It sits at
    the wave's priority minus 5, which is above the wave rule, and sends the requests it matches
    to `backend` at 100%. `wave_plan.py` emits it; nothing else may.
  - **Order is the safety property.**
    - Guards ride in the same URL-map patch as the wave rule. The plan that first gives the rule
      weight puts them above it, and the inverse to 0 removes both together. Google applies a
      patch as one map, so no request ever meets a weighted wave rule without its guards.
    - `managed_weight` and `managed_plan` refuse any matcher whose wave rule holds weight
      without its guards in their reviewed form above it, and so does the dry diff.
    - They also prove that each guard, joined with each wave route on the same method and
      path, reaches `backend`.
    - Guards are not live rules of the wave: `managed_weight` still reads one wave rule. A
      guard left at weight 0 is allowed, and the next plan clears it.
  - **Rollback** is unchanged: the inverse takes the wave rule to 0, and its guards go with it.

**Live map, 2026-12-14** (`custom-domains-49a4`, fingerprint `IMW9xmyB20M=`, read at `ro-prod`):

| | Before | After |
| --- | ---: | ---: |
| Rules | 5 path rules | 12 route rules |
| Predicates | 13 | 12 |
| `pathTemplateMatch` | 0 | 0 |
| Tests | 0 | 13 |

The dry diff found no change across 4,970 (method, path) samples. The `ro-prod` tier cannot run
`validate`: the server requires `compute.backendServices.use` on every backend the map names, so
the read-only account got a 403. The local schema check passed.

### Write path: REST with the reviewed fingerprint

`gcloud compute url-maps import` is not fenced: it reads the live map and substitutes the live
fingerprint before writing (Cloud SDK 578.0.0, `surface/compute/url_maps/import.py`, the
`url_map.fingerprint = url_map_old.fingerprint` line). Never use it on this map. Write with the
REST API instead, which sends the reviewed fingerprint unchanged. Google's reference for the
`fingerprint` field: "An up-to-date fingerprint must be provided in order to update the
`UrlMap`, otherwise the request will fail with error `412 conditionNotMet`."

- Whole maps (`convert`, `restore`) go through `urlMaps.update`, `PUT`, which "updates the
  specified UrlMap resource with the data included in the request". `urlMaps.patch` is JSON merge
  patch: a field missing from the body is kept, so a `restore` body without `tests` would leave
  the converted map's tests in place. `import` works around that with a cleared-field list that a
  JSON body cannot carry.
- Plan bodies (`fingerprint`, `pathMatchers` and, on route rules, `tests`) go through
  `urlMaps.patch`, `PATCH`: each top-level key replaces the map's.

```sh
# write_map PUT|PATCH FILE: send FILE as is; stop on any HTTP error (412 = the map changed
# since FILE was built: read it again and start over), then wait until the operation is DONE.
write_map() {
  base=https://compute.googleapis.com/compute/v1/projects/based-hardware/global
  token="$(gcloud auth print-access-token)" || return 1
  curl -sS --fail-with-body -X "$1" -H "Authorization: Bearer $token" -H 'Content-Type: application/json' \
    --data-binary @"$2" "$base/urlMaps/custom-domains-49a4" > op.json || return 1
  op="$(python3 -c 'import json; print(json.load(open("op.json"))["name"])')" || return 1
  while :; do  # each wait call returns DONE or gives up after about 2 minutes
    curl -sS --fail-with-body -X POST -H "Authorization: Bearer $token" --data '' \
      "$base/operations/$op/wait" > done.json || return 1
    python3 -c 'import json, sys; sys.exit(json.load(open("done.json"))["status"] != "DONE")' && break
  done
  python3 -c 'import json, sys; o = json.load(open("done.json")); print(o["status"], o.get("error", "")); sys.exit("error" in o)'
}
```

`write_map` fails (non-zero) on a 412, on any other HTTP error, and on an operation that ends with
an `error`. `done.json` keeps the final operation for evidence.

### Operator runbook (Release; this PR applies nothing)

1. Freeze stages: every apid rule at 0 or 100% (`canary.py`/`wave_plan.py current`). Save the
   map and its fingerprint to evidence:
   `gcloud compute url-maps describe custom-domains-49a4 --global --format=json > before.json`.
2. Run `python3 wave_plan.py convert before.json > converted.json`.
3. Run `gcloud compute url-maps validate --source=converted.json --global
   --load-balancing-scheme=EXTERNAL_MANAGED` with an account that holds
   `compute.backendServices.use`. It must report no test failures; it applies nothing.
4. Run `python3 wave_plan.py diff before.json converted.json --apid apid.json --python python.json`,
   with the dumps from the admitted SHA (Activating a wave, step 1). It must print
   `"equivalent": true`.
5. Apply, fenced by the fingerprint in `converted.json`: `write_map PUT converted.json`. A 412
   means someone else wrote the map; start again from step 1.
6. Traffic-symmetry check for 15 min (`ruling: R-20261215-01`; the rollback in step 7 is one
   PUT), against the same window of the prior day:
   - per-backend `loadbalancing.googleapis.com/https/request_count` and its 4xx/5xx share
     within range;
   - apid still receives exactly its staged routes (update-policy at 100%);
   - no new 404 or 405 class on `backend`.
7. Rollback: read the live map (`describe > live.json`), then run
   `python3 wave_plan.py restore before.json live.json > rollback.json`. The rollback is the live
   map with only `api-omi-me` and the api.omi.me tests put back from `before.json`, so later
   changes to other hosts survive. It drops the output-only fields and keeps the live fingerprint.
   It refuses if the hosts that select `api-omi-me` differ between the two maps, or if the saved
   map would send a graduated route back to Python. Then run one call:
   `write_map PUT rollback.json`; on a 412, read `live.json` again and rebuild. Route
   rules carry no state, so nothing is lost. A wave staged after the conversion is rolled back
   with it; plan such waves to 0 first if their traffic must stop in a known order.

### Waves

Each wave lists its whole cumulative `canary.allowlist`, and has its own URL-map rule.

| Wave | Units added to the allowlist | Routes | URL-map paths |
| --- | --- | ---: | --- |
| 2A | none (`desktop`, `updates` already load) | 10 | `/v2/firmware/{latest,stable,version}`, `/v2/desktop/appcast.xml`, `/v2/desktop/download/{latest,beta,windows}`, `/v2/desktop/update-feed/windows`, `/.well-known/apple-developer-domain-association.txt`, `/v2/agent/status` |
| 2B | `edge`, `entitlements`, `goals`, `insights` (loaded; none of its routes is in 2B), `staged-tasks`, `users`, `action-items`, `user-content`, `telemetry` | 30 | edge: `/v1/health` (GET, HEAD), `/v1/static-map`, `/v1/jit/knowledge-ledger/{prompt,mirror}-snapshot`, `/v1/jit/rollout-decision`, `/v1/jit/trigger-snapshot`, `/v1/proactivity/feed`, `/v1/flags`, `/v1/trends`, `/v1/frame-requests/temporary/*`; updates: `/v2/desktop/releases/*`; entitlements: `/v1/users/me/{paywall,trial,usage}`, `/v1/users/me/llm-usage/{top-features,total}`; goals: `/v1/goals/all`, `/v1/goals/canonical/list`, `/v1/daily-score`, `/v1/scores`; staged-tasks: `/v1/candidates/control`; users: `/v1/users/profile`, `/v1/users/available-languages`; action-items: `/v1/action-items/shared/*`; user-content: `/v1/daily-summaries/*`; telemetry: `/v1/announcements/{changelogs,features,general,all}` | (`/v1/knowledge-graph/canonical` and `/v1/telemetry/client/aggregates` are out: see below)
| 2C | `review`, `chat-sessions`, `conversations` (loaded; none of its routes is in 2C) | 3 | `/v1/entities`, `/v1/review/changes`, `/v1/users/stats/chat-messages` (`/v1/conversations/count`, `/v1/conversations/hidden-noise-counts`, `/v2/desktop/messages/reconcile` and `/v1/review/open-loops` are out: see below) |
| 2D | none | 9 (POST) | desktop: `/v2/agent/provision`, `/v2/agent/vm/stop-self`; edge: `/v1/jit/trigger-feedback`, `/v1/jit/proactivity/reservations`, `/v1/proactivity/items/*` (`{item_id}/outcomes`); staged-tasks: `/v1/staged-tasks/migrate`, `/v1/staged-tasks/migrate-conversation-items`, `/v1/action-items/restore-legacy-conversation-items`, `/v1/candidates/migrate-staged` |
| receipts-wait | `synchttp-receipts-wait` | 1 (POST) | `/v2/sync-local-files/receipts/wait`, stages 0, 10, 100 (the default; `ruling: R-20261215-01`) |
| P1 | none (`conversations` already loads) | 1 | route rules only: `GET /v1/conversations` with `statuses` exact `in_progress`, `limit` exact `1` and `offset` exact `0` (the capture poll) |
| P2 | none | 1 | route rules only: `GET /v1/conversations/{conversation_id}` with `status_poll` exact `1` (the detail status poll) |
| D1 | none | 1 | plain conversation detail reads below P2, with Python guards (#28744) |
| status-poll | `synchttp-status-poll` | 1 | route rules only, [GET on Go Batch handles](#status-poll) |
| user-migration | `user-migration` | 1 | route rules only, [POST over backend-sync](#user-migration) |
| sync-upload | `synchttp-upload` | 1 | route rules only, [POST over backend-sync](#sync-upload), weight zero |
| mcp-hosted | `mcp-hosted` | 7 | GET chat/wait without explicit wait_seconds, GET/HEAD/DELETE on /v1/mcp and /v1/mcp/sse over backend-integration, weight zero |
| held-manifest | `synchttp-held-manifest` | 1 | [Exact GET only](#held-replay-manifest), graduated |
| mcp-read-post | no new unit | 2 | Exact POST on /v1/mcp and /v1/mcp/sse, weight zero |
| developer-cards | `developer-cards` | 1 | GET /v1/dev/user/conversations, card pages only, weight zero |

`GET /v1/conversations/count` left 2C on 2026-12-15 (SCA-9191). Go walks up to 2,000 candidate
documents (`internal/adapters/conversationviews/collection.go` `Count`) and answers 503 past them
(`walkCandidates` returns `ErrUnsupported`). Python (`backend/database/conversations.py`
`get_conversations_count`, `database/conversation_visibility_counts.py`) takes a base `count()`,
subtracts the hidden layers (more `count()`s when unfiltered; streams of up to 10,001 rows when
filtered, answering 503 "Filtered conversation count exceeds scan budget" past 10,000), and
streams deleted rows, Dream duplicates and live bridge holds. So Go 503s where Python still
serves, and Go's walk also counts two row kinds differently (a tombstone marker without
`deleted: true`; `sync_merged_into` without `deleted: true`). A 10% stage on a route this quiet
(288 requests a day) would rarely see either. The route returns to a wave once Go ports Python's
arithmetic and replays clean. 2C's latency cap stays as measured with it: the gate's
incumbent-relative limit is the lower one.

`GET /v1/conversations/hidden-noise-counts` left 2C on the same day, for the same class of fault.
Go (`conversationviews/collection.go` `NoiseCounts`) scans up to 1,000 discarded rows, and when the
user has any `deleted_conversations` document it also reads one tombstone per candidate
(`hasTombstone`): up to about 1,000 extra reads, about twice Python's. It then drops tombstoned
rows from the counts. Python (`backend/database/hidden_noise_counts.py` `count_hidden_noise_by_day`)
streams up to 1,001 rows and filters on row fields only, with no tombstone lookup. So the body
can differ from Python's and Go bills up to about twice the reads, at the same status: the gate
sees neither. It returns with the `/count` port.

`GET /v1/knowledge-graph/canonical` left 2B on the same day. Python
(`backend/utils/memory/canonical_graph.py` `get_canonical_knowledge_graph`, lines 419-499) keeps
scanning until the page holds `limit` visible items or the items run out, so it never answers a
short page with `has_more: true`. Go (`insightstore/canonical.go` `loadAtlas`) stops after 5,000
scanned rows and answers the visible items so far with `has_more` and a cursor. A client that
follows the cursors gets the same set (both cursors resume after the last consumed row), but the
page itself differs from Python's, which no Python contract allows, at the same status. It returns
once Go fills the page as Python does.

`GET /v2/desktop/messages/reconcile` left 2C on the same day: Go answered 503 `history_gated`
for a message with `files`, `memories`, `evidence`, `chart_data` or metadata thumbnails, which
Python serves. Go now projects those as Python does (`chatsessionstore/rich.go`,
`TestReconcileReplay`) and signs thumbnails from Python's signed URL cache. apid has no signer
(its identity lacks `signBlob` and the chat-files bucket), so a cache miss answers 503
`chat_thumbnail_unsigned`, counted by `omi_apid_chat_thumbnail_unsigned_total`; it returns under
`routePreconditions["msg-reconcile"]`.

`GET /v1/review/open-loops` is out of 2C. apid dates cards by the noon split and always serves
the route (`reviewstore/open_loops.go`; `cmd/apid/units.go:126-132` builds it on, without the
recap-mode day). Python equals that only while backend `CALLS_RECAP_MODE` is the word `off`
(`utils/open_loops/service.py` `cards_display_day`) and `OPEN_LOOPS_ENABLED` is not off
(`routers/review.py:134-135`), and Python reads both on every request. A drift check runs only when
a stage is planned. If the flag were turned off after 2C routes, Go would keep serving cards
Python hides. The route comes back when Go reads the same flags per request.

`review-surface` covers 2C's two review routes (`/v1/entities`, `/v1/review/changes`). Python's
review router answers 404 unless `REVIEW_SURFACE_MODE` is `on` (`routers/review.py:44-49`), so the
backend value must equal apid's pinned `on`. Read at ro-prod on 2026-12-15T14:12Z on both serving
revisions (`backend-p7011d70-43692`, `backend-p7233630-41874`): `REVIEW_SURFACE_MODE=on`. Planning
2C takes `--backend-env` with that name (step 1 below). 2C now expects 61 requests a day, under
the floor, so like 2D it plans forward only with `--accept-low-traffic`.

**A precondition's backend names are frozen while its wave routes.** The drift check runs when a
stage is planned, not while traffic flows. Before changing one of a routed wave's
`backendEnv` names on backend (`wave_plan.py backend-env-names --wave W` lists them), plan that
wave to 0, change the flag, then walk the wave again from step 1.

`GET /v1/telemetry/client/aggregates` left 2B on 2026-12-15 (lead decision, SCA-9191). It is
departure T3 (`docs/ports/telemetry/DESIGN.md`): Python builds the channel roster from up to 256
`client_telemetry_rate` document ids plus process-local hints (`routers/client_telemetry.py:171-189`),
Go reads it for exactly the actors of the returned rows (`telemetrystore/batches.go` `Roster`).
Reads differ and the body's classification can differ at the same status, which the gate cannot
see. Its consumer is the web admin dashboard (`web/admin/lib/telemetry/client.ts:40`); the route
returns to a wave only with that consumer's yes to the changed classification.

2D's POSTs write nothing on either side: Python answers them with 410 tombstones, inert stubs,
or (`migrate-staged`) a dry-run inventory, and apid serves the same answers read-only.
`POST /v3/memories/{memory_id}/use` stays out: its only path rule, `/v3/memories/*`, would
also take Python's other memories routes. It needs route rules.

Wave 2E moves 25 of the burn-down's 31 "wave-ready" GETs (KB
`projects/backend-target-architecture/flip-readiness-2026-12-15/apid.md`) on route rules only:
Python serves a write on most of their paths, so each is one `:method` GET matchRule and Python
keeps the rest. 72,272 requests a day, 0.38% of `backend`: users `transcription-preferences`,
`private-cloud-sync`, `training-data-opt-in`, `assistant-settings`, `language`,
`location-context-consent`, `store-recording-permission`; entitlements `/v1/users/me/llm-usage`;
staged-tasks `/v1/candidates`, `/v1/candidates/{candidate_id}`, `/v1/staged-tasks`; goals
`/v1/goals`, `/v1/goals/{goal_id}` and its `detail`, `history` and `progress-events`; insights
`/v1/advice`, `/v1/wrapped/{year}`; folders `/v1/folders/{folder_id}`; chat-sessions
`/v2/chat-sessions` and `/{session_id}`; memories `/v3/memories/review-queue/{review_id}`;
telemetry `/v1/announcements/{announcement_id}`; updates `/v2/desktop/previews/{slug}` and
`/{slug}/{source_sha}`. It adds two units, `folders` and `memories`, and no secret, env or permission.

A template route is a `pathTemplateMatch`, one segment, so it also takes a Python GET literal in
that segment. 2B's rule already takes `/v1/goals/all`, `/v1/candidates/control` and the
announcement lists. 2E's guards keep `GET /v1/goals/suggest`, `/v1/goals/advice`,
`/v1/announcements/pending` (63k a day) and `/v1/candidates/migrate-staged` (2D's POST path)
on Python. `audit` now reports such a literal unless an earlier wave or a guard takes it.

The six held out:
- `GET /v2/desktop/messages` signs thumbnails like reconcile (`msg-reconcile`) and has no signer.
- `GET /v1/knowledge-graph` reads through `loadAtlas`, whose 5,000-row stop took canonical out of 2B.
- `GET /v1/folders/{folder_id}/conversations` projects conversations without the
  `conversation-reads` backend-env precondition.
- `GET /v1/spaces/{sid}/changes`: apid builds the review unit without a spaces store.
- `GET /v1/conversations/{conversation_id}/shared/screenshots`: screen-frames has no object signer.
- `GET /email/unsubscribe` has no signing key outside full mode, so it would refuse every link.

The 12 `appscatalog` GETs stay held on `ErrPluginTransportSet`.

receipts-wait moves exactly `/v2/sync-local-files/receipts/wait`. The live matcher sends the
exact `/v2/sync-local-files` (with `/v1/sync-local-files`, `/v1/users/migration/batch-requests`
and `/v1/sync/audio/*`) to the sync service. No rule covers `/v2/sync-local-files/*`, so every
other `/v2/sync-local-files/...` path keeps falling through to `backend`. `test_wave_plan.py`
proves that on the live shape. If a `/v2/sync-local-files/*` rule to another service were
added, the plan would refuse.

### Poll waves (P1, P2)

P1 and P2 move only the polls, selected by query predicates. They need route rules: path rules
refuse them. Everything else on these paths stays on Python in every rule set, including the
whole Home list (default first pages, phone pages, offset and cursor pages), until the Home
owner closes `cutoff_missing` and `query_invalid`. A Home page never carries
`statuses=in_progress&limit=1`, so no ordering is needed. `test_urlmap.py` walks both waves
through every stage and checks the Home pages from every client header set (none, iOS,
Android, indexed with the compact transcript) still reach `backend`.

**Shape replay** (`poll_replay.py`, 24 h of load-balancer logs read at `ro-prod`,
2026-12-14T12:00Z to 2026-12-15T12:00Z: the rows Logging keeps, every error and a uniform tenth of
the successes, so shapes are representative and counts are not volumes; volumes below come from the
BigQuery sink, same window). Each URL goes through (i) the wave's rule, simulated by
`urlmap.resolve`, and (ii) Go's own shape decision for the route. Only aggregates are printed.

| Wave | Logged rows | Rule sends to apid (logged) | Unverified reading | Sent to Go, refused by Go on shape | Rule selects, sink (true) |
| --- | ---: | ---: | ---: | ---: | ---: |
| P1 | 308,723 | 268,932 | 0 | **0** | 2,682,611 |
| P2 | 493,686 | 6,034 | 0 | **0** | 34,442 |

- **P2.** On the sink, 642,614 detail reads carry no `status_poll=1` (476,820 logged rows). At replay time Go refused those at `decodeDetail`. See D1 below for the new shape. None of the guarded `/count` and `/hidden-noise-counts` literals carried `status_poll` on the sink. No status poll carried `source`.

- **Indexed list reads (SCA-7207, #28953) no longer hold P1 or P2** (SCA-9191, 2026-12-18). Go
  writes the capture poll's compact page under `OMI_INDEXED_LIST_READS_ENABLED`, so P1 follows
  `backend`'s value (`sameAsApid`) and P2 does not read it. P1 stays at 0 while
  `OMI_HOME_LIST_TRANSCRIPT_V1_CERTIFIED_OWNERS` is set
  on a serving `backend` revision (see the plan's refusals below).
- **Go's P1 shape decision**, on lane/apid-conv-home (#28710):
  - `list.go` `decodeList` refuses `query_invalid` and `date_offset`, and `queryValue` reads the last value of a repeated parameter.
  - `adapters/conversationviews/capture.go` `listPage` refuses `CursorPartial`, which P1's levers hold off. With `OMI_INDEXED_LIST_READS_ENABLED` on, it writes the capture poll's `X-Omi-Home-List-Transcript: 1` page as Python's `preserve_unknown` page does (`convwire.EncodeCompactList`: an unlocked row without `transcript_segments` omits it and `transcript_segments_compressed`, floats as `json.dumps` writes them) and refuses every other compact list (`compact_rows`). Recorded-Python corpus: `conversations-read-capture-compact-*`. The capture poll's `in_progress` rows can carry no `home_list_transcript_evidence`, so the owner percent (SCA-7207 step 2b) leaves its body unchanged; for a certified owner Python re-reads each returned row in full, charging the 25,000-document budget one more document per row (at most 1 on the poll), which Go does not: `conversations-read-capture-compact-certified-*` record that path (same body, Go reads fewer documents), and the 25% replay in `test_capture_percent.py` checks the same owner at 0 and 25 against the Go corpus.
  - `readmodel/pagefill/pagefill.go:185-186` refuses `offset > 0`.
- **Go's P2 shape decision at replay time:** `api/conversations/unit.go` `detailShape` serves only `status_poll` once and equal to `1`, with neither `include_translations` nor `translation_cursor`.
- **P1 takes `offset` exact `0`, not a guard.** The app's capture poll always sends
  `offset=0`: on the sink every one of the app's 2,682,611 polls carries it, and the other 16,110
  come from non-app clients with no `offset`. Go refuses `offset > 0`, so the rule matches `offset=0` only. A poll with any
  other `offset`, or none, never matches and stays on Python. An `offset`-present guard would
  have sent 99.4% of the polls back to Python.
- **Residual, accepted (lead, SCA-9191): a repeated `offset`**, such as
  `offset=0&offset=5`. The load balancer may match the first value while Go reads the last and
  refuses the page. It takes a hand-built request; no client sends it (0 of 3,056,863 list reads on the sink in 24 h), and
  `poll_replay.py` keeps counting the shape. **Runbook:** on a staged P1 (or Home-list) wave,
  `omi_apid_conversation_read_deferred_total{reason="unsupported_shape"}` above 0 means the URL
  map let such an `offset` through. Look before advancing the stage.
- **The Home list, defined but not staged.** `GET /v1/conversations` with `offset` exact `0`
  (98.9% of first pages send `offset=0` explicitly: 273,312 of 276,409 on the sink; the 3,097 without one are all non-app clients). Guards send
  `X-Omi-Home-Page-Mode` `auto` and `indexed` to Python, because those values reach Python's
  cutoff write (`routers/conversations.py:1537-1541`; only the app sends the header, as `auto`).
  The definition is `HOME_LIST` in `test_urlmap.py`, which walks it through every stage and checks
  that P1's rule sits above its guards. It stays out of `waves.json` until the Home owner closes
  `cutoff_missing` and `query_invalid`. Go also refuses `pending_audio_card` on a phone first page
  (`X-App-Platform` `ios`/`android`, sent on every app request); no guard here covers that yet.
- **P2's guards:** `GET /v1/conversations/count` and `/hidden-noise-counts` with `status_poll`
  present go to Python. P2's template also matches those literal segments, and apid serves its
  own count handlers there, which differ from Python's. A request with `X-Omi-Apid-Fallback: 1`
  goes to Python too: it is a poll Go handed over (`pairing_unknown`).
- **Units and env:** P1 and P2 add no unit of their own. The cumulative allowlist contract,
  though, makes their install carry everything before them, including `synchttp-receipts-wait`
  and its Cloud SQL env. Their install therefore follows receipts-wait's own approved install. Their env pins apid's conversation settings to the serving backend's, read at `ro-prod` 2026-12-15T12:32-12:43Z (`test_wave_plan.py` `PROD_BACKEND`), and the `conversation-reads` precondition re-reads them at every stage. The chart now accepts those names.

**D1, plain detail (SCA-9171).** Start at zero. Before applying D1 or P2, verify every
serving apid runs an image with #30751 (it hands over `enrichment_owed` and `pairing_unknown`,
and serves a merge chain past a quarantined donor) in routes mode on the production Firestore
plane with read-only activity recording off. Use the matching planner and check
that priority 195 (D1) or 155 (P2) sends `X-Omi-Apid-Fallback: 1` to the Python backend.
The first guard keeps translations (either parameter present), `/live`, `/count` and
`/hidden-noise-counts` on Python. P2 then gets its exact `status_poll=1` at its existing
weight. D1's second guard sends every remaining `status_poll` and explicit open
(`X-Omi-Recording-Detail: 1`) to Python. A D1 inverse removes both guards and restores
the previous P2 behavior. Repeated query values can still reach P2 and be refused by Go.
The URL logs lack headers, so the 476,820 logged rows above are an upper bound before
guards. D1 uses that sample to require 248 canary requests over at least 15 minutes
at 10% before advancing to 100% (ruling: R-20261215-01). P2 samples are separate.
D1 uses P2's 10,000 ms transfer cap and the same relative p99 limit. David's A4 decision
(`event:ev-4c0b5dbe22b316fea262`) calls for cutover on zero enrichment debt, observed in
`event:ev-10fd5e2efe7efbf02c17`. Python owns both
paid-lock repair and the deferred enrichment lease. Require sampled zero refusals for
both `detail paid_lock_heal` and `detail enrichment_owed`. Missing or positive
counts hold D1.

Once a gated, read-only snapshot finds enrichment due, an account only Firebase Auth can
date (`pairing_unknown`) or a device-sync copy beside live lines, and the query has only `source`,
`include_discarded` or `status_poll`, apid forwards once with the same query to the pinned HTTPS API
host with the fallback header. Python checks
the original credential and deletion state again, reads the current row and owns
all writes. This costs a second read path on those requests. The header grants
no authority and never marks an explicit open. A marked request reaching Go
fails closed. The handoff shares a 25 s budget from request start under the 30 s
load balancer timeout. Watch `omi_apid_conversation_detail_fallback_total`
alongside HTTP outcomes and refused reads. It counts decisions to hand over, not
requests sent, and Python can still return an error. Roll D1 and P2 to zero before reverting the image or guard.

### Prerequisites per wave

`apid-runtime@based-hardware.iam.gserviceaccount.com` holds two conditioned custom roles.
`apidFirestoreGet` applies on `omi-uc1`: `datastore.entities.get`, plus `datastore.entities.list`
added 2026-12-14T22:37Z for 2B (ruling `event:ev-df168545de37282ef240`).
`apidFirestoreGet` also holds `datastore.databases.get`, added 2026-12-15T03:25Z with David's
approval (role etag `BwZio7RVwB4=`; KB `projects/backend-target-architecture/evidence/2026-12-15-apid-firestore-transaction-permission.md`).
`docstore` runs tenant reads in `RunTransaction`, and Firestore client v1.29.2 opens it with an
explicit `BeginTransaction`, which needs that permission: a dev rehearsal answered 403 without it.
`apidFlagsRead` (`datastore.entities.get`, `datastore.entities.list`) applies on `omi-flags`. The
flag store never opens a transaction there: `edgestore.Flags` reads through `ReadGlobal`
(`GetAll`) and `ScanGlobal` (a projected query), so get and list suffice.
Firestore IAM is per database, not per collection.
Every secret below is an existing key of the `prod-omi-backend-secrets` Secret, which the
incumbent Cloud Run `backend` also reads. The chart accepts only these names (`canary.secretEnv`,
`canary.env`).

| Wave | IAM | Env | Why |
| --- | --- | --- | --- |
| 2A | none | `GITHUB_TOKEN` (secret ref) | Firmware and desktop feeds refresh GitHub release lists on a shared Redis cache miss. Without the token the anonymous GitHub limit applies. The pointers, manifests and update policy are single-document gets. |
| 2B | `datastore.entities.list` and `datastore.databases.get` on `omi-uc1` (added, above) | 2A, plus `ADMIN_KEY` (secret ref), `ADMIN_KEY_AUTH_ENABLED=true`, `GOOGLE_MAPS_API_KEY` (secret ref), `MOBILE_BATCH_UPLOAD_HOLD_IOS_MIN_BUILD=1683` | Tenant routes run queries in read-only transactions, and trends and announcements scan. Firebase routes also accept Python's `<ADMIN_KEY><uid>` form (the parity harness's principal), and Python enables it when the variable is unset. Go needs the literal `true`; David approved it for prod-omi-apid in the same ruling. Three routes accept only the admin key. `static-map` calls Google Maps. The two literals are the incumbent's values. |
| 2C | as 2B | 2B, plus `ENCRYPTION_SECRET` (secret ref), `REVIEW_SURFACE_MODE=on` | These units decrypt user content; the chart refuses them without the key. |
| 2D | as 2B | as 2C | Every 2D unit already loads for 2B and 2C; `migrate-staged`'s dry-run inventory reads tenant data. |
| receipts-wait | 2B, plus `roles/cloudsql.instanceUser` on `prod-jobs` (held, condition `prod-jobs-only`), the IAM database user `apid-runtime@based-hardware.iam` (exists), and `apid-reader-grants.sql` applied for it (not observable at `ro-prod`) | 2C, plus `APID_DATABASE_URL=postgres://apid-runtime%40based-hardware.iam@172.25.29.2:5432/workerd?sslmode=require` and `APID_DATABASE_IAM_AUTH=true` | Postgres for Go Batch session status (`prod-jobs` private IP, IAM login, #28610), Redis (the existing refs: the `rl:sync_job_poll` counter, notes and wakes), the flag store (`receipt_long_poll`; off answers 404), and Firestore `sync_http_jobs` and `account_deletions` gets. There is no database password: the chart refuses one in the URL, and it requires `sslmode=require` or stricter. |
| sync-upload | receipts-wait, plus `apid-upload-grants.sql` applied for the same user after `apid-reader-grants.sql` and before `apid-install` (applied 2026-12-20T16:12:53Z as `workerd_migrator`, David-approved, SCA-4373), and GCS access to `based-hardware-batch-pipeline-staging` (applied) | the wave's `env` and `secretEnv` in `waves.json` | `synchttp-upload` admits uploads into the Go Batch session log. Startup (`openUploads`) reads `session_privacy_refresh`, and admission inserts receipts, staged parts, chunks, sessions and the free-allowance reservation, deletes the staged parts it commits, and seals the epoch on handback. The file grants only that: `UPDATE` per column, `DELETE` only on `session_external_parts`, no sequence, no `TRUNCATE`. `cmd/apid` `TestUploadGrants` runs the unit as a login holding only the two files, and refuses each write the path never makes. Without the file the install fails readiness and rolls back. |

**2A was read to the leaf** (2026-12-15T13:50Z): every route's Python path was read to its last
store call and compared. Its clearance with U1 as a watched departure was withdrawn at 18:18Z: a
departure that answers 5xx where Python does not is fixed before staging. U1 now matches Python (a
failed refresh with no last-known-good list serves what it read, possibly nothing, for 60 s; SCA-9167),
and U11 was never a departure (pydantic-core refuses a final newline too: 422 on both).
**2C is cleared to the leaf** (2026-12-15T13:52Z) for its three routes (open-loops is out, see
above). The record of both is `/Volumes/Ephemeral/scratch/go-flip/conv/ROUTE-SHAPES.md`.

**2B is cleared to the leaf, 30 routes** (2026-12-15T15:25Z). Each route's Firestore, Redis and
provider reads were compared with Python's, read to the `database/` call; Go reads the same
documents or fewer on every route (record: `/Volumes/Ephemeral/scratch/go-flip/conv/ROUTE-SHAPES.md`,
"2B to the leaf"). Its preconditions:
- apid's Redis is the instance Python writes (`static-map`'s shared render cache, the share-link
  keys and the deletion gate's marker cache): read one key Python wrote before the first stage.
- The activity accounting below holds for 2B.
- Known, bounded and invisible to users: support's account view shows `last_active_at` from
  Python's 10-minute activity write, so it can lag by one 10-minute window for a user whose every
  request in that window is a route apid serves.

**Activity writes.** Python records activity on every Firebase-authenticated request
(`utils/other/endpoints.py` `get_current_user_uid`: `record_user_platform` on `users/{uid}` and
`record_client_device`, each at most once per 10 minutes per user and platform or device);
apid in read-only mode records none. The readers (support's account view, the skip-day uninstall
guard, the signup cohorts behind the day-3 email and the first-week pushes, the finops active-user
snapshot) stay fed because each client family keeps recording routes on Python. Measured on the
BigQuery sink, 2026-12-14T15:00Z to 2026-12-15T15:00Z:

| Client family | Moved by 2B + 2C + P1 + P2 | Recording routes that stay on Python (24 h) |
| --- | ---: | --- |
| mobile (Flutter) | 3,654,954 | `GET /v2/sync-local-files/{job}` 8,537,000; `POST /v2/sync-local-files/receipts/wait` 2,238,272; `POST /v1/conversations/task-presence` 603,403; `POST /v1/telemetry/home-rows` 399,460; `GET /v1/users/me/subscription` 229,288 |
| macOS | 628,398 | `GET /v1/users/me/subscription` 139,711; `GET /v2/desktop/prompts` 134,863; `GET /v1/csat/config` 134,451; `POST /v1/users/desktop-usage/daily` 52,397 |
| Windows | 17,235 | `POST /v1/staged-tasks/promote` 228,080; `GET /v3/memories` 59,067; `GET /v1/action-items` 39,624 |

**Rule:** a wave that moves a route named in that table redoes this accounting first, and a wave
that would leave any client family (mobile, macOS, Windows) without a recording route on Python
does not stage until apid records activity.

apid can record (SCA-9306), dark: with `APID_READONLY_ACTIVITY=on`, a read-only route that records
in Python (`cmd/apid/python_activity.json`, `python_activity=records` in the inventory) writes the
same fields under the same throttle (`cmd/apid/README.md`). Turning it on is a chart change (the
template does not pass the variable) plus the `apidFirestoreWrite` grant W1 plans; until then the
rule above holds.

receipts-wait needs an apid image containing #28598 (the unit) and #28610 (the IAM login), and
the grants applied. `values-prod.yaml` loads the unit, so an install from an image without
them fails readiness and rolls back on its own, and so does an install before the grants.
Merge this after both, and apply the grants first.

Firebase ID tokens need nothing new. Every unit except desktop opens Firestore, which installs
the Firebase verifier for `FIRESTORE_PROJECT` against Google's published keys. The production
build reads no fixture JWKS. Each authenticated request also reads its `account_deletions`
marker, a get.

### Held replay manifest

The exact `GET /v2/sync-local-files/held-audio` graduated on 2027-01-01 (SCA-10339).
At 21:03 UTC, rule 230 sent 100% to apid with 6/6 pods ready. The preceding 24 hours
had zero Go 5xx responses and p95/p99 of 90/170 ms. Cloud Run recorded no matching
GETs for over 27 hours. Roll back to the previous apid image. WAV downloads, commit,
preflight and other methods remain on Python.

Check the prod batch namespace and index, shared Redis UID counter and boost, deletion
marker cache, CORS and activity coverage when changing the manifest. The read-only snapshot
projects N matching jobs and checks the deletion marker once for nonempty pages,
versus Python's N query hits and N job rereads. Both incur the same empty-query minimum
and share admission. The manifest writes no documents and never opens audio objects.

A job's optional `local_replay_refused_at` is Unix seconds. Skip the job for 24 hours
after that time, tolerating one minute of clock skew. Continue from the last owned
job read, including a skipped tail. Released phones stop on empty pages, so a full
deferred page can trigger up to seven further page reads per request. At the limit
return the cursor and increment `omi_held_replay_scan_limit_total`. Each nonempty
page costs at most 101 reads. `omi_held_replay_deferred_units_total` counts repeated
observations and `omi_held_replay_deferred_oldest_age_seconds` reports the oldest
skipped capture in the latest request. Roll out the reader before the writer.

### Developer conversation cards

`wave_plan.py values --wave developer-cards` loads the exact GET under routed-write
mode. The mounted `developer-cards.txt` preserves both previous POSTs. Supply the
rendered manifest to the forward planner with `--apid-manifest`. Python keeps all
other methods and paths and any query containing `include_transcript`, `folder_id`,
`starred` or `offset`, including empty, false and zero values. A misrouted query
fails closed. The inverse removes only this wave's rules.

Firestore document reads equal Python's. With six matching documents and no folders
(`TestDeveloperCardBudget`, conversation deletion marks aside):

| Credential cache | Deletion cache | Python reads / writes | Go reads / writes | Go before |
| --- | --- | --- | --- | --- |
| Cold | Cold | 8 / 1 | 8 / 1 | 10 / 1 |
| Cold | Warm | 7 / 1 | 7 / 1 | 9 / 1 |
| Warm | Cold | 7 / 0 | 7 / 0 | 8 / 0 |
| Warm | Warm | 6 / 0 | 6 / 0 | 7 / 0 |

One request checks the marker up to three times (`deletionmarkercache.Request`): before the
credential stamp, at the gate, and after the page snapshot. Every check asks Redis, and reads
Firestore if a marker writer has run or Redis cannot answer. Otherwise it reuses the answer
under Python's `deletion_marker_cache` contract: at most 30 s old, fenced by Python's marker
writers, the only ones. So a deletion that starts during the page still refuses it
(`TestDeveloperCardsRefuseADeletionDuringThePage`), where Python would answer 200.

Two checks are weaker than the in-transaction reads they replace. Both match or exceed
Python's. A marker written while Redis cannot record Python's writer fence can go unseen for
up to 30 s, as at the gate. A marker that commits between the stamp's check and its write can
leave one `last_used_at` on an existing credential; the write never recreates a deleted one.
`APID_DELETION_MARKER_CACHE=off` costs up to two marker reads more than Python.

Conversation deletion marks cost one read each below ten rows. From ten, one probe proves
there are none; otherwise ID queries bill the matches, as in Python's `deleted_ids`. Python
checks a page's marks twice, and Go once in the page snapshot.

Each page scans at most 500 card documents and fetches folder names only for
referenced folders via the shared folder list. Confirm the backend environment,
shared Redis, rate boosts and list-cache assumptions in `waves.json` before routing.

### Hosted MCP

The `mcp-hosted` wave is included in the cumulative installation at weight zero. It adds
only the read unit to the previous wave. Before a URL-map change, check the installed
allowlist, the backend-integration revision against the wave preconditions and the
wait pool headroom. The explicit `wait_seconds` guard keeps waits up to 50 seconds on
backend-integration while the apid backend timeout is 30 seconds. Returning this wave
to zero sends all seven routes back independently of the POST wave.

Both MCP waves require explicit `off` for account cutover and directory routing,
as does held-manifest. The integration revisions leave all three rate overrides
unset. Keep `mcp:read` at 300/hour and `mcp:sse` at 2000/hour across the split.
The main backend's 100x boost does not apply to these integration counters.
Require a binary with this limit change before either MCP wave. Return both waves
to zero before restoring an older binary. The allowlist alone cannot prove its limits.
Hosted sizing uses a lower bound of 69,077 requests because the source aggregate
does not distinguish explicit waits. Even all 13,740 waits would add fewer than
one expected half-window sample at 10% after success sampling.

The separate `mcp-read-post` wave matches POST on exactly `/v1/mcp` and
`/v1/mcp/sse` at weight zero. Clients need no routing headers. The bounded
JSON body selects the destination before admission. Go serves discovery and
16 reads. Python handles any request containing another tool, an unknown
method, `search_conversations`, `search_memories`, or a search that needs vectors.
`OMI_GO_MCP_SEARCH_FORWARD=false` returns those two searches to Go, which sorts
newest first and loses Python's relevance ranking. Use it only when Python search
is failing. A batch always has one owner for authentication, revocation, rate limits,
activity and execution.

The chart and binary require `APID_MCP_FALLBACK_ORIGIN` to match the pinned
HTTPS origin of backend-integration. A fresh direct connection avoids the
public URL map. Forward the original body and caller credential once, stream
SSE responses and refuse redirects. Native reads retain their 24-second
handler deadline. Python fallback retains the 120-second HTTP budget, including
time spent reading the request. For example, `create_memories` can take 45 seconds.

Release must confirm or raise the apid load-balancer backend timeout before
sending any POST traffic. Read `timeoutSec` from the global backend service
`custom-domains-api-omi-me-apid-49a4-be` and pass the observed value to
`wave_plan.py plan --apid-timeout-seconds SECONDS` at every forward step.
A missing value or anything below 130 seconds (120 seconds plus 10 seconds
for response writes) blocks the step. Rollback to zero needs no observation.

`omi_apid_mcp_post_dispatch_total` counts one decision per POST by destination,
known tool or protocol method, and reason. A mixed batch reports its first
fallback reason. These counts include requests later denied at admission.

Before routing, check the backend-integration revisions for matching vector
mode, disabled demand processing, matching Typesense and key references,
cursor TTLs, memory visibility and index-window settings. Verify direct
ingress with the caller credential. See the [hosted registry](../../internal/api/mcpoauth/README.md)
for Python tools and cursor interoperability. Roll back POST independently
by setting this wave to zero. Never apply a path-only rule to either shared path.

### Sync upload

David approved the CR-1 `sync-upload` ramp `0 -> 10 -> 100%` on 2026-12-19 (`SCA-4373`,
`#28956`). The cumulative allowlist includes `sync-upload`,
and `backend/deploy/runtime_env/prod.overlay.yaml` sets `GO_BATCH_SESSION_RECEIPT_LOOKUP='on'`
on `backend-sync`. Only POST on `/v2/sync-local-files` moves at priority 210. Guards at 205
leave known target, Record, repair, recovery, journal, evidence, BYOK and phone-first requests
on backend-sync. PUT and v1 stay there too. The handler streams other queries, special
headers and unknown or large bodies to the direct incumbent. It considers only ordinary
targetless requests up to 64 MiB from established external owners. An unlinked scratch
file preserves the wire for a single handoff before staging. No retry to Python follows
a staging attempt or an ambiguous commit. Keep backend-sync capacity available.

Rollout order (Release; verify before queueing/merging this PR — do NOT set `DEPLOY_AFTER: workerd` on a PR with no `workerd` files, or `omi-deployer` holds `backend-sync` waiting for `workerd` to serve a SHA it never builds):
1. Verify `SERVING: prod-omi-workerd` already includes `#28956` (`POST /internal/batch/session-receipt` live) before merging/deploying `GO_BATCH_SESSION_RECEIPT_LOOKUP='on'`.
2. Sync `backend/charts/backend-secrets/prod_omi_backend_secrets_values.yaml` so existing Secret Manager key `go-batch-session-uid-allowlist` is mapped to `GO_BATCH_SESSION_UID_ALLOWLIST` in `prod-omi-backend-secrets` before `apid-install`.
3. Roll `backend-sync` with `GO_BATCH_SESSION_RECEIPT_LOOKUP='on'` and verify receipt replay at weight 0.
4. Apply `sql/apid-upload-grants.sql` for `apid-runtime@based-hardware.iam` as `workerd_migrator`
   (applied 2026-12-20T16:12:53Z, SCA-4373; [prerequisites](#prerequisites-per-wave)). Verify direct origin reachability, staging bucket lifecycle/permissions,
   matching protected-owner/encryption secrets, and `wave_plan.py drift` clean, then run
   `gcp_backend.yml` `mode=apid-image-only` and `mode=apid-install` (weight 0, `--rollback-on-failure`).
5. Before the first step, also to 10:
   - On a test account, with the weight still at 0, call apid's direct origin. Upload audio of two conversations
     in one request, delete one conversation and send the same request again: the committed job is answered.
     Delete the other one and send it again: 409 once the purge is done. Then send new audio: it is accepted.
   - Keep the share of 409 and of 503 on POST `/v2/sync-local-files` for the last 24 hours on backend-sync, so
     both can be compared with apid's from the first step on.
   - apid does not refuse an owner of the `no-server-text` cohort as Python's route does. Add that first, or their
     uploads wait in `session-staging/`, which keeps them 14 days, instead of on the phone.
6. Ramp `wave_plan.py plan --wave sync-upload` `0 -> 10 -> 100` (15m gate per R-20261215-01).
   Rollback: plan weight back to `0` (`inverseWeight: 0`) first; keep
   `GO_BATCH_SESSION_RECEIPT_LOOKUP='on'` until admitted upload retries drain, then set `'off'`.

### Activating a wave

1. On the admitted SHA, from `backend-go`, run
   `go run ./cmd/apid --dump-routes --mode=routes --routes=deploy/apid/routes/developer-cards.txt --allowlist="$(python3 -c 'import json; print(",".join(json.load(open("deploy/apid/waves.json"))["waves"][-1]["allowlist"]))')" > apid.json`.
   Dump the FastAPI routes of
   `backend/main.py` as `[{"method", "path"}]` with `OMI_ROLE=all` under the hermetic bootstrap
   in `backend/scripts/export_openapi.py`. Then run `python3 wave_plan.py audit apid.json python.json`.
   It must say `clean`; on path rules `path_rule_unsafe` must also be empty.
2. `values-prod.yaml` loads through `developer-cards` (`python3 wave_plan.py values --wave developer-cards`),
   installed like any apid release, while update-policy serves. Loading units routes nothing. On
   2026-12-14 the production build booted dark with the 14 units of 2C, exactly that env and
   placeholder secrets, against the Firestore emulator and Redis. `/readyz` answered 200. The
   emulator enforces no IAM, so that boot proves nothing about permissions: the first tenant
   request at 2B is the first transaction apid begins in prod. Run an early gate then (below). 2D
   adds no unit. Before staging any wave, confirm that the running pods' `--allowlist=` argument
   includes the wave's units (`kubectl get pods -o json`, at `ro-prod`).
   receipts-wait (`values --wave receipts-wait`, which adds `synchttp-receipts-wait` and the
   Cloud SQL IAM login env) is not in `values-prod.yaml` yet: its live login and the network path
   to `prod-jobs` are unproven, and a unit that cannot build keeps every pod unready, which would
   block the 2B/2C install too. It is loaded in its own approved install.
3. `omi-deployer` steps the map one stage at a time:
   `python3 wave_plan.py plan MAP.json --wave 2A --from-weight 0 --to-weight 10`, then `10 -> 100`
   (every wave, receipts-wait included: no intermediate rung, `ruling: R-20261215-01`).
   The plan refuses a skipped stage, drift, and a live rule that already names a wave path or sits
   under a wave `/*`. It also refuses any wave path that does not fall through to `backend`.
   `/v4/listen`, the sync service's rule and other services' rules are never touched.
4. After each window, build the observation and gate it (below).

### Gate and observation

**Live parity is status-level only.** It comes from load-balancer request logs, which carry
the method, URL, status and latency of each request but never bodies or headers. Body and
header parity is the pre-merge parity suite's job (`scripts/parity`); the live gate cannot see
a wrong body served with the right status.

At the `ro-prod` tier (`source ~/.local/bin/gcp-agent-env.sh ro-prod`), with a window that
ended at least 5 minutes ago (15 minutes for a stage decision, `ruling: R-20261215-01`):

```
python3 wave_observe.py --wave 2A --weight 10 --start <UTC> --end <UTC> [--baseline PREVIOUS_OBS.json] > OBS.json
python3 wave_plan.py gate OBS.json --wave 2A --revision <omi_image_revision> --weight 10 \
    [--accept-unobserved "GET /v2/agent/status" ...]
```

`wave_observe.py` reads the api.omi.me load-balancer logs for the wave's paths (`gcloud logging
read`, fields projected, URLs kept in memory) and the apid pods (`kubectl get pods` for revisions,
restarts and the memory limit, `kubectl top pods` for memory). It splits requests into the apid
and `backend` arms by backend service and judges each route:

| Level | When | Mismatch (rolls back) |
| --- | --- | --- |
| `url` | some request URL was answered on both arms | a status code apid returned for a URL that the incumbent never returned for it |
| `pattern` | apid answered, no URL on both arms | a status class apid returned that the incumbent never returned for the route pattern; at 100% the incumbent classes come from `--baseline` |
| `unpaired` | apid answered, the incumbent did not, even in `--baseline` | HOLD |
| `unobserved` | apid answered nothing in the window | HOLD, listed with the incumbent's request count |

The gate reports each route's level. A wave's `canary.non_get` counts apid requests on its paths
that no wave route serves: a method the wave does not list there (a GET on a 2D POST path, for
instance; HEAD belongs to a GET route) or a path under a wave `/*` that no route matches. Each
must be a 405, a 404 or an OPTIONS preflight at 200 or 400, else `ROLLBACK`.

An early read, for example a 5-minute window right after a stage, is allowed. It returns `HOLD`
for `window` and sample size, but a 5xx, latency, method, parity or pod breach still returns
`ROLLBACK`: breaches are judged before data sufficiency.

`--accept-unobserved "<METHOD pattern>"` (repeatable) is the one override. It turns `HOLD` into
the next stage only when every remaining hold reason is an accepted unobserved route, and the
result echoes `accepted_unobserved` so the stage receipt records them. There is no threshold and
no automatic acceptance: the lead decides at stage time from the incumbent counts. No flag
overrides a 5xx, latency, method, parity or pod breach; each returns `ROLLBACK` to 0, and the
inverse from any stage is `plan --to-weight 0`, except for a wave that holds
[graduated routes](#graduated-routes).

**Pod replacement (SCA-9167).** The gate holds with `pods-replaced:<names>` when any apid pod
was created after the window started: a pod swapped on the same revision shows in neither
restarts nor revisions, and requests to the leaving pod may have failed. Restart the window from
the replacement. `wave_observe.py` records each pod's `creationTimestamp` in `pods.created`, and
the gate refuses an observation without it or without `window.start`.

The wave 2A rollback (2026-12-15T17:39Z) came from one such swap: a cluster-autoscaler node
scale-down deleted an apid pod, apid stopped accepting on SIGTERM, and the load balancer kept
routing to it until the NEG detach finished (11.8 to 12.5 s per detach in the audit log), so one
request got `503 failed_to_connect_to_backend`. The chart now sleeps 25 s in `preStop`, so a
leaving pod serves until it is detached, and `terminationGracePeriodSeconds` is 45 (the sleep,
apid's 8 s shutdown, the 2 s ops probe window and margin). apid pods have no node selector or
spread constraint and land on any pool, so scale-downs of other workloads evict them; the PDB
(`minAvailable: 1`) keeps one serving.

The load-balancer side is not in this chart. Apply it only after an `apid-install` of this chart
serves and every apid pod shows the `preStop` (`kubectl get pod -o jsonpath='{.spec.containers[0].lifecycle}'`),
in this order, each with its rollback:

| # | Change (David or Release; production infrastructure) | Rollback |
| --- | --- | --- |
| 0 | before either: `gcloud compute backend-services export custom-domains-api-omi-me-apid-49a4-be --global --destination=apid-be-before.yaml` | (the rollback source for 2) |
| 1 | `gcloud compute backend-services update custom-domains-api-omi-me-apid-49a4-be --global --connection-draining-timeout=30` (now 0): requests already on a detaching endpoint finish instead of being cut | the same with `=0` |
| 2 | optional: outlier detection on the same backend service (consecutive 5xx and gateway failures), so a failing endpoint is ejected between health checks | `gcloud compute backend-services import custom-domains-api-omi-me-apid-49a4-be --global --source=apid-be-before.yaml` |

The health check (`prod-apid-healthcheck`, HTTP `/health` on 8080, 10 s interval, 2 failures)
and the four zonal NEGs (`prod-apid-neg` in a, b, c, f, all attached) stay as they are. The GKE
event "NEG is not attached to any BackendService with health checking" is the NEG controller's
view of a backend service it did not create; it means only that no NEG readiness gate is added.

**Volumes and what Logging keeps.** Logging keeps one in ten 2xx/3xx and 429 request entries and
every other 4xx and 5xx: the `_Default` sink exclusions `cost-audit-alb-success-sample` (load
balancer), `cost-audit-cloud-run-success-sample` (Cloud Run) and `cost-request-429-sample` drop the
rest with `sample(insertId, 0.9)`. Cloud Armor denies are also kept one in ten
(`cost-lb-armor-deny-sample`); they never reach Cloud Run, so the sink's counts below hold none.
`wave_observe.py` reads Logging, so the gate's counts are sampled rows on both arms. Its error
ratios are about ten times the true ones (stricter, never blind); status sets, and so parity,
are unaffected. True volumes come from the BigQuery request sink
`cloud_run_logs.run_googleapis_com_requests_*`, which is complete (it leaves out `/health`
paths). `dailyRequests` holds that volume, its 2xx/3xx share (`successes`) and its 429s (`throttled`; 5 a day in all, all receipts-wait), read 2026-12-14T15:00Z
to 2026-12-15T15:00Z at `ro-prod`, one aggregate query that classifies each `backend` request by
the waves' own rules and scanned 6.5 GB (about $0.04).

**Request minimum per wave** (lead decision on SCA-9164, 2026-12-15; window `ruling: R-20261215-01`).
A stage needs `minCanaryRequests`: half the logged rows its first stage (10% for 15 minutes,
canary.json's `minWindowMinutes`) should show, from the wave's 24 h traffic as Logging keeps it
(a tenth of the successes and 429s, every other error; `wave_plan.logged_daily`). It is at least
10 and at most 300; every other limit is unchanged. A stage that has not reached its minimum
HOLDs until it does: the request count is the clock.

| Wave | 24 h requests (sink) | 2xx/3xx | Logged rows a day | Expected in the 10% hour | Expected in 15 min | Minimum |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 2A | 125,699 | 70,882 | 61,905 | 258 | 64 | 32 |
| 2B | 1,717,692 | 1,714,604 | 174,548 | 727 | 182 | 90 |
| 2C | 692 | 692 | 69 | 0.3 | 0.1 | refused, see below |
| 2D | 29 | 29 | 3 | 0.01 | 0.003 | refused, see below |
| receipts-wait | 2,238,272 | 2,237,942 (429s: 5) | 224,124 | 934 | 233 | 116 |
| P1 | 2,691,485 | 2,691,464 | 269,167 | 1,122 | 280 | 140 |
| P2 | 28,552 | 25,416 | 5,678 | 24 | 6 | 10 (floor; about 25 min) |

2B's count includes `GET`/`HEAD /v1/health`, which the sink leaves out: 132,345, estimated from
13,234 logged 200s and 5 errors. A wave expecting fewer logged rows than the floor in a whole
10% hour (2C, 2D) cannot be planned forward without `--accept-low-traffic "<who accepted>"`,
which `plan` echoes on stderr for the stage receipt.

**Latency cap per wave** (lead decision on SCA-9164, 2026-12-15). The p99 limit is
`min(maxP99Ms, max(1.25 x incumbent, incumbent + 50 ms))` in the same window, so the ratio binds
and the cap only backstops. Load-balancer latency includes the client's transfer, so a wave whose
incumbent is slow needs a cap above it: 1.25 x its slowest route's p99, rounded up to 5 s. Measured
at `ro-prod` from load-balancer logs, 2026-12-14T05:41Z to 2026-12-15T05:41Z, over the rows Logging
kept (every error, a tenth of the successes). Cloud Run's own latency on the sink, 2026-12-14T15:00Z
to 2026-12-15T15:00Z, puts the slowest routes at 2A `update-feed/windows` 11,141 ms, 2B `scores`
1,476 ms, 2C `review/changes` 1,244 ms, P1 688 ms, P2 678 ms and receipts-wait 20,730 ms: no cap
is too tight; 2B's, 2C's and P1/P2's are two to four times looser than the sink would set.

| Wave | Incumbent p99, all routes | Slowest three routes (p99, requests) | Cap |
| --- | ---: | --- | ---: |
| 2A | 9,255 ms | `update-feed/windows` 11,622 ms (17); `download/latest` 10,930 ms (21); `download/windows` 10,467 ms (6) | 15,000 ms |
| 2B | 885 ms | `jit/knowledge-ledger/prompt-snapshot` 15,965 ms (58); `scores` 2,699 ms (43); `static-map` 2,215 ms (24) | 20,000 ms |
| 2C | 1,711 ms | `conversations/count` 7,290 ms (288, no longer in 2C); `review/changes` 1,574 ms (58); `desktop/messages/reconcile` 1,267 ms (245, no longer in 2C) | 10,000 ms |
| 2D | 159 ms | `restore-legacy-conversation-items` 159 ms (3); no other traffic | default 1,000 ms |

The limits are `canary.json`'s, except that the content type is left out (a wave mixes XML,
redirects and JSON), plus each wave's own `stages` and `slo` in `waves.json`. receipts-wait
holds an empty wait about 20 s by design (incumbent day of 2026-12-14: 2,023,561 requests, 5
5xx, 243 404, p50 20.04 s), so its p99 limit is 25,000 ms, under the load balancer's 30 s
timeout. It also rolls back on any apid container restart, or on a pod using more than 80% of
its memory limit. At 100% it holds about 417 waits in flight.

What the collector cannot see: bodies and headers; apid's handler time (load-balancer latency
includes the client's transfer, which is why the 2A downloads show multi-second p99s on the
incumbent); memory between samples (`kubectl top` reads the moment of collection); and log
entries not yet ingested. Restarts are cumulative per pod, so a pod from before the window
counts its old restarts too. Reads use `ro-prod`; only `gcloud compute url-maps validate` and
the patch itself use the `human` tier.

### One stage, step by step

Reads use `ro-prod`; only `validate` and the write use the `human` tier. Never use
`gcloud compute url-maps import`: it substitutes the live fingerprint, so its write is not
fenced (Cloud SDK 578). `gcloud compute operations wait` does not exist in Cloud SDK 578.
Writes go through this function, the same one the route-rule runbook uses (#28604):

```sh
# write_map PUT|PATCH FILE: send FILE as is; stop on any HTTP error (412 = the map changed
# since FILE was built: read it again and start over), then wait until the operation is DONE.
write_map() {
  base=https://compute.googleapis.com/compute/v1/projects/based-hardware/global
  token="$(gcloud auth print-access-token)" || return 1
  curl -sS --fail-with-body -X "$1" -H "Authorization: Bearer $token" -H 'Content-Type: application/json' \
    --data-binary @"$2" "$base/urlMaps/custom-domains-49a4" > op.json || return 1
  op="$(python3 -c 'import json; print(json.load(open("op.json"))["name"])')" || return 1
  while :; do  # each wait call returns DONE or gives up after about 2 minutes
    curl -sS --fail-with-body -X POST -H "Authorization: Bearer $token" --data '' \
      "$base/operations/$op/wait" > done.json || return 1
    python3 -c 'import json, sys; sys.exit(json.load(open("done.json"))["status"] != "DONE")' && break
  done
  python3 -c 'import json, sys; o = json.load(open("done.json")); print(o["status"], o.get("error", "")); sys.exit("error" in o)'
}
```

1. `ro-prod`: confirm the running pods load the wave's units:
   `kubectl --context=gke_based-hardware_us-central1_prod-omi-gke -n prod-omi-backend get pods -l app.kubernetes.io/name=apid -o json`.
   Every pod's `--allowlist=` must include them (`python3 wave_plan.py values --wave W`).
   For a wave with a `boostedRateLimit` route (2B, 2C, 2D), two more reads; refuse the stage
   unless both pass. `wave_plan.py plan` checks only the checkout's `values-prod.yaml` and chart
   (`incumbentRateLimitBoost` in `waves.json`), never the running pods or the incumbent.
   - apid: every running pod passes the boost. This must print `true`:
     `kubectl --context=gke_based-hardware_us-central1_prod-omi-gke -n prod-omi-backend get pods -l app.kubernetes.io/name=apid -o json | jq '[.items[] | select(.metadata.deletionTimestamp == null) | .spec.containers[0].args | index("--rate-limit-boost=100") != null] | length > 0 and all'`
   - The incumbent: on each Cloud Run `backend` revision with positive traffic, `RATE_LIMIT_BOOST`
     equals `rateLimitBoost` in `values-prod.yaml` (100) and `RATE_LIMIT_BOOST_EXEMPT` and
     `RATE_LIMIT_SHADOW_MODE` are unset. Print only those three variables, never the whole env:
     `gcloud run services describe backend --region us-central1 --format=json | jq -r '.status.traffic[] | select(.percent > 0) | .revisionName'`,
     then for each revision
     `gcloud run revisions describe REV --region us-central1 --format=json | jq -c '[.spec.containers[0].env[] | select(.name | startswith("RATE_LIMIT_"))]'`
     must print exactly `[{"name":"RATE_LIMIT_BOOST","value":"100"}]` (read 2026-12-15T09:24Z on
     both serving revisions; the apid check printed `false` then, before the boost install).
   apid applies the boost and Python's default exempt list; without the boost it answers 429 at
   1/100 of Python's limit.
   For a wave with a backend precondition (`routePreconditions` in `waves.json`: conversation reads,
   `GET /v1/conversations` or `GET /v1/conversations/{conversation_id}`; and 2C's review routes),
   read the drift
   list on every serving `backend` revision and pass it to `plan --backend-env ENV.json`. Print only
   the listed names, never the whole env:
   `names="$(python3 wave_plan.py backend-env-names --wave W)"`, then for each revision REV
   `gcloud run revisions describe REV --region us-central1 --format=json | jq --argjson n "$names" '[.spec.containers[0].env[] | select(.name as $x | $n | index($x))]'`,
   collected as `{"REV": [...], ...}`. When a precondition compares backend with apid
   (`sameAsApid` or levers), also pass the installed release, read-only:
   `helm get manifest apid -n prod-omi-backend > MANIFEST.yaml`, then `plan --apid-manifest MANIFEST.yaml`.
   The plan refuses unless that install carries the wave's chart env for every compared name. The
   plan refuses on any of these, against apid's side (the wave's chart env):
   - `OMI_INDEXED_LIST_READS_ENABLED` on `backend` differing from apid's chart value, for the list
     route only (`conversation-list-indexed-reads`; P1). The detail route does not read it. Chart
     env carries `true` from P1 on: roll apid after `backend` serves the flag (#28953), then plan P1;
   - `OMI_HOME_LIST_TRANSCRIPT_V1_CERTIFIED_OWNERS` set on `backend` while P1 serves.
     `OMI_HOME_LIST_TRANSCRIPT_V1_PERCENT` is reported for the exact in-progress capture
     poll (limit 1, offset 0) and blocks broader list shapes. P2 and D1 ignore both.
   - set on `backend` while Go assumes it unset:
     `OMI_LIST_READ_MAX_DOCUMENTS`, `OMI_LIST_READ_BUDGET_SECONDS` (the capture poll's equivalence
     needs both unset), `CONVERSATIONS_V3_HOLDOUT`, `CONVERSATIONS_V3_UID_ALLOWLIST`,
     `LADDER_V1_RETIRE_PRO_ALIAS_ENABLED`;
   - `BUCKET_OBJECT_LAKE` non-empty or a reference (Go's `BlobAbsent` is false for every row only while
     it is empty; Cloud Run omits the `value` of an empty plain variable, so only `valueFrom` marks a
     reference);
   - a default-on switch Go holds on, turned off with a false word (`0`, `false`, `off`, `no`):
     `OMI_LIST_LEAN_SKIP_ENABLED`, `HOME_NEUTRAL_MINIMUM_TITLES` and C4's four Home switches;
   - `DELETION_MARKER_FOUND_CACHE` not set to a false word (its unset default is on);
   - a `HomeConfig` key, `FSR_CONVERSATION_CURSOR_TTL_SECONDS`, `FSR_DELETION_NEGATIVE_TTL_SECONDS` or
     `HTTP_GET_TIMEOUT` whose value differs verbatim from apid's (absent on both is equal).
     `OMI_HOME_VISIBILITY_INDEX_ENABLED` and `OMI_HOME_VISIBILITY_INDEX_PERCENT` are only reported
     for the capture poll and the detail reads, which never consult them. They still refuse a wave
     that routes a broader `GET /v1/conversations`;
   - a mirrored `FIRESTORE_READ_LEVERS` entry (`conversation_list_cursor`,
     `conversation_list_bookmark`, `conversation_list_bookmark_shadow`, `deletion_marker_cache`)
     that is partial (1-99: Go has no per-uid cohort hash) or differs from apid's. apid without the
     levers reads them as 0 and mints no list cursors while Python does.
   `CONVERSATIONS_V3_LIVE_RECAP_COHORT` is reported on stderr, not refused: mounting it is David's
   decision, and until then the detail read refuses rows (`live_recap_cohort_unset`). It reaches
   `backend` from a secret reference (read 2026-12-15T12:35Z), so the read carries its `valueFrom`
   only and the plan reports it. By hand before the first stage: apid's Redis (`prod-omi-backend-config` `REDIS_DB_HOST`, port 13151) is
   the instance Python writes; read one key Python wrote.
   The gate for such a wave needs the window's `omi_apid_conversation_read_refused_total{route,reason}`
   for the gated revision. `wave_observe.py` reads it from Managed Prometheus (the chart's
   `prod-omi-apid` PodMonitoring, #28714) along with scrape coverage and exported series. Any
   non-zero count holds the stage, and so does a window where, at any minute, fewer of the
   revision's `/metrics` targets were up than kubectl lists pods for it (`refusals-unscraped`; a
   pod Prometheus never discovered counts against coverage), exports no series of the counter (`refusals-unexported`;
   apid must pre-initialize its route/reason series), or has a series with fewer than two samples
   in the window, which `increase()` cannot count (`refusals-unsampled`). No flag accepts any of these: an unknown
   count is never read as zero.

   **Drift while routed** (SCA-9167). Python reads the drift-list variables per request, so a
   `backend` roll can break a wave that `plan` cleared. For a wave with backend preconditions
   (2C, P1, P2, and the conversation waves), `wave_observe.py` reads the drift names on every
   serving `backend` revision when it collects (only those names; a secret reference stays a
   reference), and `gate` returns `ROLLBACK` on any refusal `plan` would make, reported as
   `drift:<revision> (<precondition>): <variable> ...`. An observation without that read is refused.
   The read is taken at collection, not throughout the window: a roll and roll-back inside one
   window is not seen.

   Nothing runs the gate after a wave reaches 100%. `wave_plan.py drift MAP.json --backend-env ENV.json`
   checks every wave the live map routes above 0 against the serving backend and exits 1, naming
   the wave, revision and variable, when one has drifted. Until a caller exists (Release's decision),
   **re-check by hand at every `backend` promotion while any such wave is routed**, after the new
   revision takes traffic, at `ro-prod`:

   ```sh
   gcloud compute url-maps describe custom-domains-49a4 --global --format=json > MAP.json
   names="$(python3 wave_plan.py backend-env-names)"   # every wave's drift names
   for REV in $(gcloud run services describe backend --region us-central1 --format=json \
       | jq -r '.status.traffic[] | select(.percent > 0) | .revisionName'); do
     gcloud run revisions describe "$REV" --region us-central1 --format=json \
       | jq --arg r "$REV" --argjson n "$names" '{($r): [.spec.containers[0].env[] | select(.name as $x | $n | index($x))]}'
   done | jq -s add > ENV.json
   python3 wave_plan.py drift MAP.json --backend-env ENV.json
   ```

   Exit 1 means `plan --from-weight <stage> --to-weight 0` for each named wave, from a fresh describe.
2. `ro-prod`: `gcloud compute url-maps describe custom-domains-49a4 --global --format=json > MAP.json`,
   then `python3 wave_plan.py current MAP.json --wave W` must print the stage you expect.
3. `python3 wave_plan.py plan MAP.json --wave W --from-weight F --to-weight T > patch.json`. The
   body carries MAP.json's fingerprint unchanged.
4. `human` tier: validate the whole planned map:
   `python3 -c 'import json,sys; m=json.load(open("MAP.json")); m.update(json.load(open("patch.json"))); [m.pop(k, None) for k in ("kind","id","creationTimestamp","selfLink")]; json.dump(m, sys.stdout)' > planned.json`,
   then `gcloud compute url-maps validate --source=planned.json --global --load-balancing-scheme=EXTERNAL_MANAGED`.
5. `human` tier: `write_map PATCH patch.json`. A 412 means the map changed since step 2: start
   again from step 2. Keep `done.json`.
6. `ro-prod`: describe again; `current` must print `T`.
7. `ro-prod`, early read: about 5 minutes after the write ended (plus the 5-minute log lag),
   `wave_observe.py` over that short window and `gate`. `ROLLBACK` here acts at once (step 9).
8. `ro-prod`, decision: after at least 15 minutes (`ruling: R-20261215-01`) and the wave's request minimum, `wave_observe.py` over the stage's window
   (`--baseline` the previous stage's OBS.json at 100%) and `gate`. `ADVANCE` means step 2 for
   the next stage; `HOLD` means wait and observe again; `SERVING` closes the wave.
9. On `ROLLBACK`: `plan --from-weight T --to-weight 0 > inverse.json` from a fresh describe, and
   `write_map PATCH inverse.json`.

The stage receipt keeps the fingerprints before and after, `done.json`, OBS.json and the gate
result, with its `routes` levels and `accepted_unobserved`.

Installs and rollbacks roll under live traffic (Prod wiring, above). They refuse only a release
that would drop a unit a live route still needs.

### status-poll

SCA-9171 uses one anchored path regex and an exact GET method match. Before sending traffic,
verify the serving digest and allowlist, confirm Go Batch admission is producing handles,
and validate the candidate with `gcloud compute url-maps validate --global
--load-balancing-scheme=EXTERNAL_MANAGED --source=PLAN.yaml` before the nonce-gated probe.
The [URL map guide](https://cloud.google.com/load-balancing/docs/url-map-concepts) includes
global external load balancers, while the [REST reference](https://cloud.google.com/compute/docs/reference/rest/v1/urlMaps)
lists a narrower scope for path regexes. If validation fails, keep the weight at zero.
The URL map rejected the bounded repeat `{64}`. Match GET on `bp_go_` followed by one or
more lowercase hex digits, with or without a query. The handler checks the exact 64-digit
length. HEAD, DELETE, release-hold, empty or non-hex suffixes, Python jobs and receipt waits
retain their existing targets.

The measured pre-admission baseline for Go handles was zero. The historical Python volume
does not size this wave. Record the low-traffic acceptance when planning forward and use
the standard 0 → 10 → 100 stages with a 15-minute window and at least 10 logged requests
(ruling: R-20261215-01). Check the deletion gate hit share and errors. On regression,
plan directly to zero. Python retains its session handler.

### user-migration

At weight zero the production chart mounts [one writable route](routes/user-migration.txt)
using `--mode=routes`. Other units keep their read-only selections. Confirm the installed
digest, allowlist, existing encryption secret reference and separately approved Firestore
write permissions before routing. No traffic volume has been measured for this wave, so
forward plans require named low-traffic acceptance.

Only POST on `/v1/users/migration/batch-requests` splits between backend-sync and apid.
The original backend-sync rule remains below it for other methods and rollback. Observe
against backend-sync at 10%, advance to 100% only after the gate passes, and plan to zero
to remove just the POST rule.

### Offline Go-default candidate (SCA-10339, R-20261230-02)

Use the exact serving revisions. From the repo root, with a private scratch directory
in `$D`, a fingerprinted Python-default URL map in `$D/saved.json`, and sanitized
load balancer shapes in `$D/shapes.jsonl`. Active Go rules must already be method-scoped
routeRules. A carried methodless Go path rule also takes OPTIONS, so re-plan those waves
separately and take a fresh snapshot before attempting the inversion.

```sh
OMI_ROLE=all backend/.venv/bin/python backend-go/tools/routeburndown/python_routes.py > "$D/python.json"
(cd backend-go && go run ./cmd/apid --dump-routes --mode=all) > "$D/go.json"
cd backend-go/deploy/apid
python3 wave_plan.py convert "$D/saved.json" --default-backend apid \
  --apid "$D/go.json" --python "$D/python.json" > "$D/candidate.json"
python3 wave_plan.py diff "$D/saved.json" "$D/candidate.json" --replay "$D/shapes.jsonl" \
  --apid "$D/go.json" --python "$D/python.json"
python3 graduate.py next --map "$D/saved.json" --apid "$D/go.json" --python "$D/python.json"
```

Each JSON line represents one distinct shape, e.g.
`{"method":"GET","path":"/v1/conversations","query":"limit=1","headers":[["x-example","test"]]}`.
Preserve routing-relevant query encoding, repeated fields and header presence. Use synthetic
identifiers and no credentials. The replay compares weighted targets for the union of both dumps,
rule boundaries, predicates and supplied shapes. Only an unknown path moving from the Python
default to Go is exempt. Existing rules (including sync, integration, listen and Go slices)
win first. One OPTIONS fallback protects preflights. Only dynamic siblings share a literal
resource prefix, so unknown descendants of that prefix can still reach Python. Dark Go routes
and other methods on known paths retain their old Python fallback. The generator refuses
more than 90 templates, 900 rules or 900 predicates.

This is an offline candidate only. Zero moves on samples cannot establish 24-hour coverage
or HTTP 404 behavior. Release must verify complete 24-hour coverage, validate the map with
Google, and retain the saved map for fingerprint-checked `restore`. Check the rendered release against the same inventories:

```sh
python3 wave_plan.py guard "$D/candidate.json" "$D/apid.yaml" --apid "$D/go.json" --python "$D/python.json"
```

For an apid default the guard regenerates the Python exceptions and checks routed units
against the rendered allowlist. Missing dumps fail closed. Install and rollback dump routes from
the candidate image and the admitted Python source. Do not apply this candidate or bypass the guard.
Python backfills remain open.

`graduate.py list` shows every route. The weight is the highest observed slice, including
wave query predicates. It does not prove whole-route graduation. Supply `--revision SHA`
and `--evidence FILE` for traffic ranking and qualification. The private JSON input is
`{"revision":"SHA","routes":{"GET /v3/memories":{"oracleGreen":true,"goRequests":10,"pythonRequests":0,"qualifiedAt":null}}}`.
Use the merged oracle result for that revision. Registration in `parity/port_goldens/units.json`
alone proves nothing. A UTC `qualifiedAt` attests **all** R-20261222-01 item 2 conditions,
including the declared sample, time, safety and rollback checks. Null means checked and
not yet qualified. Omission means unknown. At 24 hours after qualification, cleanup takes
precedence over any new port. Set `cleanupVerified` only with evidence that both the switch
and Python fallback are gone. The tool recommends work and grants no ramp or deletion authority.

`test_prod_env.py` runs in the shared local and CI check manifest. It compares Helm output
against the composed production overlay for backend, sync and integration, including Secret
Manager references and versions. Live-only values still need serving-revision checks.
