# Shared live producer fencing and Home receipts

The [native replay](../../../../backend-go/internal/adapters/listenlive/README.md)
and Python live writer use the same recording-session token. A replacement
must present its pinned predecessor in the claim transaction. A stale
producer cannot renew or flush, even after the recovery lease expires.
Python checks the conversation marker before reading a session, so
unmarked rows add no reads. Marked flushes add one read per attempt.

Only emulator fixtures enroll rows. Before any production enrollment,
verify all older binaries and sockets have drained. They cannot see the
fence. To roll back, keep enrolled recordings on fence-aware writers until
they finish. Do not remove the marker or route them to old binaries.

Home-invalidating writes merge the episode link and Home control fields
atomically with the conversation. Additive changes skip both receipts.
Neither path reads Home documents or changes the Redis lifecycle epoch.
No admission, authentication, WAL custody or provider routing changed.
