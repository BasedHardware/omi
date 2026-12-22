# backend-sync on GKE

Nothing installs this chart automatically and it serves no traffic. It exists so that the shared
backend image can run as `backend-sync` once Release decides to try it.

Render the values from the deploy sources, then template:

```bash
python3 backend/scripts/render_backend_sync_gke.py --release-sha <full sha> --image-tag <tag> --output /tmp/sync.yaml
helm template prod-omi-backend-sync backend/charts/backend-sync -n prod-omi-backend \
  -f backend/charts/backend-sync/prod_omi_backend_sync_values.yaml -f /tmp/sync.yaml
```

The renderer refuses to write anything while a setting has no source, and prints the names. Supply
those from the serving Cloud Run revision through the shell. Before installing, compare the rendered
env names with that revision.

## Before the first pod

- `roles/iam.workloadIdentityUser` on `backend-runtime@based-hardware.iam.gserviceaccount.com` only,
  for `serviceAccount:based-hardware.svc.id.goog[prod-omi-backend/prod-omi-backend-sync]`.
- The External Secrets identity can read each secret in the rendered `extraSecrets`.
- An on-demand node pool labelled and tainted `service=backend-sync`.

## Before any traffic

- A global backend service on the NEG with `timeoutSec` and connection draining from
  `backendService` in `values.yaml`, a `/v1/health` check, and the current backend's security
  policy and logging.
- Deploy and rollback must cover both Cloud Run and this release, and alerts or log metrics that
  filter on `cloud_run_revision` need a GKE equivalent.

Cloud Tasks and Cloud Scheduler call the run.app URL, so they stay on Cloud Run.
