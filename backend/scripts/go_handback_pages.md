# Start one verified, paged handback for #29267

This [paged import](../docs/listen_pusher_pipeline/changes/2026-12-23-go-paged-handback.md)
is a one-time extension of the [single-page procedure](go_handback_start.md).
The existing command still rejects more than 100 receipts. Its source hash
changed. Old pinned launchers must keep their matching image or stop.

## Preconditions

Use a trusted private parent running in the approved production Sync runtime
with its existing identity. Check the exact immutable image digest, script
hashes and deployed revision through the release controller first. Supply
that revision from the controller, never by copying the local environment.
The child checks the service, revision, metadata service account, project,
database and workerd binding. Those checks alone cannot authenticate an
image or an approved cohort. If any precondition is missing, stop.

Use one process with Python 3.11. Disable retries, overlapping operators,
core dumps, tracing, profilers and SDK logging. Suppress exceptions with
identifiers and all child stderr. Keep SQL, IDs, handles and evidence in
memory. Do not start a web handler, alter the ramp, copy credentials into
Sync or use a developer identity. There is no serving caller or job in this
change. No media, transcript or filename is needed.

## Private inputs

Use the already approved incident screen in the parent. Keep both frozen
owner maps in memory, keyed by the original UID, with the Firestore pin
observed at the incident snapshot. Verify unique membership, the owner
document key and observed epoch. Do not reconstruct IDs from aggregates.
The parent checks for 30 new and 207 previous owners, disjoint, and keeps
only an external to_go pin without a cursor. Consent, account, generation,
ramp and live pin checks are repeated inside Sync.

The operator supplies a fresh, dedicated psycopg connection to the verified
active workerd primary, never a pool or replica. Set autocommit and read_only
to true. Use existing approved access, with no connection details in child
arguments, files or environment. The parent consumes and closes the session.
It takes the same session advisory lock for every invocation. This excludes
other instances using this protocol. A lost session or ambiguous reply
requires investigation before any further operator action.

## One writer across Python and Go

Before the first apply, confirm all Python and Go handback writers run this
guard and older revisions have drained. Stop if that cannot be verified.
During rollback, stop the operator first and retain the guard until the
last leased owner has resumed or completed.

Parking writes the owner's `go_batch_handback_lease` with the exact epoch,
a random run token and `until` set to the Firestore read time plus 15 minutes.
The private child has a 10-minute timeout. There is no renewal. Only this
operator can advance that cursor or restore Python during the lease.
Both implementations check the same server clock before sealing and inside
every page and release transaction. Other uploads remain retryable.

A successful release removes the lease atomically. After an interruption,
the next ordinary handback at or after expiry can resume at the committed
cursor under the existing seal, privacy and receipt checks. Its first page
or terminal release removes the expired lease. Expiry alone never reopens
Python. Stale tokens, malformed leases and wrong epochs fail closed.
Do not remove a lease by hand or force a restart from the first page.

## One owner at a time

Call `scripts.go_handback_screen.start_one(conn, revision, groups, uid)`
inside the trusted parent. Use only an approved new-group canary at first.
Require `eligible`. This reads metadata without calling SealEpoch or writing
pins or receipts. For apply, pass the same immutable selection with a fresh
connection and the keyword `claim`. The caller must provide a durable,
single-use approval callback. It consumes the exact (UID, epoch) and
completed canary pair, if any, before the first possible write. Return
literal true only on the first authorized attempt. Refuse any repeated
canary or prior uncertain outcome. No approval callback means dry run.

The parent reads a complete ordered receipt set from a repeatable-read,
read-only snapshot. It rejects pending or reserved chunks (including holds),
unflushed or unsummarized sessions, deletion, privacy refusal, uncommitted
receipts and more than 4,096 committed receipts. This intentionally rejects
some retained summaries tolerated by workerd. Each private pipe frame
contains the approved Sync revision and the single-page request format
with the entire set, limited to 1 MiB. Never assemble a frame manually.

The child parks the exact Go epoch once. It compares each workerd page
with the next 100 expected entries or the exact shorter tail. Every cursor
and page commit is checked and read back before continuing. An initial SQL
proof expires after 120 seconds. After the first page and when a page
finishes at least 45 seconds after the last proof, Sync requests a fresh
snapshot with the exact seal, identical receipt set and all blockers still
clear. Release requires another fresh snapshot after a drained empty page,
plus a full ledger check in the final transaction. SQL and Firestore do not
form a single transaction.

Require `complete`. The parent takes another SQL snapshot and starts a
separate read-only child to verify every handle, epoch and cancellation,
Python at the next epoch, and absence of external marker and cursor. Check
actual canary replay and absence of new errors and custody conflicts.
Only then repeat the dry and apply steps serially for individual approved
members of either group with `canary_uid` set to that completed owner.
The canary is checked again before each target.

Stop on any exception, timing failure, ambiguity or unexpected status.
Writes may have committed. Re-screen both stores, including the entire
imported prefix, before deciding how to proceed. Never reset a cursor,
force an epoch, release a hold or repeat an uncertain call. Remove this
operator when the incident closes.
