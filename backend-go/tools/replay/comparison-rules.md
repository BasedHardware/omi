# Approved ordinary-sync comparison rules

Source: slice B diagnostic report attached to SCA-3887. David approved the rules below on
2026-11-23. Every rule has a positive executable check and a negative test. The diagnostic
keeps values in comparisons and emits only paths, kinds, labels, and bounded failure reasons.
Differences without a matching executable rule remain unlabelled.

## Protected payloads

The comparator decrypts both sides with the synthetic replay fixture key, using the owner ID
as the HKDF salt and the production `user-data-encryption` info string. It parses the resulting
JSON and compares the plaintext structures. A different nonce is allowed; failed authentication,
malformed compression, or different plaintext leaves the row unexplained.

| Field | Check |
| --- | --- |
| `conversation.transcript_segments` | Decrypt both sides and inflate the marked payload. Compare `text`, `start`, `end`, `speaker`, and `is_user`; absent `speaker` uses the model default `SPEAKER_00`. Normalize matching explicit and implicit model defaults, including derived `speaker_id` and `speaker_identity_status`. Compare non-default stored fields from either side. The value-free `$bytes` wrapper is decoded before comparison, and an already-decoded Go segment list is compared as plaintext. |
| `conversation.user_corrections` | Require a true compression marker and storage consistent with each side's protection level; decrypt/inflate both blobs and compare correction lists. |
| `conversation.home_display` | Decrypt both envelopes and compare card content. |

## Profile refresh clocks

Profile `generated_at` and `refreshed_at` differences are
`by_design:replay_clock` only when each side wrote the profile exactly once,
its two stored stamps equal the same stamp in its write evidence, the stamp is
inside that side's capture-to-last-write window, and the remaining profile
payloads are byte-equal after removing only those two stamp fields. Missing or
contradictory write evidence leaves the rows as Go gaps, even if the final
snapshots otherwise match.

## Generated task and vector identity

The first-create `kept-with-effects` fixture may use
`by_design:generated_identity` only when each side has exactly one owner-scoped
task for the extracted commitment and source segment; the task content matches
after excluding its generated document ID and clock fields; each vector ID and
metadata bind to that side's task; and embedding inputs and outputs match. No
other task or vector write may be present in the evidence. Missing or
contradictory evidence stays a Go gap. Negative checks cover multiple tasks,
wrong vector-to-task binding, changed embedding input, and a missing vector.

For the same fixture, each stored notes output digest must match that side's
independently recomputed digest, including when the stored digests agree.

## Post-erasure evidence

A recorded fence or matching erasure receipt can prove that Go's conversation
is absent. Only then does the oracle skip its conversation and admission
bindings. The effects, webhooks, erasure and pre-wipe comparisons still run.

After paired erasure, account-operation receipts under the same privacy owner
digest may have different IDs. Pair each side's unique receipt by account epoch
and purge generation, where a null purge generation identifies the non-purge
operation. The remaining receipt fields must match, and each 90-day expiration
must bind to a write within that side's wipe window. A mismatch or duplicate
stays visible. Post-wipe privacy memo tokens qualify independently of the
pre-wipe token only when both sides rotate to fresh UUIDv4 tokens, retain the
same schema, and leave matching blocked privacy state with evidence of a write.
Go must stay within the paired Python privacy-document budget at both checkpoints.

## Go coordination stamps

The exact fields `go_sync_inline_fanout_epoch`, `go_sync_inline_fanout_revision`,
`go_empty_discard_fanout_epoch`, and `go_sync_empty_discard_home_revision` are classified as
`by_design:go_coordination_stamp` only when present on Go and absent from Python. The exact-name
reader audit across `backend/`, `app/`, `web/`, and `desktop/` found no readers outside the Go-owned
receiver and tests. Similar names do not match this rule.

## Clocks

Each generated or changed timestamp must preserve its field's wire type and fall inside that side's own
`[started_at, finished_at]` replay window. Scheduled post-finish writes may use the stated
five-second grace. TTLs are checked against their write anchor. A field proven unchanged
from the side’s seed snapshot compares literally. Clock allowances require a write on both sides.

| Field | Additional check |
| --- | --- |
| Conversation `updated_at`, `notes_written_at`, `terminal_family_at`, `title_changed_at` | Firestore timestamp; own replay window. |
| Conversation `summary_completed_at` | Numeric Unix seconds; own replay window. |
| `goals/{id}.updated_at` | Firestore timestamp; own replay window. |
| `goals/{id}/goal_history/{day}.recorded_at` | Firestore timestamp; `date` and document day must match the timestamp's UTC day. |
| `llm_usage/{day}.last_updated` | Firestore timestamp; bucket day must match the timestamp's UTC day. |
| `hourly_usage/{day[-HH]}.last_updated` | Firestore timestamp; bucket day must match the timestamp's UTC day (with an optional valid hour suffix) and allow up to five seconds for the scheduled post-finish usage write. |
| `memory_state/apply_control.updated_at` | Firestore timestamp; own replay window. |
| `memory_state/head.updated_at`, `memory_outbox/{id}.available_at`, `memory_commits/{id}.updated_at`, `memory_operations/{id}.created_at` and `.updated_at` | Firestore timestamp; own replay window. |
| `memory_items/{id}.captured_at`, `.updated_at`, `.valid_from` | Firestore timestamp; own replay window. |
| `memory_items/{id}.expires_at` | Exact 48-hour source TTL from that side's own `captured_at`, with zero tolerance, and after the item's write. When both sides satisfy their own TTL, differences in absolute expiry timestamps receive `by_design:replay_clock`. |
| `memory_source_replacements/{id}.committed_at`, `.control_state.updated_at` | Firestore timestamp; own replay window. |
| `conversations/{id}/analytics_markers/{marker}.created_at` | Firestore timestamp; own replay window. |

Malformed, missing, or out-of-window values add `invalid_clock` evidence and cannot justify a
timestamp difference. The five-second allowance applies to scheduled hourly usage writes.

The paired ordinary-sync diagnostic pins only hourly bucket selection to the invocation's UTC day
at 12:30, shared by both sides. Stored write timestamps remain real and are checked against their
own replay windows and UTC bucket day. This keeps operation and difference counts independent of
the wall-clock hour when each side runs.

## Generated IDs and tokens

IDs may differ only after each side binds them to its own write or queue job.

| Field | Check |
| --- | --- |
| Admitted job and fanout IDs | Validate each side's IDs against its own queue job and stored row. Do not compare IDs across engines; ordinary-sync Python has no Go admission. |
| `admitted.own_key` | Compare the BYOK routing flag whenever both sides admitted. |
| `/admitted` presence | Report a missing admission on either side. `ordinary_sync_python_callback_without_admission` applies only when both observations identify the ordinary-sync diagnostic and the Go admission identifies the Go engine. The Python callback runs without admission in that diagnostic. Go still needs its admission and queue proof. |
| `finalization_engine`, `finalization_owner_epoch`, `finalization_revision` | When Go ownership metadata is present (or Go admission occurred), Go's fence must bind to its admitted job, owner epoch, and revision. Python must not carry Go's engine or owner-epoch markers. `finalization_revision` is a shared lifecycle counter written by Python too, so compare its value normally unless a valid Go fence makes a missing Python value an approved generated-field difference. |
| `go_sync_minimum_discarded`, `go_sync_minimum_revision` | Go receipt fields must be present together, use the expected types, and bind to the Go row's sync content revision and discarded outcome. The Python row must not contain them. |
| Home version fields and `home_feed_control.generation` | Compare a nonempty token literally when the observation proves that the same field on the same document retained its pre-run value. New tokens must be UUIDv4, absent from seeded values, unique on that side, and bound to their same-side Home receipt or preparation link. |
| `memory_state/released_memory_changes_v1.token` | Require a fresh UUIDv4 value, absent from seeded values, unique on that side, and stored in the matching owner's state document. |
| Goal event ID and path | Each event ID matches its path, parent goal and latest progress sequence; semantic payloads are compared after removing only the independently checked ID and timestamp. |
| `batch_pipeline_privacy/{sha256(uid)}.memo_token` and `.memo_schema` | Both sides must have distinct, fresh Python-format UUIDv4 hex tokens absent from seeded values, matching memo schema, and generation/account_epoch/purging/blocked/memo_blocked equal to each side's seed and to the other side. Measured Go reads, writes and deletes must each be at most the paired Python count for the same privacy document. |
| `sync_reprocess_outbox/{id}.summary_seen_by` | Platform ruling `01a239da-72b5-779a-8892-c79020bbff04` permits Python's own receipt-owner UUIDv4 against explicit Go null when both receipts are dormant, settled, have cleared dispatch subjects, share an integer row version, and have zero lease expiry. The pre-erasure comparison also requires the receipt to be absent from both final views under the paired erasure checks. |

`invalid_token_binding` rows include a per-slot `failure_reason` such as
`prepared_source_version_mismatch` or `home_dirty_receipt_missing`. The reason contains no token
value and does not label the difference by itself.

The `home_dirty_receipt_missing` reason remains unlabelled. The diagnostic records successful
`home_dirty` writes to the exact receipt document (`true`, `false`, or delete) per case and side;
the final-state difference still needs a lead ruling before it can become a comparison rule.

The ownership-fence, minimum-receipt, and fanout fields are checked from replay observations;
the reader audit found no app, API, or MCP response exposing those fields, and no Python query or
index depends on them. Internal lifecycle reads remain in place for fencing. The finalization job
pointer is the exception: the Go status route exposes it as `job_id`, so its row is a `go_gap`.
The value-free report emits no stored row values.

The paired account-erasure fixture captures the resolver and batch-privacy
witnesses on both sides before the wipe. The departure exception requires an
absent conversation in the view being checked. A verified Python resolver and
a present Go conversation without a resolver result produce a pre-wipe
`missing_in_go` difference. Captured resolver results and speaker envelopes must
pass their own witness checks. Post-erase documents and effects are compared as usual.

## Stock comparison rules for the serving handback

R-20261203-08 requires a pinned 42-case cost replay with no normal-path
overage and a saved M5 stock comparison with zero unexplained differences
before requesting panel or Luna review. Publisher checks run for every bundle.

- **Go-written bookkeeping.** Qualify an exact document field only after a
  reader search on Python main and a passing rollback test for that document
  type. The test must write the Go document, hand it back to Python, and
  compare the Python serving result with its Python-written control. At main
  `9eddb8a95ff270c5a0ce8c9b7a34127ae7772705`, run
  `git grep -n -E 'claim_attempts|attempt_count|lease_epoch|finalization_job_id|go_finalization_custody|CUSTODY_FIELD' <sha> -- backend`.
  Outbox claim decoding and retry increment read `claim_attempts`
  (`database/outbox_firestore.py`). Finalization jobs read attempt counters,
  epochs and job bindings (`database/conversation_finalization_jobs.py`).
  Batch summary debt reads the job binding (`database/batch_summary_debt.py`).
  The serving successor also reads custody through `CUSTODY_FIELD` in
  `models/finalization_owner.py`. Keep these differences visible. Per-phase
  observer counts are Go transaction diagnostics. They provide no evidence
  for suppressing similarly named stored fields. Existing named timestamp
  rules continue to check their own replay windows. A window alone authorizes
  no additional write timestamp.
- **Dormant outbox claim attempts (R-20261203-08).** Both
  `sync_reprocess_outbox` rows must be dormant, have an explicit null owner,
  and have a zero lease. The rule covers only missing or differing
  nonnegative integer `claim_attempts`. The case 040 rollback test exercises
  both captured row shapes, each with and without the counter. Python returns
  STALE on push and no pull claim, with no callback, wake, or row write.
- **Python bookkeeping replaced by Go.** A recorded disposition must cover
  the class and the document type must pass the same rollback guard.
  `summary_processing_owner` participates in Python summary lease and donor
  checks (`database/summary_processing.py` and `database/smart_merge.py`).
  The recorded folded custody disposition depended on verified terminal
  ownership. Keep this field visible pending a rollback guard and an executable
  predicate covering that disposition.
- **Retired Episodes engine.** The deletion in #26698 and #26679 removes
  user `episodes` and
  `episode_segment_receipts` documents, and the legacy attach and membership
  payload in `episode_links`, including the version-only `recorded_timeline`
  fence written by the retired Episode transaction. Apply the projection on each side at final and
  pre-erasure comparison. Preserve Home control, dirty receipts, unknown
  fields, and the live pipeline ledger clocks. Raw capture data still feeds
  erasure and Home evidence checks. For the Home-facing conversation
  `episode_id`, R-20261203-08 permits exclusion when frozen Python has a
  non-null value and the paired Go conversation has an absent or null value.
  On main `9977638e`, `conversation_recorded_time.py` omits this retired
  write, and the Python Home readers only project it. The rollback guard
  `test_rollback_home_read_preserves_feed_item_without_retired_episode_id`
  compares the entire Python Home feed item after reading both source shapes.
  A non-null Go value remains unexplained even when both lanes match.

## R7 custody evidence index

The custody ruling for serving head `81fbdab3efeb813430f48b3b3e6c85875cb5c182`
and frozen Python `b6f42614d538a82016f16ced72c73bc0aef81100` applies to the
152 row IDs in the saved M5 ledger, 76 per run. Each run has 70 rows for
completed folded bindings and their Python owner fields, five Python owner
value differences on BYOK refusals, and one Go unreadable-ciphertext dead
letter. This is historical ruling evidence. Stock scoring requires the class predicate and rollback guard above. [Platform ruling](https://multica.ai/issues/SCA-6041#comment-01a23b09-66a3-7bc8-adbf-846ca3c36c7e) ·
[Row ledger and coverage](https://multica.ai/issues/SCA-6042#comment-01a23afe-1d56-77b4-a9da-b714b25174a8).

The focused Go emulator tests ran on the serving head:

- `TestFoldedSyncLeaseRequiresMatchingGenerationAndBothDeletionGuards` checks
  the epoch, source, tombstone and account-deletion fences.
  [Folded sync tests](../../internal/adapters/finalizationdocs/folded_sync_test.go).
- `TestInterruptedHandbackRequiresCommittedV2Receipt` checks that interrupted
  handback requires a committed receipt and fences the former Go owner.
  [Handback tests](../../internal/adapters/finalizationdocs/handback_test.go).
- `TestCompletedHandbackSealsEpochAndKeepsReceipts` checks that completed
  handback preserves receipts and rejects the former claimant.
  [Handback tests](../../internal/adapters/finalizationdocs/handback_test.go).
- `TestFoldedEmptyDiscardLedgerReconcilesWithoutResurrectingErasedRows` and
  `TestFoldedRichSummaryLedgerReconcilesWithoutResurrectingErasedRows` check
  that reconciliation cannot recreate an erased ledger in either terminal path.
  [Ledger tests](../../internal/adapters/finalizationdocs/noise_ledger_test.go).

The two grace-cancellation emulator witnesses use the same pinned lane heads:

- Go's `TestGraceCancellationReusesTheFoldedBinding` uses an explicit
  `cancelled` marker after pending deletion. The old epoch stays fenced and
  the current binding resumes. [Go witness source and result](https://multica.ai/issues/SCA-6041#comment-01a23b00-7296-7df8-91e5-266c3db202fb).
- Frozen Python's `test_grace_cancellation_requires_a_fresh_outbox_wake` runs
  the grace-restore transaction. The retired wake stays stale and a fresh mark
  can be claimed. [Python witness source and result](https://multica.ai/issues/SCA-6041#comment-01a23b00-7296-7df8-91e5-266c3db202fb).

## Go gap and Python bug

`go_finalization_notes_input_hash` and `go_finalization_notes_output_hash` are `go_gap` on
SCA-3551: Go will write Python's notes keys instead. They are not approved as by design.
The 2026-12-03 Platform ruling approves a Go-only `conversation.finalization_job_id`
when its folded `conversation_v1` custody binds the same job, owner, conversation,
epoch and revision and reports `completed` for ordinary sync. W1's rollback
guard exercises `GET /v1/conversations/{conversation_id}/finalization` with Workerd
unavailable, checking 200 with the binding and 404 after removing or changing it.
Dead letters and other job ID differences stay unexplained.

The unreadable-ciphertext case compares Python's first-summary retries through its durable
enrichment age park with Go's unreadable-ciphertext dead letter. The status difference and
the nine resulting custody and retry evidence rows receive
`python_bug:unreadable_ciphertext_retry_until_age_gate` (SCA-4178) only when both sides retain
the seeded ciphertext, Python records the retry attempts and `age_gate_72h` park, and Go
records the dead letter. Both the status and consequence rows require the comparator’s verified marker. The consequence rows are limited to the finalization status,
reprocess outbox, processing attention item, Go admission evidence, and the Python batch
privacy and operation evidence. Other differences remain visible. R7 compares the sum of the
metered Python attempt and park operations with Go's terminal cost.
Both Firestore meters count a query result only when it contains a document name.
A protobuf default document contributes zero document reads.
The privacy read guard recognizes point and batch-get targets, list collection
IDs, and the source collections of structured and nested aggregation queries.
Aggregation replies contain aggregate values, so they add a query RPC and a privacy
read receipt when applicable without attributing document reads to unknown rows.
Failed Firestore Commit RPCs appear in a separate per-side counter, including
failed attempts followed by a successful retry. This counter is outside the R7 operation total.
Begin and rollback carry only transaction metadata.

The four exact conversation fields `go_sync_inline_fanout_epoch`,
`go_sync_inline_fanout_revision`, `go_empty_discard_fanout_epoch`, and
`go_sync_empty_discard_home_revision` are Go coordination stamps. A missing Python field is
`by_design:go_coordination_stamp` only when the identical field name exists in the Go row.
The Python row is invalid if it copies any of these Go-owned stamps; near-match field names
and mismatched values do not qualify.

The ordinary-sync driver freezes the hourly usage bucket clock at the corpus
date at 12:30 UTC and records the expected bucket in each observation. The
comparator checks the bucket against that clock and the Firestore write
timestamp against the real replay window. Usage fields and operation costs
still compare in full.

The lead-approved pass-3 Go-gap groups from SCA-4012 are stored in
`approved-go-gaps-sca-4012.csv`. The reporter applies those path/field patterns only to current
unlabelled rows. Existing by-design labels retain precedence. A `<document>` pattern covers differences under that document, and a field pattern
covers its nested leaf differences. The report's unexplained gate count is `go_gap + unlabelled`;
`python_bug:<issue>` exception rows are listed separately and excluded from that count.

All other differences keep `label: null` until a lead approves an executable comparison rule or
files a Python-bug issue with file-and-line evidence and a Done check.

### Approved group 9 capture-only comparisons

On the synthetic owner and conversation, compare both stored resolver snapshots to the single observed first-pass resolver exit on each side. The private-cloud flag must be false. A capture exit must refer to a capture resolution and the private-cloud-disabled reason. An empty exit must have absent resolution. Compare all other diagnostic fields and require each stored duration to match its own exit minus entry to within half a millisecond. The replay records the two monotonic clock reads in the resolver itself and rejects absent, duplicate or reversed readings. Only the two resolver elapsed fields can receive `replay_clock`.

For `users/{owner}/conversations/{conversation}/speaker_evidence/current`, require exactly the version-1 envelope and payload fields. Authenticate each envelope using its fixture owner, decode the base64 and bounded complete zlib stream, and compare the plaintext byte for byte. Each plaintext SHA-256 must equal the single digest observed at that side's typed evidence builder. Only the ciphertext payload can receive `encrypted_envelope`. Missing documents, corrupt envelopes and divergent evidence stay open.

Each side must provide its own resolver witness for the scoped capture and empty
resolver results. When either side stored a speaker evidence document, both sides
must provide authenticated builder evidence, including for equal ciphertext.
Unsampled shadow processing can build evidence without storing an envelope.

The conformance driver records the Python resolver with the same observer as the
workerd diagnostic. In the two `jobd` departure fixtures, Go has no final resolver
result after the worker fences a deleted row or erasure removes the owner and queue
records. The oracle requires the corresponding Go departure evidence and retains the
literal conversation difference. Python still needs its witness. A present Go
conversation or an unproved departure still needs a Go witness.

### Assignment index

R-20261203-08 allows a lifecycle-end presence difference for a whole
`users/{owner}/sync_assignment/recent` or UTC-day index document when
the same case's paired post-assignment checkpoint has the exact same
keys and ordered entries on both sides. The document must belong to the
paired owner, have the index document shape, and appear in that checkpoint.
For a proved erasure, the rule applies only to the before-erasure lifecycle
view. Field differences and captures with missing or mismatched checkpoints
remain unexplained. Keep the checkpoint in the private stock input.

## Home ledger completion clocks

Platform's 2026-12-05 ruling covers `home_ready_at` and `episode_done_at` on
`users/{owner}/pipeline_ledger/{capture}`. Both lanes must have written these
numeric clocks within their replay windows. Each completed ledger must preserve
its seeded `end_at`, order capture end before or at Home readiness, completion,
and the terminal write, and expire exactly 26 hours after that write at
Firestore microsecond precision. The same check applies to the paired
pre-erasure snapshot. Other ledger fields still compare independently.
