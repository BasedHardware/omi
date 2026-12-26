# Slice 1a integration reads

`Bind` supplies typed handlers to `internal/api/integrations`. The shell checks
the account-deletion marker. Owner queries run with a Firestore
fence. Shared views and entitlement reads come through owner ports.

| Contract | Test |
| --- | --- |
| Connection responses, calendar reads, X ordering, messaging seats and import ownership | `TestSlice1aHTTPParity` |
| Deletion rejection, fail-closed authority, Firestore read counts and zero writes | `TestSlice1aHTTPParity` |
| Transaction-local channel switch and subscription reads | `TestMessagingSharedReads` |

## Import jobs

`TestImportReadsPython` in cmd/apidreplay checks list limits, activity, legacy
status handling, job detail and cancellation settlement. Both GET routes can write. They
check pending and processing jobs against the newest lease, heartbeat,
start or creation time. A job older than 30 minutes gets a second check
under the owner fence, then a four-field update. Each candidate adds one
marker read and one job read. TestReapRechecksWorkerState covers a worker
renewal between the initial read and the transaction.

Jobs with a staged upload remain with the Python reaper, which coordinates
storage write and background erase gates and checks object holds and
generation. Keep these routes on Python until that path is available.

## Messaging

Replay messaging-links, messaging-settings and messaging-proofs with
`go test -race ./cmd/apidreplay -run TestMessaging` under the store wrappers.
The recorder fixes only the proof entropy. Owner substitution in replay
includes the hash of the JSON array used as a line reservation key.

The switch, rollout and subscription reads share a transaction on list.
A proof rechecks admission and then commits placement before the proof
and its owner mirror. A full channel persists a 30-day waitlist entry
before returning 409. This needs the existing messaging policy and link
targets plus grants on capacity, placements, waitlists and proofs.

Leave unlink on Python until fenced recursive deletion is available
for both chat sessions and identities. Keep webhooks there with their
provider authentication and durable gateway workers.

`TestIntegrationState` replays the Python documents and responses for create,
merge, disconnect, deletion refusal and device sync using the Firestore emulator.
