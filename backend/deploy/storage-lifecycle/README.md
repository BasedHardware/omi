# `private-cloud-sync` bucket lifecycle

Checked-in lifecycle configuration for `omi-private-cloud-sync` (prod) and
`omi-dev-private-cloud-sync` (dev). Applied only by
`.github/workflows/gcp_storage_lifecycle.yml` — never by hand. Pushing changes
under `backend/deploy/storage-lifecycle/**` to `main` automatically applies
`development.json` to `omi-dev-private-cloud-sync` via the workflow's `push`
trigger (`.github/workflows/gcp_storage_lifecycle.yml:10-15`); `prod` and
`prod-regional` remain `workflow_dispatch`-only with typed confirmation and
`prod` environment reviewer approval.

`gcloud storage buckets update --lifecycle-file` **replaces the whole lifecycle
config**, so the declarations include the full rule set. For prod, the
workflow compares the ordered rules against live, permits only the reviewed
Coldline size-floor change and the reviewed `raw-*` Coldline rule, and uses a
metageneration-conditional Cloud Storage JSON API patch. A concurrent bucket
change blocks the patch.

The prod age-30 Coldline rules transition (1) `STANDARD` and `MULTI_REGIONAL`
`chunks/` objects ending in `.batch.enc` or `.batch.bin` above 128 KiB, and
(2) `STANDARD` and `MULTI_REGIONAL` objects under `raw-live/`, `raw-sync/`,
and `raw-mobile-batch/`. `backend/scripts/validate_storage_lifecycle.py`
refuses any `Delete` rule that can match `chunks/` or those canonical `raw-*`
prefixes. The rollback variant restores the previous `chunks/` size eligibility,
drops the `raw-*` Coldline rule, and preserves the live `playback/`/`merged/`
cache rules. It can trigger catch-up transitions for small `chunks/` objects
that aged past 30 days. Release should estimate the backlog and cost before
dispatching apply or rollback.

A Nov 24 read-only GCS describe at metageneration 34 confirmed that
`merged/` Delete at day 3, `playback/` Delete at day 30, and their shared
noncurrent Delete at day 7 were already live. The workflow blocks the update
if the live rule set differs beyond the size floor. The [SCA-4225 handoff](https://multica-01.tail76ea03.ts.net/scaling-forever/issues/01a20dfc-3d64-7d96-85fd-139b6949ef89)
records the exact before and after rules. The historical
noncurrent `.opus.enc` chunk deletion proposal is absent from the live bucket
and from both prod variants.

Prod Archive transition dropped (2026-11-02). David withdrew the existing-stock
Coldline-to-Archive proposal in #24280. The forward policy in
`canonical-forward.json` describes release-scoped packs in a new empty regional
bucket only. See [FORWARD.md](FORWARD.md).

Plan and evidence: `omi-knowledge-base/projects/gcp-cost-efficiency/evidence/2026-09-02-coldline-rollout-plan.md`.

`lake-forward.json` declares the new, unprovisioned object lake: encrypted space
content has no age-based deletion, versioning or soft-delete copies. Transcripts
stay Standard/Nearline. `validate_object_lake_bucket_contract.py` checks this
contract offline; [LAKE.md](LAKE.md) documents the separately authorized bucket,
KMS and audit-log provisioning. No existing bucket receives this policy.


## Batch staging lifecycle (separate, procedural)

The private-cloud-sync workflow above does not apply the batch staging bucket's
policy. Before and after any separately authorized batch lifecycle change, follow
the [mandatory batch lifecycle-change check](../../docs/runbooks/held-staging-inputs.md#mandatory-batch-lifecycle-change-check-procedural).
The existing `backend/scripts/check_sync_staging_lifecycle.py` enforces live Delete
age strictly greater than the runtime input terminal, in addition to all existing
hold/privacy floors. Review the proposed Delete against that same strict cutoff
before applying it and retain both checker receipts. Metadata denial or any failed
prerequisite blocks qualification. No automatic batch scheduler/apply integration
is claimed; out-of-band changes bypass this procedural detection.

## Regional derived audio

`prod-regional.json` is for `omi-audio-derived-uc1`. The manual
`prod-regional` workflow target uses the prod reviewer and exact-main
admission gates. Dispatch requires `APPLY_STORAGE_LIFECYCLE_PROD_REGIONAL`.
Bind a custom role with `storage.buckets.get` (metadata and notification
listing) and `storage.buckets.update` (lifecycle apply and rollback) on
`omi-audio-derived-uc1` to the existing GitHub WIF service account
`omi-ci-schema-prod@based-hardware.iam.gserviceaccount.com`.

Before dispatch, record the production design and David's ANX approval in the
release issue for the prod environment reviewer. Estimate objects already eligible under
each rule and the transition charges before the write, since age rules also
match existing data. The policy expires `merged/` after 3 days and `playback/`
after 30 days. The validator enforces the accepted-staging retention floor
for `syncing/`.
The age-30 Coldline transition is for Standard batch chunks over 128 KiB.
The regional retention contract requires an explicit soft-delete duration of at
most 604800 seconds (7 days), the live setting David kept on 2026-12-03 (SCA-6215);
the erasure consequence is disclosed in docs/runbooks/audio-cleanup-custody.md. If
live metadata is longer or missing, reconcile the bucket through a separately approved
retention change before dispatch. The workflow writes only the
lifecycle field with the observed metageneration and verifies the result.
Rollback removes these three rules from the bucket only while the live rules
remain within that scope. Rollback cannot undo actions already performed.
