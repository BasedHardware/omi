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

## Split one exact list by cohort

For an approved mixed sample, add `--cohort-file "$COHORT"` to the same
`--diagnostics` invocation above. Keep the exact job IDs in `IDS`. Have the
custodian supply `COHORT` as a separate owner-only JSON array of the 118
distinct canonical conversation paths. Verify provenance privately. The
file is a membership check only and never expands the set of jobs read.
Missing or invalid membership input stops the comparison before cloud access.

Use `diagnostics.exact_recordings` for distinct totals inside and outside
that cohort. Check its `scan_outcome` before reading totals. Its scope
is just this invocation. Several jobs for one recording
count once per failure pair and once in the affected union. Job counts remain
in the other diagnostic fields. If any job lacks a usable identity the split
is `incomplete` and has no totals. The comparison omits the approval digest
and cannot apply. Never sum overlapping samples to estimate a full pass.

## Distinct recordings in one pending backlog pass

Neither a private sample nor count-one events establish a full backlog
denominator. For a separately authorized **existing**
coordinator pass, attach this optional observer in the trusted process. No
new pass, query, cursor reset, proof, apply, or deployment is authorized here.

1. Verify the private cohort with its custodian. Supply exactly 118 distinct
   canonical conversation paths in memory from the approved source. Verify
   provenance separately since shape and cardinality cannot prove membership.
   Keep input out of command arguments, environment, logs and the child pipe.
2. At the existing `record_seal_cluster_repair.run` call site, add only the
   `recordings` keyword. Preserve all existing arguments, mode, deadlines,
   progress handling, shard ownership, approval and externally enforced
   budgets. The following illustrates replacing that call once, with the
   original keyword arguments in `existing_options`.

   ```python
   from utils.batch_pipeline.record_seal_pass import RecordingPass

   counts = RecordingPass(verified_private_paths)
   report = repair.run(**existing_options, recordings=counts)
   totals = counts.summary()
   ```

3. Use a fresh observer for each pass. The single-shard case requires one
   coordinator process. For a partitioned pass, only an existing in-process
   owner able to share the same observer across every shard exactly once
   can finalize it. Never add separate pod reports or persist private sets
   to join runs. If a pass spans processes or restarts, report incomplete.
4. Release only `totals` after normal return and all shards finish. Keep
   `report` on its existing internal path. Discard the observer and private
   input. A missing terminal result also means incomplete.

The denominator is the frozen newest-first pending backlog from its head
through the last page, with the existing age and eligibility filters. The
observer records paths **before** lane exclusion and intersects them with
child outcomes from the same coordinator, including earlier attempts and
fresh retries. Fresh-only arrivals and conversation-only rows outside this
backlog are out of scope. This is a traversal of changing data, not an atomic
snapshot or proof that all 118 reached the decoder.

Read `scan_outcome` in the summary before using any counts.

- `complete` reports inside/outside counts for `scanned`, the union
  `affected`, and each observed operation/category pair. A recording counts
  once per pair across jobs and retries, even if it later succeeds. It can
  appear under two causes, so use the union for distinct affected recordings.
  For an unattributed refusal the disposition and bounded proof reason
  replace the operation and class. Never infer a listing cause from that row.
  A zero applies only to the reported denominator. Zero scanned gives no
  evidence for that group.
- `incomplete` covers a resumed or unfinished backlog, missing shards,
  malformed candidates, interrupted work or missing child outcomes.
  Saturation of the initial discovery sample says nothing about exhaustion
  of the refillable backlog. `shard_overlap` covers a duplicate partition,
  changed partition count, a conflicting owner or lease refusal.
  `membership_unavailable` covers absent or invalid input. These outcomes
  suppress every total. Do not substitute a time window or a job count.

The synthetic coordinator tests in `tests/unit/test_record_seal_pass.py`
exercise retries, multiple pages and shards, redaction, incomplete runs
and a verified zero without service access.
