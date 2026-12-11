# Receipt long-poll route (SCA-8243)

`POST /v2/sync-local-files/receipts/wait` holds a request for up to 20 s on a Redis wake and uses almost no CPU.
The `api-omi-me` matcher routes only the exact `/v2/sync-local-files` path to sync. The wait therefore falls
through to `backend`, where at concurrency 20 each wait holds a slot. By 12-10 the waits were 253 of backend's
~342 in-flight requests, about 20 extra instances (~$65-75/day). The measurements are in omi-workspace
`data/reports/2026-12-10-cloud-run-spend-audit.md`, lever L1.

The target is Cloud Run `backend-integration`: same image and router, concurrency 80, p95 11.8 slots in use. It
is reached through its own LB backend service `custom-domains-api-omi-me-receipts-49a4-be`, which carries the API
Cloud Armor policy (120 requests/min per `Authorization`). The existing `prod-omi-backend-integration` backend
service is not used because its policy allows 30 requests/min per IP: more than about ten phones behind one NAT
would get 429s. No new Cloud Run service or deployer target is needed, so the route always serves the released
integration image.

## Prerequisites (all before the NEG, the backend service or `stage 0 10`)

- Release has validated the 10% candidate and its inverse against the live map (planner output for
  `--from-share 0 --to-share 10` and `--from-share 10 --to-share 0`), and names the LB operator.
- A separate scoped Margin GO for the 10% canary is recorded on SCA-8243. The 100% stage needs its own GO.
- The new backend service is in the edge-429 storm alert (`.github/monitoring/api_edge_429_policy.json`, applied by the
  next production deploy).

## Operator steps

An LB operator (`compute.networkEndpointGroups.create`, `compute.backendServices.create/use`,
`compute.urlMaps.update`) runs these. Agent tiers cannot.

```bash
P=based-hardware
gcloud compute network-endpoint-groups create custom-domains-api-omi-me-receipts-49a4-neg \
  --project=$P --region=us-central1 --network-endpoint-type=serverless --cloud-run-service=backend-integration
gcloud compute backend-services create custom-domains-api-omi-me-receipts-49a4-be \
  --project=$P --global --load-balancing-scheme=EXTERNAL_MANAGED --protocol=HTTPS --timeout=30s \
  --enable-logging --logging-sample-rate=1.0 --security-policy=prod-omi-backend-api-cloud-armor-policy
gcloud compute backend-services add-backend custom-domains-api-omi-me-receipts-49a4-be --project=$P --global \
  --network-endpoint-group=custom-domains-api-omi-me-receipts-49a4-neg --network-endpoint-group-region=us-central1
```

Each stage reads the live map, builds a fingerprint-fenced patch, and applies it (from `backend/`):

```bash
stage() {  # stage FROM TO; stages are 0, 10 and 100; any lower share is a rollback
  gcloud compute url-maps describe custom-domains-49a4 --project=$P --format=json > /tmp/urlmap.json &&
  python3 -m scripts.receipts_wait_route /tmp/urlmap.json --from-share "$1" --to-share "$2" > /tmp/patch.json &&
  curl -fsS -X PATCH -H "Authorization: Bearer $(gcloud auth print-access-token)" -H 'Content-Type: application/json' \
    "https://compute.googleapis.com/compute/v1/projects/$P/global/urlMaps/custom-domains-49a4" -d @/tmp/patch.json
}
stage 0 10     # canary: 10% of waits to integration, only after every prerequisite above
stage 10 100   # after one clean peak hour and a second scoped Margin GO
stage 100 0    # rollback from any stage: removes the rule; waits fall back to backend
```

The planner refuses unless the live rule is exactly the expected stage. The fingerprint makes a concurrent map
edit fail with 412 instead of overwriting it. Unrelated matchers and rules pass through unchanged.

## Guards (one peak hour at 10%, against the same hour the day before)

- **Primary:** LB 429/403/404/5xx share for the receipt-wait path on `custom-domains-api-omi-me-receipts-49a4-be` against
  the incumbent arm. An edge denial or misroute never reaches the handler, so only the LB sees it.
- `event=sync_receipts_wait` outcomes (handler-side only); the receipt fallback counter covers Redis transport errors.
- `backend` per-revision instance count and short-GET p95 (`/v1/users/me/subscription`, `/v1/conversations/live`).
- `backend-integration` CPU p95, instance count against its cap, and the accept-to-summary guard.

Roll back on a rise in the LB error share on the new arm, fallback activations, or integration CPU p95. A misroute degrades
the app to paced status polling (`ReceiptWaiter`), not to failed uploads.
