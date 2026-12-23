# Start one external Go handback for #29267

Use the trusted production Sync runtime and authorization described in
[Continue a parked handback](go_handback_continue.md). Keep the external ramp
locked by `lead`. Any percent works. Use the ramp revision read live from
`rollout_cohorts/_ramp`; the request carries it and the script refuses a mismatch. Only the incident operator
may select a canary. Keep the protected Step 0 owner and all other traffic
out of scope. Disable retries. No job, HTTP route or additional credential
is needed.

The trusted parent screens one **external** `to_go` owner with no cursor,
selected from the approved incident group at its observed epoch. It must
verify unique membership in the group, the original UID and Firestore owner
key and a single read-only SQL snapshot on the active workerd database.
The pipe is a trust boundary. The child cannot authenticate a SQL snapshot
or determine group membership from a UID. Never construct input by hand.

Send each frame as one JSON line with a final LF, at most 32 KiB, over an anonymous stdin pipe.
Keep all input in memory. Disable tracing, shell interpolation, payload
logs, temporary files and subprocess stderr collection.

- The top level is `[revision, uid, epoch, proof, page]`, where `revision` is the live ramp revision.
- `proof` contains `owner_key=privacy_owner_key(uid)`, `epoch`, `at` (ISO
  timestamp with offset from the SQL transaction), `stage="needs_park"`,
  `sql_clear=true`, `refused=false`, `erased=false` and `sealed_through`
  (null for no seal, otherwise a positive integer at most the current epoch).
- `proof` also includes integer counts. Require zero `chunks` (all pending
  and reserved, including held), `publish` (unflushed), `summary`
  (unsummarized), `purges` (unfinished) and `uncommitted` receipts. Include
  the exact `committed` and `cancelled` counts for this epoch.
- `page` contains **all** committed external receipts for this UID and
  epoch, including cancellations, ordered by content ID. Each entry is
  `[content_id, handle, cancelled]` with a boolean last field. Reject
  more than 100 receipts. A missing ledger entry is expected before the
  first copy. An existing entry must match engine, epoch, handle and status.

From `backend/`, run `python -m scripts.go_handback_start`. Send the first
line and require exit zero and `outcome=eligible`. This dry run checks
eligibility without calling workerd. On explicit approval start a new
process with `--apply-canary`. Send the same line, flush and leave the pipe
open. Allow 60 seconds per input line. Keep the first snapshot under 120
seconds old through the final write.

Wait for `outcome=verify_seal` after the terminal workerd response. The
response echoes the requested epoch. The SQL watermark uses GREATEST, so
only a **new** SQL snapshot can confirm that exact epoch. Re-read SQL for
this same owner and epoch, with the last content ID as cursor if the page
was nonempty. Send a second line with the same format and entire page.
Require a new transaction timestamp after the request, `sealed_through`
equal to the epoch, and `stage="check_ledger"` for a nonempty page or
`stage="no_cursor"` otherwise. Verify all original blockers again. Close
stdin and require `outcome=complete` and exit zero.

Apply calls the existing park helper once and the finish helper at most
twice, with two seconds between calls. Only workerd can seal and attest
drain. Require the exact page, followed by an empty page at its last cursor
(or an initial empty page for zero receipts). Firestore writes recheck the
control, pin, privacy generation and ledger in the write transaction. The
final read must confirm Python at epoch + 1, absent external marker and
cursor, and every original receipt with its cancellation status.

Stop on any other result, including missing output. A call may have
committed, or another retry may have progressed the owner. Re-screen
before taking further action. A parked owner without a cursor cannot use
the continuation command. Never force a pin, alter a receipt, rewind a
cursor or bypass a refusal. Before authorizing another canary, verify
terminal state and replay and check for new custody conflicts or errors.
