# Result upload reservation retirement

Python batch result uploads can retire their staging reservation in the same Firestore transaction that attaches the result to the job. New uploads record a unique reservation ID in Firestore and GCS metadata. The uploader binds the GCS generation to that receipt after upload. Attachment verifies the exact generation, and the receipt retains the original late-erasure deadline. An unattached upload remains eligible for reaping.

## Release

The Omi flag `batch_result_attach_retirement` ships off. Keep it off until every affected uploader and attachment writer is serving the new build. Before activation, price the gross rate including unattached uploads, Firestore retries and application redeliveries. Each new bind and attachment attempt adds one point read. Each successful phase adds at most one write. At 1.9M results/day the two first attempts cost about $4.56/day. At five attach attempts per result, the estimate rises to 11.4M reads/day and $6.84/day before redeliveries. Activation above 10M added reads/day requires Margin approval.

Use `omi_batch_pipeline_result_reservation_reads_total` by stage to count bind and attachment receipt reads, including Firestore retries. Use `omi_batch_pipeline_result_reservation_outcomes_total` for bind outcomes, `omi_batch_pipeline_result_attach_outcomes_total` for attachment outcomes, and `omi_batch_pipeline_result_upload_to_attach_seconds` for the elapsed time on uploads attached in the same process. For remote or recovered results, compare `omi_batch_pipeline_result_attach_seconds` for the transaction itself.

Deactivate the flag if the attach or bind failure/refusal rate rises by 0.5 percentage points or p95 rises by the greater of 50 ms or 25% relative to the preceding hour on the same build with the flag off. Evaluate two consecutive five-minute windows with at least 1,000 attempts each. Exclude expected stale-token and replay outcomes from failure counts. A confirmed wrong-generation attachment triggers immediate rollback. Verify the legacy path resumes within two minutes after deactivation. Revert the release if the inactive rule fails to take effect.

After SCA-7909, SCA-8001 and this change are serving and the old backlog has drained, sample the read-only COUNT of `write_pending_until <= now - 3h` hourly for 48 hours. Every sample must stay below 10,000. Track `omi_scan_loop_rows_total{loop="staging_reaper"}` and verify that more than half of reaper pass logs report `complete=true`.
