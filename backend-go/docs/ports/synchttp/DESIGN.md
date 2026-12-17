# gp-sync-http

This dark unit targets db62e6235634. Paths below are relative to backend. Unit construction is inert. No apid or workerd binary imports it. The source is routers/sync.py, including hidden Cloud Tasks endpoints. DELETE on the job path belongs to a different router.

## Routes

M denotes EffectMutation and R denotes EffectPureRead. Playback can warm or enqueue an artifact. Polls spend a shared Redis counter. PUT can spend that counter on a receipt lookup. The first twelve rows use the authenticated owner and deletion gate. The last four use service OIDC.

| Method | Path | Effect | Normal response | Python source |
|---|---|---|---|---|
| POST | /v2/sync-capture-manifest | M | 200 manifest | routers/sync.py:335-395 |
| PUT | /v2/sync-local-files | M | 204 upload, 202 receipt, 503 wait | routers/sync.py:398-451 |
| POST | /v2/sync-capture-end | M | 200 accepted, retry | routers/sync.py:469-503 |
| POST | /v1/sync/audio/{conversation_id}/precache | M | 200 status | routers/sync.py:588-610 |
| GET | /v1/sync/audio/{conversation_id}/urls | M | 200 audio_files | routers/sync.py:613-637 |
| GET | /v1/sync/audio/{conversation_id}/{audio_file_id} | M | 200, 202, 206, 307 or 416 | routers/sync.py:644-722 |
| POST | /v1/sync-local-files | R | 410 with Deprecation and Link | routers/sync.py:293,731-741 |
| POST | /v2/capture-receipts/upload | M | 202 after reconstruction | routers/sync.py:751-757 |
| POST | /v2/sync-local-files | M | 202 receipt or 200 empty | routers/sync.py:758-1710 |
| POST | /v2/sync-local-files/{job_id}/release-hold | M | 200 accepted | routers/sync.py:1713-1733 |
| GET | /v2/sync-local-files/{job_id} | M | 200 status | routers/sync.py:1736-1896 |
| POST | /v2/sync-local-files/receipts/wait | M | 200 receipts and fallback, 404 when off | routers/sync.py:1903-2025 |
| POST | /v2/sync-jobs/run | M | 200 worker result or retired drop | routers/sync.py:2071-2124 |
| POST | /v2/audio-merge-jobs/run | M | 200 disposition, 409 lock, 5xx retry | routers/sync.py:2199-2245,2420-2672 |
| POST | /v2/cap-hold-recovery/sweep | M | 200 sweep report | routers/sync.py:2677-2680 |
| POST | /v2/batch-census/run | R | 200 snapshot or hourly ages | routers/sync.py:2683-2689 |

## Implicit state

* The shell authenticates before a handler sees a tenant. In the executable wiring example, Fenced.Read and Fenced.Write pass that same call and tenant to docstore.FencedRead and docstore.Fenced. The store builds references with docstore.Doc under users/{uid}. Keeping transaction operations in `internal/adapters/syncstore` and injecting the fenced callbacks avoids importing a database client or a queue into the API.
* Conversation identity and playback metadata come from conversations/{id} (database/conversations.py:2493-2511). Device identity is the normalized platform and eight hexadecimal characters (utils/client_device.py:65-74). The server window permits 30 minutes on each side (utils/sync/provenance.py:9-35). A Redis SET NX binds the sorted claim fingerprint for six hours. The HMAC manifest lasts 900 seconds (utils/sync/capture_manifest.py:30-125). Invalid signatures lose fresh trust. Valid signatures with changed bytes get 422.
* A capture end only updates an existing owner-bound recording_sessions/{id}. A repeated decision can only reduce pending WALs. It retains the first observed time (database/capture_end.py:46-85, utils/sync/capture_end.py:204-244). An unbound phone should resend.
* The account shares 40 polls per 20 seconds across replicas. Redis failure opens the poll gate. A manifest claim failure closes admission (utils/sync/poll_limit.py:8-39, routers/sync.py:362-374). Wait results naming jobs recheck the deletion marker with a three-second deadline (routers/sync.py:1934-1949). Wait must subscribe before checking cached completion notes and finish within 20 seconds (routers/sync.py:1989-2025). ReceiptWaiter is that wait, separate from SyncProcessor; internal/adapters/syncreceipts implements it on Redis and returns at once when the instance drains.
* Wire models are in models/sync_job_status.py:28-110 and models/sync_audio.py:6-41. Polling excludes absent result fields. Playback retains nulls. A legacy audio ID selects the canonical file. Ranges are inclusive on the wire, including open and suffix forms (utils/sync/playback.py:75-118,572-687).

## GCS custody and workerd handoff

The owner and sorted basename plus SHA256 pairs form the content HMAC (utils/sync/content_id.py:17-47). Order does not change the identity. A changed basename does. The dark job key is bp_ followed by that digest. The private sync_http_jobs collection stores the lease and then an admission receipt, never WAL bytes. The worker owns ongoing status. Never use Redis to prove acceptance.

1. SyncProcessor.Preflight resolves restrictions, checkpoint ownership, capacity, locks and outstanding waits without consuming audio. The request supplies the frozen receipt time, canonical files, device, session, trimmed offsets, target and allowlisted upload headers. Effects must check call.Err and account state. Never retain the call, secrets or request buffers.
2. BlobStager.Recover reconstructs an exact sparse upload after checking owner access before and after reads (utils/capture/shared_receipt_http.py:37-85, utils/capture/shared_receipts.py:20-36). The handler verifies the digest. Only a typed 409 miss asks for a full-wire retry.
3. BlobStager.Stage must create conditionally in a private owner/job namespace, or verify the existing object's length and hash. It returns an immutable key and positive generation. No URLs enter a job. The Python temporal-object and chunk operations are in utils/other/storage.py:651-715,728-760,795-835.
4. SyncProcessor.Admit must durably accept the entire batch once by owner and JobID before returning the start projection (utils/batch_pipeline/intake_support.py:21-28). workerd must resolve the session and conversation under the owner fence, apply locks and repair policy, admit decode and downstream work, then project progress via Lookup. Release is an owner-scoped open hint. Decode, transcoding, STT, summaries, GCS and task execution remain behind ports. The adapter must enforce Cloud Tasks audience and invoker policies separately for merge and sync.
5. After acceptance workerd owns cleanup of the exact generations once durable successors exist. Unclaimed objects need lifecycle reconciliation against the durable job before deletion. Never delete on a timeout or release client custody on a failed commit. No live adapter, lifecycle rule, deployment or migration is included.

## Crash and race table

| Event | Durable evidence | Retry |
|---|---|---|
| Refusal before lease | No job or object | Correct the request or keep local audio |
| Simultaneous uploads | One transaction wins the absent-document comparison | Active claim returns 409 with a ten-second hint |
| Crash during staging | Five-minute lease, possibly a prefix of immutable objects | Reclaim expired token and verify generations |
| Worker accepted, final write lost | Worker has the deterministic key | Idempotent Admit recovers its receipt |
| Stale claimant finishes | Token has changed | Conditional write fails, no 202 |
| Response lost after commit | Accepted receipt | Replay without another stage or admission |
| Deletion during upload or wait | Marker checked in each transaction and after wait | Refuse disclosure, reconcile staged objects under worker ownership |

## Parity traps and dark boundaries

* Empty clips through four bytes disappear before naming and age tests. Empty repair gets 409. A trailing collision sequence moves ahead of the clock-run token unless this merges names (utils/sync/empty_upload.py:11-44, utils/sync/upload_names.py:12-35). Do not use multipart.Part.FileName because it strips path prefixes. Reject both separators, repeated names and non-lowercase .bin (utils/sync/upload_staging.py:56-96).
* Parse the last underscore component. Only values strictly greater than 10,000,000,000 are milliseconds (utils/request_validation.py:100-143). Positive pre-2024 clocks retain identity with receipt placement. The default future tolerance is 600 seconds. Clamp a complete session interval to the newest start plus 60 seconds and subtract one skew offset (routers/sync.py:1233-1264, utils/sync/capture_clock.py:33-60,93-121,139-150).
* Legacy fresh promotion is disabled (utils/sync/legacy_dark.py:151-160). Unproven or historical batches get the codec-aware limits of utils/sync/input_limits.py:18-29,55-110,128-139. A torn tail stops frame accounting. A decoder-proven refusal is distinct from a capacity failure (utils/batch_pipeline/intake.py:543-558).
* Python declares 200 MiB per part (utils/multipart.py:27,114-126,157-167). The buffered apix shell also requires a finite aggregate limit. This unit uses 200 MiB plus 64 KiB for multipart and 1 MiB for JSON. Larger aggregate bodies can hit the shell's 413 first. The dark ledger is separate from production stage-specific ledgers. Existing jobs, retained-source overrides, cohort policy, custody leases and worker-specific task outcomes need real adapters before any cutover. This unit targets default clock switches. It has no production traffic or cross-runtime parity certification.
