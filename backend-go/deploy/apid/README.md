# Dark apid

The Deployment starts at zero replicas. A selectorless ClusterIP reserves a
private name. No route or pod endpoint is published, even on scale-up.
Positive replicas require an immutable image digest and a Redis for the
read-only desktop unit's readiness check (`redisHost`, default placeholder
`redis-dark`, at `redisPort`, default 6379). No other units are admitted. The tag is only for zero-replica renders.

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

- serves `--mode=read-only --allowlist=desktop,updates` on `0.0.0.0:8080`
  (only read-only mode may leave loopback; ops stays on loopback);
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
weight 0. Release installs it only through `.github/workflows/gcp_backend.yml`:

1. `mode=apid-image-only` builds `Dockerfile.apid` for linux/amd64 from the admitted
   SHA and pushes `gcr.io/based-hardware/apid` (`<sha7>` and a `tree-v1-<tree20>` tag
   reused while `backend-go/` is unchanged). The run summary names the digest.
2. `mode=apid-install` with `apid_digest` checks that the image carries the admitted
   revision or backend-go tree and that the `prod-omi-apid` account exists, then runs
   `helm upgrade --install prod-omi-apid` with `--set canary.weight=0
   --set trafficEnabled=false` after `values-prod.yaml`, and verifies 2/2 ready pods
   on that digest and the `prod-apid-neg` annotation. It sends no traffic.
3. `mode=apid-rollback` with `apid_helm_revision` restores an earlier weight-0 revision.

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
