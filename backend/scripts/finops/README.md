# Omi finops: daily true user unit cost

One command turns a settled usage day into per-user cost by platform cohort and plan, and
loads it into BigQuery `based-hardware.omi_finops`. It has **no runtime effect**: nothing here
is imported by the backend, and every source is read-only except the BigQuery load.

```bash
# one settled day, loaded
python3 backend/scripts/finops/run_unit_cost.py --date 2026-09-07 --load

# a window (one users snapshot, one GCP query, one ledger pull per date)
python3 backend/scripts/finops/run_unit_cost.py --date 2026-09-07 --backfill-from 2026-09-01 --load

# recompute one date from raw inputs already on disk, without re-pulling
python3 backend/scripts/finops/run_unit_cost.py --date 2026-09-07 --reuse-raw \
    --run-dir /Volumes/scratch/finops-runs/2026-09-01_2026-09-07
```

## What "settled" means

The GCP billing export keeps landing rows for a usage day for roughly 48 hours after it ends.
A usage day is treated as **settled at D-2**, which is what `--date` defaults to. Anything later
is refused unless you pass `--allow-unsettled`, and rows computed that way carry
`inputs_settled = false` in every BigQuery table so a number can never quietly be half a day.
`run_manifest.json` also records `settlement_frontier_export`: the maximum `usage_end_time`
actually present in the export at pull time, which is the empirical version of the same claim.

## Inputs

| Input | Source | Identity | Used for |
|---|---|---|---|
| GCP billing export | configured via `FINOPS_GCP_BILLING_TABLE` or private `gcp_billing.json` | read-only bot | every GCP component; the pools |
| LLM gateway ledger | Firestore `llm_gateway_attempts` | read-only bot | measured OpenAI cost per user, Gemini/desktop drivers |
| LLM gateway user-day rollup | Firestore `llm_gateway_user_days` (hashed uid, dual-written at attempt-record time; attempts without a uid are not rolled up, so the `anonymous` bucket comes only from `llm_gateway_attempts`) | read-only bot | will replace the `llm_gateway_attempts` paging in `pull_ledger.py` for attributed users; fields mirror `ledger_user_daily.csv` |
| Users projection | Firestore `users` (field mask) | read-only bot | platform cohort, plan |
| Transcription seconds | Firestore collection group `hourly_usage` | read-only bot | audio-pipeline driver |
| VAD-forwarded audio hours | Prometheus via the Grafana proxy on monitor.omi.me | Grafana token | modelled STT vendor volume |
| OpenAI invoice | OpenAI admin costs API | org admin key | the LLM residual and the reconciliation |
| Anthropic invoice | Anthropic admin cost API | org admin key | same |
| Soniox invoice (optional) | Soniox usage summary | project key | measured company STT total |
| Deepgram invoice (optional) | Deepgram billing breakdown | company project/key | measured company STT total |
| Subscription book | Stripe (read-only key) | Stripe key | `plan_revenue_daily`; per-user trial windows (`stripe_trial_windows.json`, hashed) for `unit_cost_user_day.trial` |
| DAU by platform | PostHog analytics project | PostHog MCP | alternative denominators only |

The billing export table is partitioned on `_PARTITIONTIME`; every query filters that **and**
`usage_start_time`, and runs with `--maximum_bytes_billed=2147483648`. `net = cost + credits`.
Never sum any predecessor billing-account export table into finops totals.
Firestore reads bill under service `App Engine`, so Firestore is matched by SKU, never by service.

## Private runtime configuration (`finops_config.py`)

Company-specific FinOps runtime configuration (`mercury_vendor_map.json`, `spend_basis.json`,
`one_time_events.json`, `modulate_prices.json`, and `gcp_billing.json`) lives outside this
public repository in private `omi-knowledge-base` and is promoted as an immutable
SHA256-addressed GCS bundle (`omi.finops.config.v1`) pointed to by
`gs://<FINOPS_LOCK_BUCKET>/config/finops/active.json` (or `FINOPS_CONFIG_URI`).
`cloudrun_entry.py` fetches and verifies the bundle into `<FINOPS_RUN_ROOT>/config` at startup
and sets `FINOPS_CONFIG_DIR`; local runs and unit tests set `FINOPS_CONFIG_DIR` explicitly
(unit tests use synthetic fixtures under `backend/tests/unit/fixtures/finops/synthetic_config/`).

## Identities

* Every **read** runs as `read-only-bot-account@based-hardware.iam.gserviceaccount.com`, sourced
  from `~/.hermes/scripts/omi-prod-gcp-read-only-env.sh`. The documented `~/.hermes/profiles`
  path does not exist on this host and falls through **silently** to owner credentials, so
  `gcpauth.assert_readonly_identity()` re-checks `gcloud config get-value account` after
  sourcing and refuses to pull under any other account.
* The **BigQuery load** runs as `finops-writer@based-hardware.iam.gserviceaccount.com`
  (dataset `omi_finops` WRITER + project `roles/bigquery.jobUser`) and refuses to run
  under any other account (`gcpauth.assert_writer_identity()`): it verifies the
  key's `client_email` directly (ADC's credential) and activates the key into the
  dedicated `WRITER_GCLOUD` config so `bq` uses the same identity. The read-only bot
  stays read-only. Human ADC is not the cron writer.
* No token, key or secret is ever printed or written to disk.
* **No raw uid ever reaches disk.** Uids are hashed `sha256(uid)[:16]` in flight, and
  `run_unit_cost.validate()` scans the outputs for any hex run of 20+ characters before a load.

## Allocation method

Every dollar lands on a `(day, uid)` row by one of six methods, then rolls up. Component names
are stable: they are the contract with the 2026-09-09 evidence record and with BigQuery.

| method | components | how |
|---|---|---|
| `measured` | `llm_openai_measured` | per-attempt ledger cost joined to the uid |
| `driver-allocated` | `llm_direct_residual`, `vertex_paygo`, `audio_pipeline_gcp`, `desktop_pools`, `shared_activity` | pool × that user's share of a measured driver (OpenAI ledger $, Gemini ledger $, transcription seconds, desktop-feature ledger $) |
| `headcount` | `shared_headcount` | pool ÷ that day's cost-active users. Used for the pools no user measurably causes (Firestore, backend Cloud Run, logging, network, Pub/Sub) |
| `fixed` | `vertex_pt_fixed` | the Vertex provisioned-throughput reservation; excluded from variable cost, present in the fully-loaded view |
| `modelled` | `stt_vendor_low`, `stt_vendor_high`, `llm_gemini_list_memo`, `gross_total` | no invoice feed exists |
| `one_time` | `one_time_*` | dated one-off charges. Reported at the day level only, **never** allocated to a user, never in a run rate |

Aggregates (`variable_total`, `variable_total_activity`, `fully_loaded`) carry the weakest method
they contain, so `gross_total` is `modelled` because it includes the modelled STT vendor line.

"Cost-active user" = at least one ledger row or one transcription-usage row that day, excluding
the system buckets below. Platform
cohort is `dual` / `desktop_only` / `mobile_only` / `web_only` / `inactive_7d` from the users
snapshot's `last_active_at_*`; **dual users are their own segment and are never split**. The
`platform_union` segment type counts a dual user in *both* `desktop_incl_dual` and
`mobile_incl_dual`, so those two segments deliberately overlap and must not be added together.

### System buckets: ledger rows with no owning user

`SYSTEM_UID_HASHES` in `assemble_unit_cost.py` is a named list, never a heuristic. Today it holds
one entry, `anonymous`: gateway attempts recorded without a `user_uid`. `pull_ledger.py` and
`database/llm_gateway_accounting.py` both hash a missing uid to that sentinel, and the gateway stamps
those attempts `subscription_tier='unattributed'`. The backend sends `X-Omi-User-Uid` only inside a
`track_usage(uid, feature)` scope (`utils/llm/gateway_client._gateway_usage_headers`), so this
bucket is every gateway call made outside a user's scope. On 2026-12-01..07 it was about 285k
attempts/day (26% of all ledger attempts) for about $0.45/day of measured OpenAI cost.

A system bucket gets `plan = cohort = 'system'`. It keeps its measured LLM cost and its shares of
the measured-driver pools (OpenAI residual, Gemini, desktop, audio). It gets **no shared GCP pool**:
it is not in the headcount, and its attempts and transcription seconds are not in the drivers of the
`shared_activity` split. Before this, its attempts took 26% of the attempts quarter of the shared
pool ($89-146/day) away from the real plans. `settled_plan_costs.py` likewise keeps
headcount-split ledger lines off the `system` segment. The users' shares still sum to the whole
pool: `unit_cost_reconciliation` checks `shared_gcp` (headcount) and `shared_gcp_activity`
(activity) against the same pool. Add a sentinel to the list only with a code reference that shows
it is not a user.

### Trial status (`trial`)

`unit_cost_user_day.trial` says whether a **Stripe trial was running at 00:00:00 UTC of the usage
day**. That is one status per user-day, read at day start and never changed mid-day:

* trial if any Omi-plan subscription of the user has `trial_start <= t0 < trial_end` and had not
  ended (`ended_at`) by `t0`. `canceled_at` alone does not end a trial: a cancel-at-period-end trial
  is still trialing until `trial_end`;
* a trial that starts during the day counts from the next day; a trial that converts or ends during
  the day still counts that day.

The source is the subscription list `pull_stripe.py` already reads (`status=all`, so history is
replayable): no extra API call. It writes `raw/stripe_trial_windows.json` with only the hashed
`metadata.uid` and the trial bounds. Marketplace (`app_id`) and `incomplete*` subscriptions are
skipped, as in the trial-conversion series. A trial without `metadata.uid` cannot be joined and is
counted in `unmapped_trial_subs`. Store-billed trials outside Stripe are not covered, which is the
same scope as `plan_revenue_daily.trialing_subs`. When the artifact is absent or not ready (Stripe
skipped, `--reuse-raw` on an older run), `trial` is NULL and no `plan_trial` rows are written.

`unit_cost_daily` carries the same split as `segment_type = 'plan_trial'`: segment `<plan>_trial`
for trial user-days and `<plan>` otherwise. The segment type is complete (it sums to `total`) or
absent. `plan` is still the users snapshot plan.

### `one_time`: what it is for

`one_time_events.json` (loaded from `FINOPS_CONFIG_DIR`) is a dated registry of one-off charges.
Each entry is injected as the first branch of the component CASE by `pull_gcp.py`, so a matching
row gets its own component, is reported with `method='one_time'` at `segment_type='total'`, and is
excluded from every pool (for example, a large one-time bucket lifecycle transition sweep that would
otherwise distort the daily per-user run rate).
The same rules are rendered as one boolean (`one_time_predicate`) into the spend ledger's two
inputs, `gcp_day_service_sku.json` and `gcp_day_margin_class.json`, as `is_one_time`. A matched
prod row lands in the `gcp_one_time` memo line of `spend_daily` (outside both margins), never in a
`gcp:<group>:usage` or `gcp:<service>` line; a matched dev row stays `gcp_dev`.
Add a rule only with a date bound, a resource or SKU scope, a reason and an owner. Never widen a
rule to a whole SKU with no date bound: that would hide a real, recurring regression.

### Cohort window

A cohort needs a date from which a snapshot `last_active_at_*` counts as "active on that platform".
By default that is a **trailing 7-day window ending on the usage day** (`--cohort-lookback-days`),
evaluated per date. That matters: it makes a date's cohorts identical whether the date is computed
alone by the daily cron or inside a backfill, so the series does not shift under you. Pass
`--cohort-window-start` to pin one explicit date instead, which is what reproducing an older report
needs.

`users.last_active_at_*` are **overwritten in place**, so the snapshot is not replayable:
`_users_snapshot.json` records `snapshot_at` and the run manifest carries it into BigQuery via
`run_id`. A rerun of an old date with a fresher snapshot will produce slightly different cohorts,
and that is a property of the source, not a bug. Plan is unaffected either way.

## Outputs

`derived/` holds `unit_cost_long.csv` (what BigQuery gets), `unit_cost_reconciliation.csv`,
`user_day_allocated.csv`, the five `unit_cost_by_*.csv` roll-ups, `platform_alt_denominators.csv`
and `day_summary.json`. `assembly_output.md` is the human report.

BigQuery `based-hardware.omi_finops` (location US, same as the billing export, so the two join):

| table | grain | notes |
|---|---|---|
| `unit_cost_daily` | date × segment_type × segment × component × method | `segment_type ∈ {cohort, plan, cohort_plan, plan_trial, platform_union, total}` |
| `unit_cost_reconciliation` | date × pool | `pool_usd` vs `allocated_usd` vs `delta_pct` |
| `plan_revenue_daily` | date × plan | Stripe **snapshot**; carries `snapshot_date` because Stripe is not replayable per historical day |
| `unit_cost_user_day` | date × `uid_hash` | hashed uids only (`sha256[:16]`); `trial` (nullable BOOL) from 2026-12-10 loads on |
| `mercury_vendor_spend_daily`, `mercury_saas_daily`, `mercury_infra_non_gcp_daily` | date × vendor / date | Mercury aggregates (`load_mercury`; dark while Mercury is off) |
| `stripe_fee_daily` | date | measured Stripe processing fees (dark while the fee scope is missing) |
| `vendor_balance_snapshot` | ts × vendor | Soniox prepaid-balance snapshots (dark while the org key is off) |
| `vendor_balance_spend_daily` | date × vendor | daily spend derived from consecutive snapshots (gap/reset flagged) |
| `stt_modulate_modelled_daily` | date | modelled Modulate STT cost: Prometheus seconds × committed rate-card price |

All four are partitioned by `date` and clustered. Loads are **idempotent per date**: the run's
dates are deleted and re-inserted inside one BigQuery transaction, so re-running a date replaces
it rather than doubling it. A column added to a loader's `SCHEMAS` is added to the live table
automatically (nullable, before the load); any other schema change needs a migration.

## Validation

`run_unit_cost.py` refuses to load unless:

1. every variable pool reconciles within `--recon-tolerance-pct` (default **0.5%**) — including
   `gcp_total_export`, which is the check that the component classifier loses nothing;
2. every requested date produced allocated rows;
3. no output contains a hex run long enough to be a raw uid.

`llm_openai_ledger_coverage` is a **diagnostic** row, not an allocation check: it reports how much
of the OpenAI invoice the per-attempt ledger explains (the rest becomes `llm_direct_residual`).
It is excluded from the tolerance gate on purpose.

## Cost of a run

The Gateway ledger pull dominates run cost and elapsed time. It uses field masks
and pagination. Other billable operations include the BigQuery billing-export
queries, the users snapshot, the hourly usage scan, and BigQuery storage and load
DML. Use the private billing export to estimate a daily run or backfill.

## Backfilling

```bash
python3 backend/scripts/finops/run_unit_cost.py \
    --backfill-from 2026-09-01 --date 2026-09-07 --load
```

Do **not** backfill before **2026-09-01**: desktop ledger attribution rolled out on 09-01, so
2026-08-31 has no desktop ledger rows and its plan/cohort split is not comparable.

The window is assembled as one run so it shares a single users snapshot; the per-`(day, uid)`
allocation itself is day-local, so a date computed inside a window and the same date computed
alone are identical for the same inputs and the same `--cohort-window-start`.

## Accuracy against the 2026-09-09 evidence record

Replaying the record's own raw pulls through this code
(`assemble_unit_cost.py <raw> <out> 2026-09-01 2026-09-06 2026-08-31`) reproduces
`derived6/unit_cost_by_{plan,cohort,cohort_plan,platform_union}.csv` and
`platform_alt_denominators.csv` with **zero value differences** on every shared column.

Two deliberate differences from the code that produced the record:

1. **A new column `shared_activity_per_day`** appears in the roll-up CSVs. `shared_activity` was
   always computed per user-day and always fed `variable_total_activity`; it simply had no column
   of its own. No existing value changed.
2. **`byok_active` parsing.** The old code compared the CSV value to `"True"` while the puller
   writes `"true"`, so `byok` was always `False`. It is now compared case-insensitively. The field
   is not used by any allocation, so no number moved.

Re-pulling a historical window later can give slightly different figures as the billing export
settles, one-time rules are applied, or a fresher users snapshot is used; no allocation logic changes.

## Files

| file | role |
|---|---|
| `run_unit_cost.py` | the entrypoint: pull → assemble → validate → load |
| `assemble_unit_cost.py` | the allocator. Pure functions are unit tested in `backend/tests/unit/test_finops_unit_cost.py` |
| `load_bigquery.py` | dataset/table creation and idempotent per-date loads |
| `gcpauth.py` | the two identities, verified by name before use |
| `pull_gcp.py` + `gcp_component_classifier.sql` + `one_time_events.json` (private `FINOPS_CONFIG_DIR`) | billing export → components |
| `pull_ledger.py` | `llm_gateway_attempts` → per-uid and per-group daily aggregates |
| `pull_users.py` | users projection snapshot |
| `pull_hourly_usage.py` | transcription seconds per uid-day |
| `pull_prometheus.py` | VAD-forwarded audio hours |
| `pull_providers.py` + `pull_stt_costs.py` | OpenAI/Anthropic invoices and optional measured STT totals |
| `pull_stripe.py` | subscription book → MRR/ARPU by plan |
| `posthog_dau.py` | DAU by platform (denominators only) |
| `fs.py` | dependency-free Firestore REST client |

## Known gaps

* **Per-user STT vendor cost remains modelled.** `stt_vendor_low` uses a $0.0043/min
  placeholder and `stt_vendor_high` is ×1.8. Optional measured Soniox/Deepgram company
  totals are separate lines (see below); Modulate has no measured feed here.
* **SaaS with no usage feed** is reconciled through Mercury bank cash rather than an API pool.
* **Half of variable cost is shared overhead** split by headcount because no per-uid request or
  Firestore-read counter exists. `shared_activity` is the alternative, not a better truth.
* **The ledger's `app_platform` header is written only by `desktop_proactivity`**, so request-level
  platform is unavailable; platform comes from the users cohort join.
* **Stripe is a snapshot**, not history. `plan_revenue_daily.snapshot_date` says so on every row.
  A date's book is written once, by the first run that reaches it (first snapshot wins, 2026-12-20):
  a later gap-fill or explicit rerun keeps the earlier rows, and only a same-day rerun replaces
  them. The scheduled run writes the frontier's book first (`run_unit_cost.py --book-only`), so a
  run that fails later still leaves that day's `snapshot_date`. Before this, a failed run
  (2026-12-05, 12-07, 12-16, 12-17) left its snapshot day empty and the next run's gap-fill moved
  the date under its own `snapshot_date`; Omi TV's MRR by plan drew those days as holes. The board
  also bridges up to 3 missing days between two books that differ by at most 3%, marked
  "Carried from".
  A failed execution (after its retry) alerts through
  `backend/deploy/monitoring/finops-unit-cost-job-failed.alert.json`; bind the team channel when applying.

## Measured STT invoices (optional, company totals)

`pull_providers.py` also pulls Soniox `GET /v1/usage/summary` using whole UTC days,
with a midnight-exclusive end. It sums `cost_usd` for `stt-*` models, including
input/output and API/playground cost once. The summary has no pagination; windows
larger than 366 days are split without overlap. No per-request identifiers reach disk.
API contract: <https://soniox.com/docs/api-reference/other/get_usage_summary>.
The hermetic JSON fixtures in `backend/tests/unit/fixtures/finops/` are reduced
published response examples, not live account captures.

`raw/stt_vendor_cost_daily.json` records daily decimal USD amounts and skipped
providers. It is overwritten on every pull, so a missing key cannot reuse an older
invoice from the same run directory. Missing/unreadable/empty secrets (including a
non-UTF-8 mount) and usage API 401/403 responses warn and skip only that provider;
they do not publish zero cost. Other API/shape failures fail the pull to avoid
publishing a false invoice.

Deepgram measured dollars are streaming/sync `nova`, `base`, `enhanced`, and
`whisper` only. Any other positive line item on that UTC day is `unclassified`.
The day is stored under `incomplete` with `usd` (known STT) and `unclassified_usd`,
and that provider is omitted from `providers`, so it is not published as
`method=measured`. TTS such as `aura` stays out of the STT total; a new or unknown
positive line item must not disappear inside a measured row. A published measured
row does not claim `delta_pct`: the dollars are the accepted invoice, and there
is no separate allocation to compare. Incomplete days are omitted, so they do
not publish a zero delta either.

The existing assembler and `load_bigquery.py` publish the measured lines to:

- `based-hardware.omi_finops.unit_cost_daily`: `date`, `usd`,
  `segment_type='total'`, `segment='all'`, `method='measured'`,
  `component='stt_soniox_measured'` (and `stt_deepgram_measured` when configured).
- `based-hardware.omi_finops.unit_cost_reconciliation`: matching `pool`,
  `pool_usd`, `allocated_usd`, `invoice_source='<provider>_usage_api'`.
  Here `allocated_usd` means published company total, not user allocation.

These are company-only rows (`users=0`, `usd_per_user_day=NULL`). They do not change
plan/user allocation or the existing modelled `gross_total`. A TV reader must use
these measured components instead of its hand-entered STT constant; do not add them
to `gross_total` or `stt_vendor_low/high` (which already model vendor STT).
Absence means unknown/unavailable; an explicit zero means a successful zero-cost
summary. The loader replaces each requested date in its existing transaction:
latest completed load wins, never appends the same invoice twice. A later skipped
pull removes that date's measured line along with the normal date replacement.

Soniox `client_reference_id` can support a later per-user/plan join via usage logs,
but the current `utils/stt/soniox.py` config does not set it. Adding identity tagging
and a historical plan join is outside this company-total pull.

### Secret wiring and dark deployment

Backend ExternalSecret values map `SONIOX_API_KEY` to Secret Manager
`projects/based-hardware/secrets/SONIOX_API_KEY` (same name for Deepgram).
`cloudrun.secret('soniox')` resolves either
`$FINOPS_SECRETS_DIR/SONIOX_API_KEY` or
`$FINOPS_SECRETS_DIR/SONIOX_API_KEY/SONIOX_API_KEY` (default directory
`/run/secrets/finops`). It performs no Secret Manager API lookup. Local pulls use
explicit `SONIOX_API_KEY` / `DEEPGRAM_API_KEY` environment variables only.

The job runs as `finops-writer@based-hardware.iam.gserviceaccount.com`. Its existing
deploy workflow does not mount either STT key. This change intentionally leaves
that workflow untouched; the orchestrator must add the mount after IAM is ready:

```text
/run/secrets/finops/SONIOX_API_KEY/SONIOX_API_KEY=SONIOX_API_KEY:latest
```

On 2026-10-17, `ro-prod` could read the job definition and project IAM policy, but
`gcloud secrets get-iam-policy SONIOX_API_KEY --project=based-hardware` was denied
`secretmanager.secrets.getIamPolicy`. Project-level grants for the job SA were
BigQuery jobUser and Datastore viewer; secret-level access remains **unverified**.
David can inspect the secret policy, and if no accessor grant exists, run:

```bash
gcloud secrets add-iam-policy-binding SONIOX_API_KEY --project=based-hardware --member=serviceAccount:finops-writer@based-hardware.iam.gserviceaccount.com --role=roles/secretmanager.secretAccessor
```

No secret payload, IAM mutation or deployment is required to land this code.
Do not add an inaccessible Cloud Run secret binding before granting access: Cloud
Run may reject startup before the Python missing-secret skip can run.

### Deepgram scope

The runtime routing manifest currently prefers Parakeet/Modulate/Soniox and omits
Deepgram from deployed model lists; policy still permits cloud Deepgram streaming,
and `streaming._deepgram_client_for_request()` can use the company key as well as
BYOK. Therefore source inspection alone cannot establish zero company spend.
A dark Deepgram billing pull is included rather than treating it as zero. It
requires both the optional mounted `DEEPGRAM_API_KEY` and an explicitly verified
company `FINOPS_DEEPGRAM_PROJECT_ID` (no project discovery, no BYOK account reads).
It pulls hosted `billing/breakdown` through the following date, selects each exact
UTC daily bucket, and sums STT line items
(Nova/base/enhanced/Whisper, streaming or sync); Aura TTS is excluded. The key also
needs vendor-side billing-read permission; otherwise 401/403 skips it.
API contract: <https://developers.deepgram.com/reference/manage/billing/breakdown/get>.
Mount, IAM and project configuration belong to the orchestrator. No current
Deepgram dollar amount was read in this task because secret payloads are excluded.

### Backfill after access and mount are ready

Run inside the deployed producer image under its existing writer/runtime identity,
not under `ro-prod` (which cannot load BigQuery):

```bash
FINOPS_AUTH=cloudrun python /app/monorepo/backend/scripts/finops/run_unit_cost.py \
  --backfill-from 2026-10-01 --date 2026-10-17 --allow-unsettled --load
```

The normal job's date-range flags are inclusive. `--allow-unsettled` is needed for
Oct 16–17; those rows carry `inputs_settled=false` and must be rerun at D-2. For
settled history only on Oct 17 use `--date 2026-10-15` and omit that flag. The normal
Cloud Run entrypoint handles single-date runs via `FINOPS_DATE`; the range command
above must be invoked as the job's Python command, not passed as arguments to
`cloudrun_entry.py`. The orchestrator owns execution and deployment.

Cross-check measured totals against the canonical KB console receipt in private
`omi-knowledge-base`. These are comparison targets, not fixtures or substituted invoice data.

## Mercury vendor spend (dark, Read Only)

`pull_mercury.py` adds company bank-spend reconciliation without adding bank payments
to the existing GCP/STT/LLM cost pools. It is **default off**:
`FINOPS_MERCURY_ENABLED=true` and a mounted Mercury **Read Only** token are both
required. David creates the token and stores it as Secret Manager
`finops-mercury-readonly`. `cloudrun.secret('mercury')` reads a flat file or the
usual nested mount at:

```text
/run/secrets/finops/finops-mercury-readonly/finops-mercury-readonly=finops-mercury-readonly:latest
```

Local execution accepts explicit `FINOPS_MERCURY_READONLY_TOKEN` only. Disabled,
missing/empty/unreadable (including non-UTF-8) secrets and Mercury 401/403 responses warn and skip the
Mercury line without failing other pulls; no Mercury table is read or written on
a skip. Other API/shape errors fail the run. A previous ready file cannot be
reused after a skipped/failed pull. Successful-child warnings reach Cloud Logging.

[Mercury's current token policy](https://docs.mercury.com/docs/api-token-security-policies)
says **Read Only tokens do not require an IP whitelist**. No static-egress/NAT
change is required or included. Do not use a Read and Write token. If a future
token policy requires an allowlist, the orchestrator would need a stable public
egress IP (for example Cloud Run VPC egress routed through Cloud NAT with a reserved
address) and whitelist that address before activation. That infrastructure is not
part of this pull. Tokens unused for 45 days may be deleted by Mercury.

The runtime SA is still `finops-writer@based-hardware.iam.gserviceaccount.com`.
`ro-prod` cannot read this secret's IAM policy (`getIamPolicy` denied on 2026-10-17),
so secret-level access is unverified. After David creates the secret, if needed:

```bash
gcloud secrets add-iam-policy-binding finops-mercury-readonly --project=based-hardware --member=serviceAccount:finops-writer@based-hardware.iam.gserviceaccount.com --role=roles/secretmanager.secretAccessor
```

No payload was read and no IAM, mount, flag or deploy change was applied here.

### Projection and classification

The all-accounts [transactions endpoint](https://docs.mercury.com/reference/listtransactions)
is GET-only. Each daily run refreshes the **90 posted UTC dates ending at the job's
`--date`** (normally D-2). Requests use `postedStart/postedEnd`, not the API's
created-date `start/end`. The projection accepts only `status='sent'`, non-null
`postedAt`, and negative account-USD amounts. It buckets the timezone-aware posted
timestamp into UTC and applies the half-open end locally. It never uses foreign
merchant minor-unit amounts or the credit-statement endpoint's different signs.
Pagination uses the last actual transaction ID as `start_after` (exclusive),
matching the [official Go SDK](https://github.com/MercuryTechnologies/mercury-go/blob/166dc7d99d3f5fc59672f60deaf910f23ca62860/packages/pagination/pagination.go#L43-L54),
dedupes IDs in memory, and fails on a non-advancing cursor. It does not infer a
request cursor from the potentially different `page.nextPage` value.

Raw responses never reach files, BigQuery or logs. The normalized artifact stores
only date, checked-in canonical vendor, category, USD amount and aggregate count,
plus window/status metadata. No account/card numbers or IDs, person names, memo,
note, attachment or raw counterparty strings are persisted. Redirects are refused
and HTTP/shape failures use bounded messages. Fixtures are synthetic API-shape
examples containing privacy canaries; no bank API was called to record them.

`mercury_vendor_map.json` (loaded from `FINOPS_CONFIG_DIR`) schema v2 uses normalized
token-boundary aliases, with the longest matching alias winning, followed by `mercuryCategory`
rules and then `categoryData.name` rules, and finally `uncategorized_kind_rules` by transaction
kind: an unlabelled `outgoingPayment` (wire/ACH) is `other_opex` under the synthetic vendor
`uncategorized_payment`, because those are suppliers and contractors. A SaaS paid by wire/ACH
must therefore have a vendor alias or a Mercury category. Excluded kinds/categories always win.
The map keeps schema v1 readable with no category rules and a zero uncategorized threshold
(the operating threshold is set in the private map). It seeds explicit known vendor aliases and generic category rules; rule-classified
aggregates use the synthetic vendor labels `mercury_category` and `category_data`, never raw
counterparty names. Yearly cadence is **detected from charge history** (`detect_annual_charges`),
never inferred from a merchant name: a charge is an annual bill when it repeats about every 12
months (gap 304–426 days to its neighbour), when it is ≥5× that vendor's other-charge median,
or — for a vendor seen exactly once — as an ambiguous one-off amortized ÷12 and reported as
`estimated`. `annual: true` in the map is only a manual correction that forces the annual
treatment (SaaS vendors only); `annual: false` means auto-detect, the default.

| Category | Treatment |
| --- | --- |
| `saas` | Non-GCP software subscriptions; drives the TV SaaS line |
| `stt_vendor`, `llm_vendor` | Cash cross-check against provider invoices; never add to usage costs. Anthropic maps to `saas` since 2026-10-22: its Mercury cash is Claude team seats, not per-customer API spend |
| `infra_non_gcp` | Non-GCP infrastructure/platform cash spend (Modal, AWS, Runpod, …), including outgoing Stripe fees; drives the TV "Infra (non-GCP)" line. The run-rate table's `amount_usd` excludes the `stripe_fees` vendor (that cash is measured on the `stripe_fee_daily` line; the two must never stack) but carries its own run rate in `stripe_fees_usd`, so the TV can count it on the infra line only on a day the measured fee line is unavailable — never on both lines, never on neither |
| `gcp` | Excluded from TV addition; already covered by GCP billing |
| `marketing`, `fulfillment`, `hardware_cogs`, `travel_meals`, `professional_services`, `facilities`, `other_opex` | Reconciliation categories only; never included in the SaaS line |
| `excluded` | Payroll, internal/treasury transfers, card repayments, expense reimbursements, taxes, refunds/credits and explicitly excluded hardware categories; collapsed to vendor `excluded` |
| `unmapped` | Uncategorized outgoing spend, one total and count per UTC date, no counterparty detail |

Category rules reconcile common advertising, shipping, travel, meal, hardware,
professional-service and office spend without claiming those expenses are SaaS.
`Software` / `Software & Subscriptions` / `Software Costs` map to `saas` after
vendor aliases and Mercury categories have been checked. Thus an Advertising
transaction remains marketing even if its accounting category says Software &
Subscriptions. Vendor aliases remain the most specific source: `Google Payment
Corp` stays GCP and Shopify stays SaaS even when the category fields disagree.
Aliases added from the 2026-10-23 read-only 13-month check (company vendors
only, never person names): `modal group` (Modal's compute wire →
`infra_non_gcp`, not SaaS), `www deepgram com` (annual-scale STT cash wire →
`stt_vendor`), and named SaaS entries for the Software-category posters seen
once in 12 months (`vanta`, `mintlify`) plus monthly `greptile`, so cadence
detection reads each vendor's own series instead of the blended
`mercury_category` aggregate.

Incoming credits/refunds are outside this outgoing-spend feed and are not netted
against bills. External ACH/wire transfers are **not** blanket-excluded: they may
be vendor payments. Transactions without an alias or recognized category remain
uncategorized. Generic `Stripe`/`Stripe Inc` descriptors
also remain unmapped; only explicit `Stripe Fee`/`Stripe Fees` aliases classify
as outgoing fees. Stripe fees withheld from
incoming payouts cannot be measured as outgoing transactions here; do not invent
them from net deposits. The initial alias map needs human review against Mercury's
own dashboard; extend it there, never by logging unknown counterparties. Mixed
monthly/annual bills for one canonical vendor need separate verified aliases.

### BigQuery and TV contract

The existing `load_bigquery.py` path loads three date-partitioned aggregate tables:

- `based-hardware.omi_finops.mercury_vendor_spend_daily`: `date`, `vendor`, `category`,
  `amount_usd` (NUMERIC, positive outgoing spend), `transaction_count`, `run_id`, `computed_at`.
- `based-hardware.omi_finops.mercury_saas_daily`: `date`, `vendor='all'`, `category='saas'`,
  **`amount_usd`** (daily TV line), `annual_monthly_usd`, `annual_estimated_usd`
  (the ÷12 portion from ambiguous one-off vendors), `unmapped_usd`, `unmapped_count`,
  `coverage_days`, `annual_history_complete`, `annual_history_reason`,
  `inputs_complete`, `run_id`, `computed_at`.
- `based-hardware.omi_finops.mercury_infra_non_gcp_daily`: the SaaS run-rate
  schema plus a `stripe_fees_usd` column, at `category='infra_non_gcp'` — the
  same run-rate treatment as SaaS over non-GCP infrastructure cash (Modal, AWS,
  Runpod, …), feeding the TV "Infra (non-GCP)" cost line. The `stripe_fees`
  vendor is kept out of `amount_usd` (measured on `stripe_fee_daily` instead)
  and reported separately in `stripe_fees_usd`, which the TV counts on the
  infra line only on a day the measured fee line is unavailable. The table is
  created whole from `SCHEMAS` on its first load (every produced field has a
  column, pinned by test) and stays dark until then, so the wall shows an
  unavailable line, never a guess. Reconciling an OLDER live table against the
  current schema is #23354's job, not this loader's.

Every successful refresh replaces **all 90 dates**, including zero-spend dates,
through the existing per-table delete/insert transaction. The daily unmapped row
exists even when zero and proves a successfully fetched date. Older aggregates
are retained, not appended/reinserted into the refreshed range. A bounded 100 MiB
BigQuery history read retrieves only older aggregates for annual amortization.
Late corrections older than 90 days require an explicit backfill.

TV `amount_usd` = `(non-annual SaaS paid over [date-29,date] + active annual bills/12) / 30.4375`.
Annual bills remain active from posted day through the day before their 12-month
anniversary (Feb 29 clamps to Feb 28); a bill is annual by detected cadence
(yearly repeat, ≥5× the vendor's monthly-median outlier, ambiguous one-off, or a
manual `annual: true` override), and one-off amortization is broken out in
`annual_estimated_usd` so the `estimated` label is visible in the data. Known
annual aggregates continue contributing after they age out of the 90-day API
refresh. NUMERIC outputs round to nine decimal places. SaaS never includes GCP,
LLM, STT, other infrastructure or excluded spend.

`inputs_complete` requires all 30 posted days. Uncategorized spend is excluded
from the run rate and no longer holds a day incomplete (David 2026-12-04: the
undercount is accepted; before that, uncategorized spend above `max_uncategorized_usd`
in the rolling 30-day window blocked completeness). `max_uncategorized_usd` (set in the private
map) now only feeds the separate annual-history signal below. The existing BigQuery fields `unmapped_usd` and `unmapped_count`
retain their names for loader/admin compatibility; they now mean uncategorized
USD and transaction count. Unlabelled wires/ACH are `other_opex`, so the
residual is mostly unlabelled card spend; it is reported in `unmapped_usd` and
never added to SaaS. Add a category or vendor map rule when its nature is known.
`annual_history_complete` is its own signal and now requires a full preceding
365 covered days **regardless of configured annual vendors** — an empty
override map no longer implies complete (2026-10-23, Luna r3 finding 4: the
2026-07-04 ledger start is ~109 days and cannot rule out yearly bills; the
13-month read-only check confirmed such charges exist outside the window).
Annual uncategorized spend above the same threshold also blocks it. While
incomplete, `annual_history_reason` names the gate — `history_under_12_months`
or `uncategorized_above_threshold` — and the value still amortizes every annual
bill and one-off the seeded history contains.
The reader should require `inputs_complete=true` and fresh `computed_at` (for
example within 3 days), prefer this USD value over `SAAS_MONTHLY_USD/30.4375`,
and use the dated `SAAS_AS_OF` estimate only when no complete fresh row exists.
Treat `annual_history_complete=false` as a disclosed partial labelled with its
reason, not as an unavailable line: the wall shows the amortized value and
appends the partial note.
Preserve an explicit measured zero. The admin wall reads this table through
`wall-finops.ts` (`saasMeasured` + `saasAnnualPartial`), which is in place.

The infra run rate keeps the SaaS read gates but not the SaaS display rule:
while `annual_history_complete=false` the run rate is a **floor**, not a
measurement — the cadence treatment amortizes only charges the ledger holds,
so an annual bill posted before the ledger starts (the 2026-01-08 Modal wire)
contributes nothing, and a first-seen charge is an ambiguous one-off ÷12. The
wall shows max(measured, dated `INFRA_MONTHLY_USD` fallback), still labelled
partial with the producer's reason, so a fresh-but-short row never drops the
known Modal bill from the all-in total; once the history is complete the
measured value stands alone. `stripe_fees_usd` is counted on the infra line
only on a day the measured fee line is unavailable, so those fees are never on
both lines and never on neither.

Bank posting dates and prepayments differ from provider usage days. Reconcile
`mercury_vendor_spend_daily` by vendor/month against every non-GCP invoice and the
unmapped total, allowing timing, credits and prepaid-balance differences; do not
replace daily usage invoices with same-day bank debits or sum both.

To seed complete annual history, run the deployed producer once with a widened
window. `pull_mercury.py` reads `FINOPS_MERCURY_BACKFILL_DAYS` (91..400) from
the environment because the Cloud Run job invokes it with fixed arguments; the
env var widens that one run's Mercury pull to N posted days ending at the run's
D-2 date. The one-time deploy step for the lead:

```bash
# 1. Add the var to the deployed job. The workflow deploys the job with a fixed
#    env list, so --set-env-vars must repeat all of it (project: based-hardware).
gcloud run jobs update finops-unit-cost-job --region us-central1 \
  --set-env-vars=FINOPS_LOCK_BUCKET=based-hardware-finops-runs,FINOPS_AUTH=cloudrun,FINOPS_WRITER_SA=finops-writer@based-hardware.iam.gserviceaccount.com,FINOPS_MERCURY_ENABLED=true,FINOPS_MERCURY_BACKFILL_DAYS=400
# 2. Execute once (gap-fill loads the frontier date; Mercury pulls 400 days).
gcloud run jobs execute finops-unit-cost-job --region us-central1 --wait
# 3. Remove the var: re-run step 1 without FINOPS_MERCURY_BACKFILL_DAYS, or
#    redeploy the job from the workflow, which resets the env list.
```

The backfill is idempotent on (date, vendor): the aggregate artifact is keyed
(date, vendor, category) — duplicate keys are rejected — and the loader's
per-date delete/insert transaction replaces exactly the window's dates, never
appending, so re-running the backfill re-derives the same rows. A 400-day window
covers 13 months, after which `annual_history_complete` can turn true for
current dates (subject to the uncategorized year-window gate).

The manual in-image path stays available for an explicit window, pulling into
an existing complete FinOps run's raw directory, then invoking the existing
loader:

```bash
# Inside the producer image, writer runtime identity, access/mount/flag already ready.
python /app/monorepo/backend/scripts/finops/pull_mercury.py --end 2026-10-15 --backfill-from 2025-09-11 --raw /tmp/finops-runs/history/raw
# Use load_bigquery.py with that run's normal --derived/--raw/--run-id arguments.
```

The raw directory must belong to a fully assembled FinOps run; do not invoke the
normal loader with only Mercury inputs. No backfill, database write or deployment
was run as part of this implementation.

## Subscription book rules (2026-10-22, round 3)

The same `pull_stripe.py` run writes the book first (`raw/stripe_plan_mrr.json`):

* **Currency scale follows the price**: zero-decimal currencies (JPY, KRW, VND,
  … — <https://docs.stripe.com/currencies#zero-decimal>) are NOT divided by 100;
  three-decimal currencies (BHD, JOD, KWD, OMR) divide by 1000. A JPY ¥1,200
  price is 1,200 major units, never "$12".
* **`mrr_usd` is USD only.** A non-USD price is never booked as dollars (no
  implicit FX): its customer still counts as paying, its native monthly amount
  is reported per currency (`non_usd_mrr_native` in the artifact), and
  `non_usd_paying_subs` lets the wall label the figure partial.
* **Customers, not items.** `paying_subs` counts a customer once per plan,
  never per subscription item; `paying_customers` (new nullable
  `plan_revenue_daily` column, added to a live table automatically by the
  loader's schema reconcile) is the book-wide distinct customer
  count repeated on every plan row — the wall takes MAX per snapshot day, not
  the plan-row sum, and falls back to the sum (labelled item-based) on rows
  written before the column existed. Old artifacts load with NULL.

## Measured Stripe processing fees

`pull_stripe.py --end <date>` refreshes the trailing 90 posted UTC days of
balance transactions into `raw/stripe_fee_daily.json`: per day the signed `fee`
sum across **all** transaction types, gross `charge`/`payment` volume, the row
count, and how many rows were non-USD (counted, never summed — no implicit FX).
Fee semantics follow the documented contract
(<https://docs.stripe.com/api/balance_transactions/object>): `fee` is
"Represented as a positive integer when assessed", the funds direction lives in
`amount`, and a refund hands the previously assessed fee back as negative
`fee_details` entries (type `stripe_fee`) matching a negative `fee` — so summing
the API's signed `fee` nets refunds on the refund's own day. When `fee_details`
is present it is authoritative: a breakdown that does not sum to `fee` is a
shape failure, never a guessed number. A charge converted into the account's
USD balance already arrives as a `usd` row (`exchange_rate` set, per the docs'
EUR example), so the non-USD count covers only balances held in other
currencies; the wall labels the fee line partial while that count is non-zero.
Only aggregates are persisted; no transaction or customer ids.
The loader writes `omi_finops.stripe_fee_daily` (date-partitioned, idempotent
per date, replaced with each refresh) and is **dark while the fee source is
unavailable**: a restricted Stripe key without balance-transaction read scope
gets 401/403, the artifact is written with `status=skipped` and the exact
grant needed (Read on the "Balance" category, `GET /v1/balance_transactions`),
no table is created or read, and the daily job is unaffected. Transport or
shape failures also skip (`reason=error`) rather than publish a guessed number
or lose the subscription book, which is written first.

The TV reads it through `wall-finops.ts` (`fetchStripeFeeHistory`, carrying
`foreign_transaction_count` so the wall can label coverage), kept
outside the plan-cost query so a dark fee table can never fail the plan/STT/SaaS
legs; the wall shows the fee line as unavailable with the missing scope until
the first successful pull creates the table.

## Vendor balance snapshots: the measured Soniox day-rate (2026-10-22)

The Soniox **organization** key (`FINOPS_SONIOX_ORG_KEY`) has no usage, invoice
or billing API — every such path returns 404. The one readable endpoint is
`GET https://api.soniox.com/v1/organization/balance` (`Authorization: Bearer`),
which returns `used_balance_usd` (cumulative, a string), `available_balance_usd`
and `invoice_billing_enabled`. `pull_vendor_balance.py` snapshots those parsed
numbers once per daily run into `raw/vendor_balance_snapshot.json`; the pull
logs and artifact carry parsed numbers only — never the key and never the raw
response body.

The loader writes two dark-able tables:

- `omi_finops.vendor_balance_snapshot` — one row per successful pull
  (`date`, `ts`, `vendor`, `used_usd`, `available_usd`,
  `invoice_billing_enabled`), idempotent per (date, vendor).
  Money is rendered to the NUMERIC contract at the artifact boundary (at most
  nine fractional digits, rounded half-up; the loader re-renders it too), because
  the vendor sends longer decimals than BigQuery NUMERIC accepts.
- `omi_finops.vendor_balance_spend_daily` — the **derived day rate**: each
  interval between consecutive snapshots belongs to the UTC days strictly
  after the previous snapshot's day through the current snapshot's day
  (daily runs ⇒ exactly the snapshot's own day). A run gap spreads the delta
  evenly over the missed days and flags them `gap_spread` (an assumption, not
  a measurement). A lower `used` value is a recharge/reset: that day is
  unmeasured (`usd` NULL, flag `baseline_reset`) and the new value becomes
  the next interval's baseline. The whole trailing window is recomputed from
  the snapshot table on every run, so the spread/reset rules can change
  without backfilling.

Optional by design: a missing key, a 401/403, or a transport/shape failure
writes `status=skipped` with a reason and never fails the daily job. The reason
is a fixed token — `key_unavailable`, `permission_unavailable`,
`redirect_refused`, `http_error`, `transport_error` or `invalid_response` — plus
an integer `http_status` on `http_error`; the daily job copies that token (never
free text, a URL, a header or a response body) onto its own stderr, because the
run's `pull.log` is ephemeral on Cloud Run. The TV
(`fetchVendorBalanceHistory`) shows Soniox as **measured** with its as-of
date only once **≥2 snapshots** exist; before that the labelled, dated
console constant (read 2026-10-16, STALE after 14 days) stays as the
fallback, and a dark table is an explicit unavailable line, never a guess.

Secret wiring: `cloudrun.secret('soniox_org')` resolves the
`FINOPS_SONIOX_ORG_KEY` file mount (added to the deploy workflow's
`--set-secrets` on 2026-10-22; the secret is readable by
`finops-writer@based-hardware.iam.gserviceaccount.com`). Local runs use the
`FINOPS_SONIOX_ORG_KEY` env var. The separate `SONIOX_API_KEY` mount and its
usage-summary leg are unchanged; the balance series supersedes that line on
the wall once live.

## Modelled Modulate STT cost (no vendor API exists)

Modulate exposes no usage or balance API — every GET path probed returns 404 —
so its line can never be measured. `pull_prometheus.py` additionally pulls
`sum by (provider) (increase(omi_live_stt_audio_seconds_total[1d]))` (VAD
speech seconds flushed to backend-provider live sessions; the `modulate`
series is the measured volume), and `pull_modulate_modelled.py` multiplies it
by the **committed, dated unit price** from `backend/config/rate_card_v2.json`
(committed 2026-10-18 @ f6a358902db): **$0.06 per audio hour** — Modulate
"Multilingual Transcription" streaming WebSocket list price,
platform.modulate.ai (100 credits = $1, so $0.06/h is 6 credits/h); live SKU
`velma-2-stt-streaming`, not Velma Triage. Every row is `method=modelled`.
The rate card is SHA-pinned by backend tests; a price change is a reviewed
commit that updates the pinned expectations and this line's as-of date.

REST coverage uses `omi_prerecorded_vendor_audio_seconds_total{provider="modulate"}`
from Grafana `uid/prometheus` with `cluster!="__run__"` and `uid/gmp-cloud-run`
with `project_id="based-hardware",cluster="__run__",job="omi-cloud-run-application-metrics"`.
Only `outcome="ok"` is priced: `endpoint="stt"` at **$0.03/audio hour** and
`endpoint="lid"` at **$0.01/audio hour**. These prices, their public source and
2026-11-08 as-of date live in the finops-owned `modulate_prices.json`; the live
rate card is unchanged. Error seconds are logged as an unpriced upper bound.
Live and REST counters do not overlap; the REST cluster selectors keep GKE and
Cloud Run disjoint. The daily total is `(live_seconds * live_price +
rest_stt_seconds * rest_price + lid_seconds * lid_price) / 3600`.

Cloud Run `increase()` can miss audio sent before an instance's first scrape.
The wall's trailing-30-day variance against Mercury cash remains the reconciliation
authority, including any difference between public list prices and contract prices.

If any query fails (or an expected live/REST query is absent), the whole window
is skipped with `reason=gmp_query_failed`; stale ready rows are replaced by a
skipped artifact. A day with no series in either source gets no row. Missing
prices or series keep the line unavailable and the wall uses labelled Mercury
Modulate cash.

The loader writes `omi_finops.stt_modulate_modelled_daily` with total audio
seconds, `live_seconds`, `rest_stt_seconds`, `lid_seconds`, usd, the live price
and as-of date, `rest_price_usd_per_hour`, `lid_price_usd_per_hour` and
`method='modelled'`. The new columns are nullable for historical rows.
The Modulate ORG key binding (`FINOPS_MODULATE_ORG_KEY`) is mounted for a
future vendor API; **no code calls a Modulate endpoint with it**, pinned by
test.

## Settled spend ledger (PR1, additive)

The same daily job now assembles `derived/spend_daily.json` and
`derived/spend_daily_gcp_sku.json` from its existing aggregate artifacts. No
reader changes ship here. `assemble_spend_daily.py` is offline; the loader
reassembles with the exact Mercury run rates computed by `load_mercury.py`,
including retained annual history, through `derived/mercury_run_rates.json`.
Raw-only replay uses only the cash history in the run directory. Mercury run
rates with fewer than 30 covered days or `inputs_complete=false` are omitted
rather than publishing an undercount as measured/settled. Annual-history
caveats stay in `note`.

Ledger SaaS rates filter Anthropic, Replicate, xAI, OpenRouter, Pinecone and PostHog before cadence
detection, including retained annual history. Those vendors have separate cash
rows with their own basis flags and never enter `saas_tooling` or all-in through
that aggregate. The existing sibling `mercury_saas_daily` calculation is unchanged.

`spend_daily` is partitioned on `date` without expiry and clustered on
`line, source`. Key `(date, line, source, status)` is NOT NULL with a
`PRIMARY KEY ... NOT ENFORCED`; assembly and loading reject duplicate keys.
Other columns: `usd FLOAT64`, `in_all_in BOOL`, `in_margin_basis BOOL`,
`basis_class STRING`, `basis_version STRING`, `note STRING`,
`inputs_settled BOOL`, `run_id STRING`, `computed_at TIMESTAMP`.
`spend_daily_gcp_sku` holds `date, project_class (prod/dev), service, sku,
usd_net, run_id, computed_at`, partitioned by date and clustered by
`service, project_class`. Schemas live in `load_bigquery.SCHEMAS`.

Each source gets a staged transactional date-and-source DELETE/INSERT.
Empty successful/known-missing windows can delete stale rows without inserting
fake zeros (notably Modulate). Every spend transaction also deletes
`status='provisional' AND date < frontier`, as specified by the settlement
contract. Producer source replacement never matches `meter_live`. The only
cross-writer deletion is this stale-provisional housekeeping. Mercury's 90-day
refresh is independently scoped; it cannot delete older GCP/vendor rows.
SKU detail commits in the billing-source transaction. Different source families
remain independently refreshed; readers must use the main ledger for totals
and must not assume an atomic snapshot across source families.

The discoverable `unit_cost_daily` total is published after spend and the
other sibling loads. Gap-fill discovery requires billing spend from the same
run as that total, or from a spend-only run (run_id `spend-only_…`, which never writes
unit cost), so a failed or partial ledger load cannot be hidden by an already published
unit-cost total. On the first deployment, discovery may find no spend
table and load the frontier only; use the explicit backfill below for history.

### Basis and taxonomy (2026-11-28.1, SCA-5490)

The private margin decisions define basis **2026-11-28.1**. The flags mean:

- `in_margin_basis` = **variable cost** (the variable-margin diagnostic's numerator); it implies `in_all_in`.
  Margin 50 is not this: it is the trial-adjusted gross margin on Real Prod COGS (`in_all_in` +
  `saas_product_runtime` + `saas_posthog`), profit basis `2026-12-18.1` (below).
- `in_all_in` = all-in cost.
- neither = **memo**: kept for transparency, never in a margin total (`basis_class = memo`).

The KB `projects/admin-omi-tv-dashboard/margin-basis.json` is authoritative.
After a ruling: bump its version, run
`python3 backend/scripts/finops/sync_spend_basis.py /path/to/margin-basis.json --output /path/to/omi-knowledge-base/projects/admin-omi-tv-dashboard/finops-config/spend_basis.json`,
commit to private `omi-knowledge-base`, promote the GCS config bundle, and rerun
affected dates (`FINOPS_SPEND_BACKFILL_FROM`, below). Every row carries the
projection version; readers must not mix versions within a day.

| Line | Source / status | All-in | Variable | Class |
| --- | --- | --- | --- | --- |
| `gcp:{firestore,gcs,cloud_run,compute}:usage` | billing_export / billed | yes | yes | variable |
| `gcp:<service_slug>` (service minus its usage SKUs) | billing_export / billed | yes | no | fixed |
| `gcp_vertex_ai`, `gcp_gemini_api` | billing_export / billed | yes | yes | variable |
| `gcp_vertex_provisioned_throughput` | billing_export / billed | no | no | memo (a) |
| `gcp_dev` | billing_export / billed | no | no | memo |
| `gcp_one_time` (prod rows matched by `one_time_events.json`) | billing_export / billed | no | no | memo |
| `llm_openai` | openai_admin_api / measured | yes | yes | variable |
| `llm_anthropic_api` | anthropic_admin_api / measured | yes | yes | variable (b) |
| `openrouter_run_rate` | mercury / estimate (30-day cash ÷ 30) | yes | yes | variable (f) |
| `stt_soniox`, `stt_deepgram` | usage/billing API / measured | yes | yes | variable |
| `stt_modulate_run_rate` | mercury / estimate (30-day cash ÷ 30) | yes | yes | variable (f) |
| `stripe_fees_subscription` | stripe_api / measured | yes | yes | variable (g) |
| `pinecone` | mercury / estimate (invoice ÷ days) | yes | yes | variable (i) |
| `saas_product_runtime` | Mercury named runtime vendors; included once in Real Prod COGS | no | no | memo |
| `saas_posthog` | Mercury PostHog bank rate; included once in Real Prod COGS | no | no | memo |
| `saas_engineering_tooling` | Mercury named engineering vendors | no | no | memo |
| `infra_non_gcp` | mercury / measured run rate | yes | no | fixed |
| `saas_coding_plans` | Mercury named recurring coding plans at their vendor cadence, separate from engineering tooling | no | no | memo |
| `saas_company_overhead`, `saas_one_time` | Mercury remainder and listed one-time charges | no | no | memo (ruling 18) |
| `stripe_fees_other` | stripe_api / measured | no | no | memo (g) |
| `saas_anthropic_seats`, `xai`, `replicate` | mercury / measured cash | no | no | memo (b, c) |
| `stt_modulate_modelled` | prometheus / estimate | no | no | crosscheck (f): never a cost |

**SaaS classes.** Before deploying the producer, add `product_runtime_vendors`
and `engineering_tooling_vendors` to the private `adjustments.saas_classes` in both
basis files. Keep the old shares through the rollback window for older producers.
Both lists use vendor map keys and exclude separate lines such as coding plans and
PostHog. The producer uses the same retained history and annual cadence for each
group, moves listed one-time charges to their memo, and assigns the remaining
non-product spend to overhead. It no longer emits `saas_unknown`. PostHog keeps
its separate bank rate (30 posted days / 30.4375). For each unmatched SaaS
merchant above $200 in the latest 30 posted days, the pull logs a
`mercury_unmatched_saas` warning with the rank, total, and window end.
Merchant names stay in memory.

Retired in 2026-11-28.1: `saas_tooling` (now its class lines), `agent_tooling_claude_code` (the $80 cap), `stripe_fees`
(all fees), the rate × MRR `stripe_fees_subscription` estimate, payment-day
`openrouter` / `stt_modulate_cash` cash, and the `rate_card` Pinecone row. Each
run owns its sources' windows (including `rate_card` and `stripe_api`), so the
retired rows are replaced by nothing on rerun.

**GCP usage split.** `pull_gcp.py` writes `gcp_day_margin_class.json` with
`MARGIN_CLASS_SQL`: Firestore read/write/delete ops, GCS Class A/B ops, Cloud Run
`backend`/`backend-integration`/`backend-sync`/`desktop-backend`,
and CPU/RAM SKUs of the audio GKE node pools (`batch-pipeline|parakeet|nllb|engine-|diarizer|vad-|backend-listen|pusher`)
are variable; GPU SKUs stay fixed (the busy share is not in billing). Its prod
total must match the service/SKU extract within $0.05 per day or assembly fails.
Both extracts carry `is_one_time` (the `one_time_events.json` rules); prod rows so
flagged go to `gcp_one_time` and leave both the usage and the fixed remainder, and
the two extracts' one-time totals must agree within $0.05 per day. Artifacts
pulled before the flag existed read it as false. Until the private
`spend_basis.json` is re-projected with `gcp_one_time`, assembly writes the line
with the memo flags (`ONE_TIME_RULE`); a basis that names it decides.

**Prepaid vendors (f).** OpenRouter and Modulate have no usage feed, so they use the
trailing 30-day Mercury cash ÷ 30, never the payment day's cash. Soniox and
Deepgram keep their usage APIs.

**Pinecone (i).** Pinecone bills usage in arrears early the next month. A day is
priced at the covering invoice (Pinecone cash in the following calendar month) ÷
the days of its month; until that invoice posts, the latest earlier invoice ÷ the
days of the month it covered (labelled interim in `note`). Pinecone is filtered
out of the SaaS run rate so it is never counted twice. Real usage × contract rate
replaces this when a usage feed exists.

**Stripe (g).** `pull_stripe.py` classifies each balance transaction: fees on
charges that paid an invoice (Stripe Billing collects every subscription period
through one) plus Stripe Billing fees are `subscription_fee_usd`; everything
else is the non-software memo. Standalone fee rows (`stripe_fee`, `stripe_fx_fee`,
`tax_fee`, with `fee` 0) count by their balance debit. The fee leg pins `Stripe-Version:
2024-10-28.acacia` so `invoice.charge` keeps its meaning. It tries paid-invoice
charge ids (Billing read), then expanded source charges (Charges read); with
neither permission the artifact has `split=unavailable` and both Stripe ledger
lines are absent (unavailable), never estimated.

Subscription fees are recognized over the billing period each charge paid for
(David 2026-12-04), the same basis as MRR: an annual plan's upfront fee is spread
over its year, a monthly plan's over its month. Periods come from the paid
invoice's line periods; the fee leg reaches back `RECOGNITION_HISTORY_DAYS` (366)
for subscription charges so earlier annual periods land their slices in the window.
The artifact carries `subscription_fee_recognized_usd` beside the cash
`subscription_fee_usd`, and `stripe_fees_subscription` takes the recognized figure.
Standalone monthly Stripe Billing fees posted on or after `BILLING_RECOGNITION_FROM`
(2027-01-01) whose description names their cycle (`(YYYY-MM-DD - YYYY-MM-DD)` or
`(YYYY-MM)`, at most 31 days) are spread evenly forward from their posting day over
that cycle length so they do not spike a single day or drop onto already-assembled
past days. Earlier Billing fees (whose posting days already settled full cash in
`spend_daily`), Billing fees without a usable cycle, and charges whose invoice has no
line period stay on their day, so deploying mid-month never double-counts a previously
settled Billing fee and requires no Billing-fee backfill (a revert mid-cycle after
`BILLING_RECOGNITION_FROM` would under-recognize the remainder of that cycle). The
expanded-source fallback has no periods, so the line stays on cash timing and its
`note` says so. `stripe_fees_other` (memo) stays cash: all fees minus cash subscription fees.
A paid invoice whose line period exceeds 400 days (not a plan interval) is booked
on its charge day rather than failing the leg.

Restating: only the days a spend run loads move to the recognized basis; older
`spend_daily` days keep cash timing. So that no fee is counted twice in a sum across
that boundary, charges created before `RECOGNITION_FROM` (2026-10-15) keep cash timing
in the recognized figure too: their fee is on their charge day, restated or not. Only
charges from 2026-10-15 on are spread. The rollout's spend backfill must start on or
before 2026-10-15; the 2026-12-04 rollout restates the job's 60-day maximum
(`SPEND_BACKFILL_CAP`), frontier minus 59 days. Annual charges from before the cutover
stay front-loaded on their cash day, so recognized fees read low until those periods
end; that is a timing understatement, never a double count. The loader enforces the order:
`check_recognition_boundary` refuses a spend load whose first recognized day is after
2026-10-15 while any `spend_daily` day since 2026-10-15 still holds a cash-timed
subscription fee, and names the backfill to run. A scheduled run that lands between
deploy and backfill fails loudly instead of double-counting; the backfill then
restates the gap and the next run passes.

**margin_daily.** Every spend load replaces the view `omi_finops.margin_daily`
(`load_bigquery.MARGIN_DAILY_VIEW`): per settled date the variable (`in_margin_basis`),
prod fixed cloud (`fixed_cloud_usd`: `in_all_in` non-variable non-SaaS), all-in (`all_in_usd`:
`in_all_in`, matching `spend_daily` flags on every date — Option A sets all `saas_*` lines
to `in_all_in=false` in `spend_basis.json`) and memo totals of the newest run per source
(NULL for a day mixing basis versions), `complete` (billing export, OpenAI, Mercury and the
Stripe subscription line present), `current_basis`, MRR from `plan_revenue_daily` and
revenue = MRR ÷ 30.44 (reported cash MRR, ruling h), daily margins, 7-day means and margins
(NULL unless all 7 days are complete and current), and Option A trial-adjusted fields
(`trial_credit_usd_day`, `trial_adjusted_variable_margin_pct`,
`trial_adjusted_variable_margin_pct_7d` from `2026-11-08` onward; variable and all-in margins are
labelled diagnostics). The TV wall, the KB daily series and the hourly meter read this view or the rows
under it; the TV Software profit tile headlines `prepaid_basis_monthly_software_profit_usd_7d` and
`prepaid_basis_gross_margin_pct_7d` when `profit_headline_basis_version` is `2026-12-18.1`.

**Stripe trial conversion (`pull_stripe.py --trial-start`).** Reuses the subscription
scan plus paid invoices to write `trial_conversion_daily.json` (daily `<=31d` standard
trials, rolling 60-day cohort conversion rates with 7-day follow-up, and expected daily
MRR credit from `2026-11-08` onward; pre-Nov-8 stays NULL). Stored as 4 nullable
book-wide columns on `plan_revenue_daily` (`standard_trialing_subs`,
`long_trialing_subs`, `trial_conversion_rate`, `trial_credit_usd_day`; `trial_conversion_rate` is the
blended rate with prepaid and 100%-off subscriptions counted, kept for basis 2026-11-28.1, and
`trial_conversion_rate_organic` below is the headline basis's rate); skipped pulls
preserve prior values. On a full daily run (which writes `mrr_usd` from the same pull),
a subscription the book already counts as paying is excluded from active trials so a
trial converting between usage day D and the snapshot (about D+2) is counted once in
`mrr_usd`, never also in `trial_credit_usd_day`. On a `--spend-only` backfill (which
does not rewrite `mrr_usd`), `run_unit_cost.py` passes `--no-exclude-paying-book` and
`update_plan_revenue_trials` only fills rows where `trial_credit_usd_day IS NULL`, so
already-settled days keep their original trial credit and NULL-fill days are not
undercounted.

**Profit basis 2026-12-18.1 (David Zhang 2026-12-18).** The same reconstruction also writes
three nullable columns on `plan_revenue_daily`: `prepaid_revenue_usd_day` (Shopify prepaid
bundles and Support prepaid-term restorations, marked `shopify_order`, `prepaid_days` or
`prepaid_code_redemption=1`, or the Shopify year code `omi_shopify_pro_year_20261102`: list price ÷
30.44 per day over the prepaid term, only on days the book carries the subscription at $0, one
customer once; stops at `ended_at` or an earlier `cancel_at`, never `canceled_at`; USD only),
`trial_credit_organic_delta_usd_day` (the credit with prepaid, Shopify-coupon and 100%-off
subscriptions out of the cohort and the credited trials, minus this run's `trial_credit_usd_day`)
and `trial_conversion_rate_organic`. `margin_daily` adds them plus
`prepaid_basis_revenue_day_usd`, `prepaid_basis_monthly_software_profit_usd(_7d)`,
`prepaid_basis_gross_margin_pct_7d` and `profit_headline_basis_version` (`2026-12-18.1` from
2026-12-19 on a row whose 7-day new-basis figures exist, else NULL; David Zhang 2026-12-19:
Margin 50 is this basis's trial-adjusted gross margin, target ≥ 50% on the trailing 7 settled days); the
2026-11-28.1 profit columns stay as data only and are never a headline (David Zhang 2026-12-20). The view picks up a new
`PROFIT_BASIS_SWITCH` only when `load_bigquery.py` next replaces it (the daily finops job). `update_plan_revenue_trials`
fills the three on their own NULL test, so a `--spend-only` backfill adds them to settled days without
touching their credit or MRR. The reference and the Dec 10–16 before/after are omi-workspace
`infra/finops/margin/prepaid_basis.py` and KB `evidence/2026-12-18-profit-basis-prepaid.md`.

### Spend-only backfill (SCA-5490)

`FINOPS_SPEND_BACKFILL_FROM=YYYY-MM-DD` on one job execution runs
`run_unit_cost.py --spend-only --backfill-from <date> --date <frontier> --load`
once for the whole window (at most 60 days: the fixed 90-day Mercury and Stripe
windows ending at the frontier must cover 30 posted days before the first date; one
`spend-backfill` lease, released even on timeout). It pulls only gcp (service/SKU and
the usage split; no allocation scans), prom/modulate, providers (OpenAI, Anthropic,
Soniox, Deepgram), mercury and stripe — never `stt` (pull_hourly_usage.py, a Firestore
collection-group scan) — assembles the spend
ledger, and loads only Mercury, Stripe fee, Modulate modelled, `spend_daily`,
`spend_daily_gcp_sku`, the 4 nullable Option A trial columns on existing
`plan_revenue_daily` rows (`update_plan_revenue_trials`, leaving historical MRR/plan
columns untouched), the `margin_daily` view, and refreshed `ledger_variable_total` /
`ledger_all_in_total` plan allocations in `unit_cost_daily` (`refresh_settled_plan_allocations`)
for restated dates that already have settled plan rows (reusing each date's existing
`(run_id, computed_at)` so `Margin by plan` stays pinned to the new `settlement_revision`
without restating MRR or base unit-cost rows). It never pulls the users snapshot, the
gateway ledger, Firestore or PostHog, and never replaces base `unit_cost_*` driver rows or
historical MRR rows. Remove the override after the run.

### Deploy-owner checklist (not executed by this PR)

1. Dispatch existing `.github/workflows/gcp_finops_unit_cost_job.yml` with
   `environment=development`, `branch=<PR head>`, `run_after_deploy=false` and
   `provision_scheduler=false`. Check the existing image smoke/identity checks.
   Do not execute the development job against production sources to smoke this
   additive table. Use offline replay below for the data path.
2. After review/merge and separate deploy authorization, dispatch that same
   workflow with `environment=prod`, `branch=main`, `run_after_deploy=false`.
   Keep the existing scheduler/identity. Record workflow run ID, deployed image
   digest/source SHA, and one new ledger row's run ID after execution.
3. Backfill **2026-10-01 through the UTC D-2 frontier**, oldest first. The new
   `FINOPS_BACKFILL_FROM=2026-10-01` loops at most 45 dates, each with its existing
   lease; it is mutually exclusive with `FINOPS_DATE`. Existing successful
   leases remain valid for six hours: wait for expiry rather than removing
   another execution's lock. Failures stop the loop. Before each serial
   BigQuery submission, the loader reserves a job ID in
   `locks/unit-cost/<date>.<generation>.pending` in the lock bucket. Success
   clears the marker. On failure, the entrypoint stops the local group, requests
   cancellation of any active job and waits for BigQuery to report `DONE`.
   An unresolved marker blocks release, retry reclaim and stale takeover.
   The daily book snapshot precedes date acquisition and uses
   `locks/unit-cost/book-<date>.pending`. Only the snapshot that created this
   marker may cancel its job. A pending snapshot blocks both a new snapshot
   and a full load for that date until BigQuery confirms completion.
   If submission was interrupted and the job cannot be found, the operator
   must reconcile that ID in the US location before clearing the marker.

   Retries skip still-owned dates only after verifying a matching settled
   billing-spend run and unit-cost total. An active lease without verified
   completion returns nonzero, including when completion discovery fails, so a
   contending backfill cannot report a hole as success.

   After a task timeout, the next attempt of the same Cloud Run execution and
   task index can reclaim its predecessor's unfinished date by GCS generation.
   Other tasks and executions still observe the six-hour lease.

   The daily **9000-second task timeout** allows 150 minutes for the plan book
   and up to four dates (three gaps plus the frontier). For a long single
   backfill, the deploy owner must first select a sufficient bounded task
   timeout (Cloud Run supports a longer job timeout); per-date pull timeout
   remains 3600 seconds. Alternatively, keep the job configuration unchanged
   and execute one settled `FINOPS_DATE` at a time, or use <=7-day local windows
   with `run_unit_cost.py --backfill-from <start> --date <end> --load` under the
   existing finops-writer path. These are deploy-owner actions, never ro-prod
   operations. Daily artifacts live in container memory; use per-date executions
   for a memory-bounded backfill if retaining the existing 2 GiB job limit.
4. Remove `FINOPS_BACKFILL_FROM` / `FINOPS_DATE` and restore any temporary timeout
   before resuming the unchanged daily scheduler. Check all dates are present,
   partition/cluster schema, optional skips, and reconciliation output.
5. The 2026-11-04 parity gate (`verify_spend_parity.py`) checked basis
   2026-11-06.1 and is retired with basis 2026-11-28.1 (SCA-5490). The
   readback is now `omi_finops.margin_daily` against each surface (TV chart and
   tile, KB daily series, meter) for one settled day, within $1/day.

Rollback: redeploy the previous job image (or revert the producer integration
and matching gap-fill discovery join). Existing readers and sibling-table
schemas stay intact. Leave the additive ledger tables for diagnosis; optional
table deletion is a separately authorized deploy-owner operation. Do not drop
the table while new gap-fill discovery still references it.
