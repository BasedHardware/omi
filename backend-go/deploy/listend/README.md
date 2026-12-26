# listend

By default the chart has zero replicas, no NEG, zero external canary traffic and
zero edge audio. The protected first-install workflow still pins the relay and
paired receiver, and its inverse only removes the untouched dark revision.
This chart never writes a URL map. No external writer or activation is enabled here.

## Direct admission remains at zero

The chart only accepts `directPercent: 0`. It omits the environment variable
so image-only upgrades keep the pinned manifest and the binary defaults to
zero. It provisions no identity, credentials, deployment policy or direct
clients. Image and LEP1 operations reject positive, indirect or ambiguous
direct settings on the Deployment and pods. Neither operation can authorize
a direct canary. They keep the external route and their existing inverses.

For a full 24-hour window after all ready replicas expose the new counters,
compare successful starts with elapsed socket minutes using the same scrape
targets and window. Exclude web and live words for the relay's mobile
`/v4/listen` denominator. Include failed local handshake classes in that
denominator. A rejected upstream upgrade contributes neither counter.

```promql
sum by (class) (increase(omi_listend_socket_starts_total{job="prod-omi-listend",class!~"web|live_words"}[24h]))
sum by (class) (increase(omi_listend_socket_seconds_total{job="prod-omi-listend",class!~"web|live_words"}[24h])) / 60
```

Each successful upgrade has one class. `candidate` passes the local mobile
wire checks using an unverified subject. `custom_stt`, `unsupported`,
`no_receipt`, `subject` and `mobile_shape` explain local exclusions.
`direct_batch` counts actual direct upgrades. The counters include active
sockets through the last scrape and restart with the process. The candidate
fraction at zero is an upper bound among observed relay sockets. It cannot
prove Firebase, cohort, account, policy or custody eligibility. It excludes
traffic bypassing this relay. Do not use STT decisions as socket minutes.

Require fresh, complete scrapes and successful readiness on every expected
replica. At zero, `omi_listend_direct_percent`, `omi_listend_direct_ready`
and `omi_listend_active_sessions{admission="direct_batch"}` must all be
zero, with zero new direct starts. Missing samples are unknown. A positive
percentage requires installed adapters and the current
[policy snapshot](../../internal/adapters/listenbatch/README.md#deployment-policy).
Local readiness alone cannot prove remote permissions or a successful write.
If evidence is missing or mismatched, stop promotion. For an image regression
use the previous pinned digest through the existing image inverse. Verify
the old pods drain, the route and LEP1 percentage are unchanged and the
proxy serves new sockets. A future direct rollout needs its own protected
return to zero and confirmation that existing direct sockets have drained.

## Prepare, advance and reverse the relay canary

1. Save the deployed Helm revision and image, then prepare the candidate with a
   pinned relay digest, positive replicas, the private production upstream, Firebase
   project, NEG name and a dedicated backend service with a `listend` name segment. Verify the service points at
   that NEG and the ready pods run the approved image. Keep the incumbent healthy.
   The relay's `edgePercent` controls LEP1 **within** relay sessions. A separate
   `route.canaryPercent` is the intended external share of new /v4/listen sockets.
   Start with `route.canaryPercent=1` and `edgePercent=0`. The image publisher
   (`listend-image-only`) and the zero-replica `listend-dark-apply` and
   `listend-dark-rollback` rehearsal do not activate the canary.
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
4. After the writer verifies the live share, session failures, reconnects and
   first-text latency against the incumbent, prepare the next share (25, then
   100). Save a new admission file per share using the **original unsplit**
   `before`, the new rendered route annotation and current receiver readback.
   Run `python -m scripts.listend_routes admission-25.json --advance live-1.json`,
   then repeat with `admission-100.json` and a fresh `live-25.json` after the
   next evidence check. The planner reconstructs the previous split and rejects
   drift before emitting a patch with the live fingerprint. At 100% the rule
   names just the relay and its URL-map test is restored when the map uses tests.
   Edge audio is a separate cohort. Check VAD shadow mismatch below 0.1% and
   rotations per session-hour within 2% before expanding it.
5. To stop new admissions, run the command with the admission file for the
   **currently applied** share and `--inverse live-map.json`.
   It requires the precise expected post-install map and a fresh fingerprint.
   Apply through the same protected writer. On drift, stop and reconcile.
6. Keep the relay up for established sockets. After route propagation, Release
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

## Live LEP1 sample and kill switch (SCA-9616)

Only Omi Control Release operates this after separate pre-live approval and
under SCA-2225 production writer custody. Keep the existing 100% external
route. The 1% cohort hashes a token subject across eligible users and has
no staff restriction. Never use a dark rollback (uninstall), route inverse,
or historical Helm rollback for this switch.

1. Release records the reviewed main SHA, Deployment UID, generation,
   pinned image and full OCI source SHA from the reviewed image build.
   The observer reads only the named Deployment from Kubernetes. The
   protected Actions job verifies OCI provenance, the deployed Helm release,
   computed values, serving pod UIDs and URL map fingerprint under the prod
   lock. It checks capacity, private upstream, Service/NEG and the
   dedicated unweighted `/v4/listen` rule. Stop on drift. Margin owns receiver
   configuration. Require explicit enabled trust and shadow env on all serving
   receiver pods, matching relay pod CIDRs, and fresh GMP bulk scrapes before
   promotion. Pod-range trust does not authenticate an individual relay.
2. In **Upgrade Backend Listen Helm Chart**, use a new main dispatch with
   `environment=prod`, `branch=main`, `expected_sha` equal to that workflow
   SHA, `listend_source_sha` and `listend_image` from the running relay,
   and all unrelated inputs at defaults. Keep break glass off.
   For **listend-edge-one** leave `helm_revision` blank and pass the
   current `ARMED` value of `listend_guard` as described below. Actions
   pins Helm revision N, checks it again in the final renderer, then
   verifies N+1 after rollout and drain. Deployment generation is a
   separate fence. Any rescale, replacement or unexpected generation
   change needs Release reconciliation.
   **Kill switch** uses **listend-edge-zero** with the original image and
   source, fresh reviewed main, and the exact `OBSERVED` revision and
   `listend_guard` (original arm plus forward run ID and forward SHA).
   The current deployed revision and Helm description must still match
   that operation. Never replace the receipt revision with a newer one.
   An unready relay can roll back if its controller has observed the exact
   pinned generation. Promotion and post-rollback verification still
   require full readiness. Receiver and telemetry failures do not gate the inverse. On a failed
   run have the protected writer owner reconcile the Helm operation
   and actual pods first, since atomic recovery can advance the revision.
3. Confirm the next deployed revision, ready and updated replicas equal to
   desired, every serving pod at the target percent, previous UIDs drained
   and gone, and unchanged route, NEG, image and capacity settings. Compare
   socket counts, reconnects, failed handshakes, first-text latency and
   `increase(omi_listend_socket_close_errors_total[10m])` with baseline.
   Watch `omi_listend_active_sessions` by pod and admission during the drain.
   Do not expect the live relay's total session count to go to zero.
4. For prod-omi-gke / prod-omi-backend, check
   `sum(increase(omi_listen_edge_batches_total[10m]))` over complete post-drain
   scrape windows. Require positive batches after promotion. Healthy sockets
   can mask passthrough. Revert for socket degradation, lost trust or missing
   evidence. After rollback verify zero active edge sessions and no further
   batch increases with healthy scrapes. Missing series alone prove nothing.
   Margin owns shadow mismatch below 0.1% with nonzero compared windows,
   rotations per session-hour within ±2% of direct eligible sessions, and
   the subsequent 24h equal-session CPU, pod and cost readback. No expansion
   is authorized here.

### Arm before edge-one

On omi-control-01 use a durable, reviewed main checkout and the reviewed
Release workspace. Keep the writer slot, existing GitHub dispatch custody,
Python 3.11 with PyYAML, and a lingering systemd user manager for the
whole run. This unit is separate from the m5 URL-map guard.

Use the existing read-only prod context for `kubectl -n prod-omi-backend
get deployment prod-omi-listend -o json`. Confirm the runner cannot list
or watch Secrets. Do not provision a host Helm reader. Confirm Release's
existing GitHub identity can read run and artifact metadata for this repo
and dispatch the protected workflow. If either capability is unavailable,
stop before arming and report to Release. No permission changes here.
Bind only the existing read-only Grafana `OMI_PROMETHEUS_TOKEN` via the
operator's protected systemd environment file (`GRAFANA_BINDING` below).
Do not copy tokens into command arguments or the user manager environment.

Set the five verified pins from step 1. In Bash, run this preflight first.
A missing binding or failed read blocks promotion. Preflight has no
dispatch path. It checks the pinned zero, both scrape sources and baseline.

```bash
source "$HOME/.local/bin/gcp-agent-env.sh" ro-prod || exit 1
umask 077
guard_dir=$(mktemp -d "${XDG_RUNTIME_DIR:?}/lep1.XXXXXXXX") || exit 1
GUARD_STOP_FILE="$guard_dir/stop"
printf 'Keep stop path %s\n' "$GUARD_STOP_FILE"
service=(systemd-run --user --collect --same-dir -p Restart=no -p UMask=0077
  -p "EnvironmentFile=${GRAFANA_BINDING:?}" --setenv=CLOUDSDK_CONFIG
  --setenv=KUBECONFIG --setenv=CLOUDSDK_CORE_DISABLE_FILE_LOGGING --setenv=CLOUDSDK_PYTHON
  --setenv="PYTHONPATH=${RELEASE_WORKSPACE:?}/infra/rollout/bin")
observer=("$(command -v python3.11)" .github/scripts/listend_edge_guard.py
  --image "${LIVE_IMAGE:?}" --source "${LIVE_SOURCE_SHA:?}" --control "${REVIEWED_MAIN_SHA:?}"
  --uid "${LIVE_UID:?}" --generation "${LIVE_GENERATION:?}" --kill-file "$GUARD_STOP_FILE")
"${service[@]}" --unit=omi-lep1-preflight --wait --pipe -p RuntimeMaxSec=4min "${observer[@]}" --preflight
```

Only after exit 0 and separate pre-live clearance, Release runs in the
same shell (150 minutes includes baseline, arm, observation and final reads).
Never restart automatically after an uncertain dispatch.

```bash
"${service[@]}" --unit=omi-lep1-guard -p RuntimeMaxSec=150min "${observer[@]}" --watch
systemctl --user status omi-lep1-guard
journalctl --user -u omi-lep1-guard --since "5 minutes ago" -f
```

Check the current invocation's logs and pins. To revoke, `touch "$GUARD_STOP_FILE"`,
reconcile queued runs and protected readback, then stop the unit with
`systemctl --user stop omi-lep1-guard`. Release owns the pinned
`listend-edge-zero` inverse in step 2 and verification in steps 3–4. Retire this runner by reverting
its change only after reconciliation. Never resume with the same stop path.

Wait for this invocation's `ARMED`. Release alone dispatches step 2,
once, after separate GO. Copy the full arm string into `listend_guard`.
Capture the exact numeric run ID from that dispatch response
(`return_run_details=true`). In the same private directory, hand it to
the observer immediately. Never infer the ID from the latest run.

```bash
printf '%s\n' "${FORWARD_RUN_ID:?}" > "$guard_dir/id.tmp" &&
  mv "$guard_dir/id.tmp" "$guard_dir/forward-run"
```

Require `OBSERVED` within 20 minutes of arm. The guard checks first-attempt
success on the reviewed workflow SHA, the run's single unexpired artifact
name (`lep1-<revision>-<run>-<arm hash>`, also the Helm description),
and the ready Deployment at exactly the next generation. Retain that line
for manual inverse. The arm deadline only gates promotion. It does not
expire the inverse during verification.

An expired arm, failed upload, ambiguous dispatch, missing receipt, drift
or unexpected exit can leave live traffic changed. Stop, keep the writer
slot clear and immediately escalate to Release to reconcile the run,
including queued work. Without verified evidence there is no automatic
recovery. Do not retry, guess pins or use a historical Helm rollback.
The stop file transfers rollback to Release and cannot recall submitted
runs. Keep this workflow available until zero is verified before reverting
the control code.

The guard samples 10-minute windows every two minutes for 90 minutes,
with a 90-second limit per read. Local Listen Prometheus retains first-text
buckets filtered from GMP. GMP supplies relay health. Compare session
failure fraction, first-text p95, classified reconnect fraction and close
errors with interpolated p90 at the same UTC time on the previous seven
days (at least five samples). Mask reconnect and close noise for windows
starting before 60 minutes after deployment and require accompanying
session or upgrade errors. Session and latency regressions, upgrade 5xx
above 0.5% on at least 100 requests, missing evidence, failed scrapes,
zero batches or comparisons, and mismatch at or above 0.1% remain active.
Before arming, roll out the receiver metrics to every accounting replica.
At 1%, compare LEP1 live session failures, windowed first-text p95 and
classified reconnects separately against those same historical limits.
Reconnects belong to the socket that ended, even if it resumes directly.
Require at least 20 classified LEP1 sessions, 20 first-text observations
and 20 classified LEP1 ends per window. This minimum gives one observation
in the upper 5% of a latency sample. Sparse reads count as unhealthy from
the first poll, so low traffic can trigger edge-zero.

LEP1 batch sessions owe no live text. An internal batch close (1011) is a user fault.
Allow at most two confirmation reads after the deadline if the final read
is unhealthy. Three consecutive unhealthy reads dispatch
one edge-zero bound to the recorded forward receipt, image and source.
The workflow requires fresh main. A change to the reviewed writer or chart
stops the guard for Release intervention. Follow the printed run ID through
step 4 above. Dispatch alone does not establish recovery. A healthy result
ends verification at 1% and grants no expansion.

## Live image upgrade and its inverse (SCA-9683)

Omi Control Release runs this under the same lock. It replaces only the relay
digest. Route, NEG, replicas, edge percentage and every other value stay.

1. Publish the image with `gcp_backend.yml` `listend-image-only` and record
   the digest, its source SHA (an ancestor of main) and the current Helm
   revision. Save the running digest and its source SHA for the inverse.
2. Dispatch **listend-image** with the same pinned fields as the edge modes,
   `listend_image` set to the new digest and `listend_source_sha` to its source.
   The job verifies the image's OCI revision, refuses the running digest, and
   lets Helm apply only a render that differs from the live revision in the
   image. Pods roll at the chart's 25% surge and unavailability: each old pod
   stops taking new sockets, drains for up to 120s, and its clients reconnect
   to a ready pod. The job then waits until every previous pod is gone and
   every ready pod runs the new digest.
3. **Inverse:** dispatch **listend-image** again with the previous digest, its
   source SHA and the new revision. It is the same reviewed path in reverse.

Offline from the repository root with Helm 3, Python 3, PyYAML and jq, run
`omi-heavy run -- python3 -m unittest discover -s .github/scripts -p 'test_listend*.py'`.
