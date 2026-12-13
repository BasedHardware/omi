# SCA-6559 standalone inverse admission fixtures

These manifests propose two disposable fixtures for [SCA-6559](https://multica.ai/issues/SCA-6559).
Release owns fixture admission, provisioning, rehearsal and cleanup. The batch chart excludes
this directory from rendering and packaging.

## Placement and admission

- GKE project `based-hardware`, region `us-central1`, cluster `prod-omi-gke`.
  The proposed namespace is `sca-6559-batch-admission-fixtures`. The December 8
  read-only inventory found no existing dedicated namespace for this rehearsal.
  Omi Control Release (Sol) owns placement approval and must route namespace
  provisioning to the production GKE namespace administrator.
- The observed matching admission rules were GKE Warden's
  `warden-mutating.config.common-webhooks.networking.gke.io` and
  `warden-validating.config.common-webhooks.networking.gke.io`, and the
  `validating-node-p4sa-audience` policy with its
  `validating-node-p4sa-audience-binding` Deny binding. Their resource rules
  include Deployment and CronJob updates without namespace or object selectors.
  The production batch namespace had no Pod Security Admission override labels.
  The proposed namespace likewise has no overrides. Its ResourceQuota blocks
  Pod and Job creation.
- For the approved fixture run, Release must recheck the matching policies,
  bindings, webhook selectors and namespace labels against `prod-omi-backend`
  and record the results. The shared cluster and matching resource rules are
  evidence of coverage. Release must confirm the effective admission path for
  both fixture requests before accepting the receipts.
- Run the standalone server dry-runs as the existing
  `omi-ci-deployer-prod@based-hardware.iam.gserviceaccount.com` identity under
  GitHub's protected `prod` environment and the
  `deploy-gke-batch-pipeline-worker-prod` lock. Confirm effective identity
  and named `get` and `patch` access on both fixtures from that protected
  context. The successful rehearsal under this identity established PATCH
  admission in `prod-omi-backend`. Access to the proposed namespace is
  unverified. Route any specific denial to the production GKE IAM/RBAC owner.

## Seed and expected restoration

After placement approval, the production GKE namespace administrator provisions
`isolation.yaml` and verifies the quota is active before Release seeds
`workloads.yaml`. Record the namespace and workload UIDs after provisioning. The
Deployment stays at zero replicas with no HPA, and the CronJob stays suspended.
Both use the same digest-pinned pause image and disable service-account token
automounting. They have no workload identity binding, volumes, Service or
customer inputs.

For each workload, use a fresh read of the seeded object. Build the expected
restored spec from its full API-defaulted spec by keeping only
`SCA_6559_FIXTURE=true` in the selected container's environment. The inverse
JSON Patch tests the UID, resourceVersion, container name and full seeded env
array before removing indices 4, 3, 2 and 1 in that order.

| Workload | Container env path | Expected restored spec |
| --- | --- | --- |
| `deployment/sca-6559-inverse-deployment` | `/spec/template/spec/containers/0/env` | Only the fixture env entry remains. Replicas stay at 0. The selector, image and remaining API-defaulted spec match the seeded read. |
| `cronjob/sca-6559-inverse-cronjob` | `/spec/jobTemplate/spec/template/spec/containers/0/env` | Only the fixture env entry remains. Suspension stays true. The schedule, image and remaining API-defaulted spec match the seeded read. |

Send each inverse with server dry-run and compare the entire returned `spec`
with its expected restored spec. Read back the same UID and seeded spec after
each request. Record the cluster, namespace and workload UIDs, workflow SHA and
run ID, principal, applicable policies, seeded and admitted spec hashes, and
result by kind. A denied patch or unexpected spec change leaves admission pending.
The five-target [production rehearsal](https://github.com/BasedHardware/omi/actions/runs/47530420010)
supplies the separate forward and round-trip receipts. Batch apply requires both
standalone inverse receipts and separate executor admission.

## Cleanup

Release assigns a cleanup owner and deadline before seeding. After collecting the
receipts or stopping the run, verify the namespace and workload UIDs, then delete
the two fixtures by name with UID preconditions and wait for owned dependents
to clear. Check that no Pods, Jobs or ReplicaSets remain. The namespace
administrator removes the dedicated namespace by its recorded UID after checking
for unexpected resources. Namespace deletion also removes the quota. Retain the
redacted receipts and confirm the namespace is gone. If an identity changed or
an unexpected resource exists, stop cleanup and route it to Release.
