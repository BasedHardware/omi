# Account-linked mobile chunk timing

The Diagnostics switch opts one signed-in account on one installation into timing reports. Product analytics consent, a settled matching identity, an Omi endpoint and the mobile-private-chunk-diagnostics flag are required. Allow time for an app/client release. After opt-in the next eligible wake at least 12 hours later uploads the local phone WAL snapshot. Opening Diagnostics also checks whether a report is due. A sleeping, offline or unpaired phone can miss a window. A missing row is unknown evidence.

## Read a report

Use the authenticated admin proxy or the existing admin key with a named X-Admin-User header. POST to /v1/admin/chunk-diagnostics/lookup with a JSON body containing uid and window (UTC Unix seconds divided by 43200, rounded down). Pass the returned next value as after until null. Try earlier windows for offline phones. The endpoint audits the operator and a digest of the owner. The account and cursor stay out of the URL.

Group pages by report_id and check the distinct page count against pages before treating a snapshot as complete. Within an installation and consent period, key identifies the same chunk across reports. The phone computes it with an installation/account-specific secret. It excludes on-device-only, held, playback-copy and unowned rows. Rows removed from the phone before observation are unavailable. Reports cover retained post-consent chunks up to 30 days old, including older unresolved chunks. A cap of 12,800 rows per snapshot bounds work; omitted is the number beyond the cap. Pages retry unchanged while the process lives. A restart may emit a new overlapping snapshot. Health values repeated across pages belong to the report as a whole.

start_ms and end_ms use the upload path's capture bounds; estimated identifies device clock estimates. sealed_ms is present only where the producer recorded a seal time. phone_accepted_ms is the phone's observation of an async upload, and phone_confirmed_ms is its timestamp for a synced WAL. A locally acknowledged empty clip is reported as empty_local and has no confirmation time. Existing phone acknowledgement clocks have one-second resolution. Turning off product analytics revokes prior timing-report consent. At lookup the server independently joins the last known async handle to owner-checked intake and content ledger metadata or the legacy job. server.processed_ms is the server's content completion clock, which can precede admission for reused content. A settled custody receipt has its own custody_settled_ms. Absent or expired evidence, including a synchronous response with no retained server handle, leaves server timing unknown. Times reflect their originating clocks.

## Retention and rollout

Before admitting users, enable the Firestore TTL policy on mobile_chunk_diagnostics.expires_at in the **serving data-plane database** and verify its state is ACTIVE. Use the deployment identity and the selected project/database:

```sh
gcloud firestore fields ttls update expires_at --collection-group=mobile_chunk_diagnostics --database="$DATABASE_ID" --project="$PROJECT_ID" --enable-ttl
gcloud firestore fields ttls list --collection-group=mobile_chunk_diagnostics --database="$DATABASE_ID" --project="$PROJECT_ID" --format='table(name,ttlConfig.state)'
```

Expiry is 30 days from the report observation. Lookup enforces expiry even while Firestore's asynchronous TTL sweep is pending. Parent-account erasure walks this user subcollection under the same deletion fence as writes. After verifying TTL, set MOBILE_CHUNK_DIAGNOSTICS_ENABLED=true on the serving backend. The default refuses writes. Grant the feature flag to a small iOS/Android cohort first. Compare reporting coverage, payload bytes and capture latency; disable the flag to stop further uploads. No report body goes to product analytics. The separate manual support bundle is unchanged in format and its preview is masked from session replay.

## Estimating monthly cost

For a 30-day month, budget up to 60 snapshots per enrolled, active phone. Multiply by the average page count (one per 200 chunks, rounded up, with a minimum of one). Each page is one authenticated HTTP request, two deletion-fence transaction reads and one Firestore document write, followed by one TTL delete at expiry. An identical retry reuses the document but still incurs operations. Backend evidence is joined on support lookup only.

As an illustration, 10,000 reporting phones averaging one 20 KiB page per window produce 600,000 requests and about 11.4 GiB of rolling payload. At Iowa Standard list rates before free quotas, page writes cost $0.54/month, two fence reads per page $0.36, TTL deletes $0.06, and steady-state payload storage roughly $1.70. Compute, logs, indexes, auth, flag evaluation, support reads, retries, backups and regional pricing change the total. A paid pilot of 1,000 phones at the same reporting rate uses one tenth the volume. Track actual payload sizes, pages and enrolled active phones before widening the cohort. See [Firestore pricing](https://cloud.google.com/firestore/pricing).
