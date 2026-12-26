# Cloud Run plugins rollout guard

This policy is proposed for [SCA-6076](mention://issue/01a23005-0421-74ba-932a-37660ebc6ea0).
David Zhang is the requested observability policy approver and may name a delegate
in the issue. Release (Omi Control Release, Sol) owns progression and rollback.
Record the named approver's decision on the reviewed Git commit, including the
sample bounds, the 1% cap, and the independent-control path for attribution.
Release also needs a fresh scoped promotion ruling from Luna. With either ruling
outstanding, the candidate stays at 0%.

## Evidence and decisions

The evaluator reads native Cloud Monitoring `run.googleapis.com/request_count`
DELTA counts by project, region, service, revision, and response code class.
Counts include requests reaching the revision. Keep the existing service alerts
and ingress health watch active for failures upstream of the revision. Include
all response code classes in the denominator and all 5xx in the numerator.
Each delta belongs to the interval containing its end timestamp, `(start, end]`.
Allow one full publish period after converged traffic before the first window
starts, then use UTC minute boundaries and wait 600 seconds after each window
ends to score it. Use a separate exact-revision query for each scored revision
under one `ro-prod` reader, eight-page budget and 120-second deadline. An
incomplete query on either side holds the stage.

Each compared revision needs at least 100 requests and 30 effective requests
per window. These are native counts with weight one, so the 100-request floor
also clears the effective-sample floor. The shared comparison trips on a
candidate rate more than 25% above the inverse with at least 10 candidate
5xx and one-sided p ≤ 0.01 within that window. The candidate also trips if its
observed 5xx rate exceeds 1% with at least 100 requests, even if the inverse is
sparse or absent. At 100%, this cap and sample floor are the absolute readback.
The cap is an operational bound on the observed rate.

| Candidate / inverse | Required evidence |
| --- | --- |
| 10% / 90% | One 30-minute settled comparative window and attributed retained-route smoke through the approved candidate tag. |
| 95% / 5% | Two consecutive 60-minute settled comparative windows under the same generation and traffic split. Use `T/T+60m` and `T+60m/T+120m` as the bounds in RFC 3339, with the shared boundary counted once. Both windows must pass independently. Require attributed retained-route smoke for the stage. |
| 100% / 0% | One 30-minute settled absolute window under the converged 100% generation and the 30-minute health watch. Require attributed retained-route smoke and retired-route 404s. |

At 5%, the incumbent needs 100 actual requests **in each hour**. Expect about
2,000 total requests per hour just to reach that floor on average. Use natural
traffic to assess feasibility before requesting either split. If expected
traffic cannot meet the floor for both revisions in every required window,
hold at the current approved split and reassess during a busier period. At either comparative step,
`NO_COMPARATOR` or `INSUFFICIENT_DATA` holds. At 100%, `INSUFFICIENT_DATA` leaves the
readback open. Keep the current split and health watch while Release and the
named approver decide. A retry uses a fresh, predeclared window under the same
generation, or a fresh full two-hour bake at 95%. Persistent low volume needs a
new scoped ruling or a separately authorized step-back. A partial pass, pooled
samples, synthetic traffic, and an absolute-only receipt at 95% cannot clear
the comparator requirement. If either 95% window trips, stop the bake.

## Run each step

1. On SCA-6076, pin the approved product commit and config, staging receipt,
   candidate `plugins-a1d6219b5cc7-46856452200-1`, inverse
   `plugins-00090-ks9`, and the immutable plan and authorization refs. Check
   readiness, source SHA and digest, the exact split, and equality of
   `metadata.generation` and `status.observedGeneration` using `ro-prod`.
   Record the successful read time as the conservative serving boundary.
2. Outside the sample window, send bounded, credential-free `GET /` probes
   with unique trace IDs and no query string. At 10%, require the
   Release-approved candidate tag URL and check that the tag points to the
   candidate revision. If the tag is unavailable, hold the step. At 95% and
   100%, the normal serving URL can be used with the same log attribution
   check. Set `X-Cloud-Trace-Context` to the
   generated trace ID with span and sampling suffix `/1;o=1`. Match at least
   one 2xx to a Cloud Run
   **request** log in the probe time range using the probe trace, project
   `based-hardware`, location `us-central1`, service `plugins`, exact candidate
   `revision_name`, method `GET`, and exact root path. Allow for success-log
   sampling and stop after the predeclared probe budget (at most 60 attempts
   per stage with 5-second request timeouts). Missing candidate attribution
   holds the stage. Use a field projection that returns only status, timestamp
   and revision, with the trace and route predicates in the query. Keep only
   timestamp, route template, status, revision and
   matched count in the shared receipt. At 100%, also check former
   `GET /chatgpt/`, `GET /chatgpt/redirect`, `GET /chatgpt/stats`,
   `GET /setup/mentor` and `POST /mentor` with an empty JSON body. Require 404
   and candidate attribution for the retired-route checks.
3. From the pinned Omi checkout, after settling the predeclared window, run

   ```sh
   timeout 130s python3 backend/scripts/guard_eval.py --service plugins \
     --candidate plugins-a1d6219b5cc7-46856452200-1 \
     --inverse plugins-00090-ks9 --window "$WINDOW"
   ```

   At 100% append `--absolute`. Keep the inverse argument for the receipt,
   while the Monitoring request for this mode reads only the candidate.
   Record JSON output and exit status (0 PASS, 1 TRIP, 3 NO_COMPARATOR,
   4 INSUFFICIENT_DATA). A timeout or failed read without a valid receipt holds.
   Re-read the live generation and exact split after scoring. Invalidate the
   stage evidence if either changed. Associate each aggregate receipt with the
   plan, generation, window, mode and evaluator commit. Publish aggregate
   evidence only. Leave request bodies, URLs, tokens and trace IDs out of the
   shared receipts.

## Attribute a rollback in the same Release run

The Release checkout's `owners/release/runbook.md` governs the rollback command.
Have the scoped ruling explicitly approve this plugins evaluator as a separately
ruled control for both modes, including the exact inverse. Pin the Release
checkout and verify `infra/rollout/bin/rollback_attribution.py --identity` against
the reviewed SHA-256. The independent-control tool checks live attribution.
Release reruns the pinned plugins evaluator for the exact settled window that
tripped and verifies the receipt before constructing the packet.

- Use the same `plan_ref` (immutable ruling reference) and `serving_generation`
  in `rollout` and `observation`. Under `rollout` set `project_id`,
  `location`, `service_name`, `revision_name`, `inverse_revision` and
  `serving_since` from the pinned plan and converged serving readback.
- Under `observation.resource`, set `type` to `cloud_run_revision` and
  `labels` to the exact project, location, service and candidate revision.
  Set `query_ref` to the fresh aggregate receipt and `trip` to true only
  after the matching guard returns TRIP. Omit `rollout.guard` for this
  independently scored control. Other failure signals require their own ruling.
- Run `timeout 40s python3 infra/rollout/bin/rollback_attribution.py packet.json
  --independent-ruling "$PLAN_REF"` from the pinned Release checkout. Check
  `AUTHORIZED`, guard SHA, plan, query, live project, region, service,
  revision, generation and inverse against the planned command. On refusal,
  mismatch or intervening traffic change, hold and escalate to Release.
- With the scoped approval and same-run receipt, Release can execute the
  named inverse under `prod-operator`:

  ```sh
  gcloud run services update-traffic plugins --project based-hardware \
    --region us-central1 --to-revisions plugins-00090-ks9=100
  ```

  Read back converged incumbent 100% and candidate 0%, then record the
  attribution receipt and actual traffic on SCA-6076. After a timeout,
  reconcile actual traffic before considering another action.

[Cloud Run request metric](https://docs.cloud.google.com/monitoring/api/metrics_gcp_p_z#run)
· [Monitoring time series API](https://docs.cloud.google.com/monitoring/api/ref_v3/rest/v3/projects.timeSeries/list)
· [Cloud Run request logs](https://docs.cloud.google.com/run/docs/logging)
