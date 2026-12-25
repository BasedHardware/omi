# Standalone batch env inverse rehearsal

Release dispatches `gcp_diarizer.yml` from `main` with `environment=prod`,
`service=batch-pipeline-worker`, `branch=main` and
`mode=worker-env-fixture-inverse`. Supply the approved JSON below as
`worker_env_baseline` and leave other inputs at their defaults. The job uses
the GitHub `prod` gate, the `deploy-gke-batch-pipeline-worker-prod` lock and
`omi-ci-deployer-prod@based-hardware.iam.gserviceaccount.com`.

Before approving dispatch, confirm [fixture placement and provisioning](https://github.com/BasedHardware/omi/pull/27763)
on `based-hardware/us-central1/prod-omi-gke`. Record the observed GKE Warden
mutating and validating webhook coverage and the
`validating-node-p4sa-audience` policy and binding, including effective
selectors and any additional rules, for both fixture updates. Have the
administrator confirm the deployer's access for the named requests below.

| Scope | Resource | Required Kubernetes verb |
| --- | --- | --- |
| Cluster | core Namespace `sca-6559-batch-admission-fixtures` | `get` |
| Fixture namespace | core ResourceQuota `block-fixture-pods-and-jobs` | `get` |
| Fixture namespace | apps Deployment `sca-6559-inverse-deployment` | `get`, `patch` |
| Fixture namespace | batch CronJob `sca-6559-inverse-cronjob` | `get`, `patch` |

Use the provisioned namespace and workload UIDs and the SHA-256 of each
approved, API-defaulted seeded `spec`. The hashing contract is Python's
`json.dumps(spec, sort_keys=True, separators=(",", ":"))` encoded as UTF-8.
Use the HTTPS link to the reviewed fixture policy coverage record.

```json
{
  "namespace_uid": "<namespace UID>",
  "policy_receipt": "<HTTPS policy coverage record>",
  "workloads": {
    "deployments.apps/sca-6559-inverse-deployment": {
      "uid": "<Deployment UID>",
      "seeded_spec_sha256": "<Deployment spec SHA-256>"
    },
    "cronjobs.batch/sca-6559-inverse-cronjob": {
      "uid": "<CronJob UID>",
      "seeded_spec_sha256": "<CronJob spec SHA-256>"
    }
  }
}
```

The route checks that the Pod and Job quotas are active and unused. It
validates both seeds, sends only server-side dry-run inverse patches, compares
the entire restored specs and reads back both seeds. Require `ok: true` in
the step summary for the approved workflow SHA and retain both per-kind
results. If a request is denied, retain the named resource and verb and
return it to the production GKE administrator. Kubernetes authorizes inverse
server dry-runs with the regular `patch` permission. Release owns any access
decision and cleanup. Batch apply still requires separate executor admission.
