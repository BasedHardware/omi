# Diagnose a refused seal without changing the plan

The [exact-job command](../record-admission.md#durable-live-and-desktop-record-admission-dark)
accepts `--diagnostics` only on a dry run. It counts proof reasons, failures by
operation and error class, and decode outcomes outside the plan digest. The
isolated cluster child also passes allowlisted details for `proof_refused` and
`read_error` to the existing count-one row event. No rollout, new reader,
change to partial eligibility or change to default output is required to run
the exact-job command from reviewed code.

## Three-job check for an authorized operator

1. Obtain separate read approval for exactly three distinct pending jobs and
   for processing retained audio in memory. Use an isolated session with
   existing read access, approved key binding, no emulator, no write grants
   and optional privacy token minting off (`bpp_token_mint`). Never copy a
   secret or enable a different tier to make this work. Check the effective
   repair configuration against the reviewed build. Match the customer and
   Firestore data-plane projects, named database, staging and source buckets,
   archive READ, regional raw-live discovery, gap and overlap settings, and
   lease configuration. In particular, regional discovery defaults off
   locally. The production chart enables it and specifies lease shadow mode.
   A missing staging bucket or invalid master secret fails setup before any
   per-owner derivation. Stop on setup failure.
2. Approve and enforce limits outside the command for Firestore reads,
   storage LISTs, metadata and media GETs, retrieval bytes, time and cost.
   Allow for three job and up to three conversation lookups plus privacy
   checks, transaction retries, and up to 4,097 regional route results per
   job (4,096 plus the overflow check). Inventory can read manifests and
   metadata even for excluded sources. The 4,096-entry limit and 256 MiB
   per-source cap do not cap total reads or bytes. The tail precheck can be
   followed by a full walk. The CLI lacks the cluster row deadline. Stop
   before starting if the budget cannot be enforced.
3. From `backend/`, use an owner-only temporary directory outside the repo.
   Supply `IDS` as the private 0600 JSON array file and `PODS` as a new private
   file in that directory. Disable command tracing, recording and history.
   Capture one complete, fresh pusher inventory in the approved cluster.
   Keep the continuation check and every container, even those without a
   running start. Run once and release only the filtered aggregate.

```bash
set -euo pipefail
umask 077
jq -e 'type == "array" and length == 3 and (unique | length == 3)' "$IDS" >/dev/null
captured=$(date -u +%Y-%m-%dT%H:%M:%SZ)
kubectl get --raw '/api/v1/namespaces/prod-omi-backend/pods?labelSelector=app.kubernetes.io%2Fname%3Dpusher' |
  jq -e 'select((.metadata.continue // "") == "") |
    {apiVersion,kind,metadata:{resourceVersion:.metadata.resourceVersion},
     items:[.items[] | {metadata:{name:.metadata.name,namespace:.metadata.namespace,
       labels:{"app.kubernetes.io/name":.metadata.labels["app.kubernetes.io/name"]}},
       status:{containerStatuses:[.status.containerStatuses[]? |
         {state:{running:{startedAt:.state.running.startedAt}}}]}}]}' > "$PODS"
timeout -k 5s 270s python scripts/repair_record_audio_seals.py --diagnostics \
  --ids-file "$IDS" --pusher-pods-file "$PODS" --pusher-pods-captured-at "$captured" |
  jq -e 'select(.apply == false and .count == 3 and (.diagnostics.decode | add) == 3)
    | {count,dispositions,diagnostics}'
```

Discard results if proof is older than five minutes, configuration differs,
or the pipeline exits unsuccessfully. Keep stderr private and remove private
inputs under the operator's retention policy. File proof covers pusher only.
Cluster readers can additionally cover pushd. Never infer pushd absence from
this file or pass `--producers-stopped`. The CLI refuses failed uploads,
closed or partial rows and does no discovery, partial finish, admission wake
or reactivation. Cluster repair can take those other paths.

## Interpret the counts

- `authorize`, `list_audio_chunks` and `key_for_owner` precede media decoding.
  A regional scope mismatch is a receipt bucket or prefix mismatch. A
  regional metadata mismatch compares the pinned object's metadata digest
  to its receipt. Both still give `proof_reason=other`. Check routing and
  receipt consistency before investigating codecs.
- `not_reached` includes pre-proof refusals and empty inventory. `returned`
  means at least one decode returned and none threw. A later tail or read
  refusal is still possible. `failed` means a call to `decode_source` threw,
  including decryption or payload checksum verification. `InvalidTag` alone
  cannot distinguish incorrect key material from damaged ciphertext.
- Stop on privacy, ownership or producer uncertainty, unknown or failed
  reads, mismatches, or a budget limit. Report aggregate counts only. No
  retries, applying, requeueing or cohort extrapolation. Even three eligible
  results establish neither continuous interior coverage nor transcription.

Synthetic evidence lives in `tests/unit/test_record_seal_read_failures.py`.
