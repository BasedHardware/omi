# Primary-only batch worker env change

`gcp_diarizer.yml` `mode=worker-env-primary` changes one allowlisted env literal on
`prod-omi-batch-pipeline-worker` only, through `.github/scripts/worker_env_primary.py`. It never runs
Helm and never writes `prod-omi-batch-pipeline-worker-t4`, whose separate image digest a chart render
would replace. Release owns dispatch. The run holds the worker's prod lock,
`deploy-gke-batch-pipeline-worker-prod`, which image rolls and the depth CAS also hold.

The allowlist is in `ALLOWLIST` in the writer: `BUCKET_AUDIO_DERIVED` (from `audioDerivedBucket`), `BUCKET_PRIVATE_CLOUD_SYNC` (from `privateCloudSyncBucket`), `BATCH_PIPELINE_ADMISSION_API_URL`, `BATCH_PIPELINE_DISPATCH_GRANT_MAX_AGE_SECONDS`, `BATCH_PIPELINE_PARAKEET_PHRASE_BOOSTING_ENABLED` (from `parakeetPhraseBoostingEnabled`, only `"true"`; SCA-9157 arms it only after backend-integration serves the `batch_parakeet_phrase_boost` owner cohort, which boosts nobody until the rule admits an owner) and `CLOUD_ADMISSION_GATE_ENABLED` (from `worker.cloudAdmissionGateEnabled`, only `"true"`). The value must equal the
production chart value at the dispatched `branch`, the full merged source SHA. The workflow, the writer
and the scripts it imports must be identical at that SHA and at the running workflow. One side of
`worker_env_change` is the reviewed value, and the other is `""` or `null`. `""` matches the entry the API
server returns for an empty value, `{"name": "BUCKET_AUDIO_DERIVED"}` with no `value` member; that is the live
primary's shape on 2026-12-10. `null` means the entry is absent. For `CLOUD_ADMISSION_GATE_ENABLED` the off
side is the literal `"false"`, matching the chart default and the live primary (SCA-10944).

## Dispatch

Read the live primary UID, `resourceVersion`, worker digest and current value with a read-only tier.
Then dispatch `service=batch-pipeline-worker environment=prod branch=<merged SHA>` with the following inputs:

- `mode=worker-env-primary`
- `depth_operation=plan`, then `apply` once the plan passes
- `worker_env_change={"key":"BUCKET_AUDIO_DERIVED","from":"","to":"omi-audio-derived-uc1"}`
  (`"from":""` matches the live value-less entry; use `"from":null` only if the entry is absent)
- `expected_worker_digest`, `expected_worker_uid` and `expected_worker_resource_version`

`plan` checks the change against a fresh read. It runs a server dry-run of the forward patch and another of
the forward and inverse patches together. The second must restore the live spec exactly. The T4 fallback
and the record-seal siblings must not change. The plan receipt includes the inverse dispatch inputs.
`apply` repeats the plan. It then writes one JSON patch that tests UID, `resourceVersion`, container name,
image and the prior entry. It waits for the existing strategy's rollout, up to 90 minutes. Afterward it
checks that only the env entry changed and that T4 and its siblings did not move. The workflow then runs
`deploy_status_report.py`.

If the rollout fails, or if T4 or a sibling drifts after the write, the writer runs the inverse. It first
proves that the primary still holds exactly that write: the same UID, and the forward spec apart from
`replicas`, which the HPA owns. The inverse wait is bounded, and the step still fails. If the primary has moved past the
write, no inverse runs.

## Inverse dispatch

Dispatch the same mode with `worker_env_change` reversed, as in
`{"key":"BUCKET_AUDIO_DERIVED","from":"omi-audio-derived-uc1","to":""}`, plus fresh CAS inputs. Run `plan`
first, then `apply`.

Preserve-live image rolls keep the value. `worker_image_only.py` patches only the image and binds its
baseline to a fresh inventory of the live spec. An inventory read before the env change refuses on spec drift.
