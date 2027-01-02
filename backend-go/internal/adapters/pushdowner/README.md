# pushdowner: a pusher socket's owner in Firestore

Implements pushd's `ownerSource` and the custody writer's `Fence` on
`internal/platform/docstore`. Each standalone check uses one `docstore.FencedRead`: a read-only
transaction that first reads `account_deletions/{uid}`, so an owner being deleted or an
unreadable marker is never read as allowed, and standalone reads take no locks. `WithWriteFence` runs the same checks inside the route mutation’s `docstore.Fenced` transaction. Nothing is cached
between calls: settings are read once per socket, and the fence is read afresh before and
after every object, as Python does with its live-privacy lease off (the default). The tests
need the Firestore emulator (`scripts/with-firestore.sh`).

Reads: `Owner` is 2 document reads per socket (marker, profile). `CheckWrite` is 3 (marker,
legal-hold gate, tombstone) and `CheckCommitted` repeats those 3 per object, so 12 per
custody window. Python's equivalent is about 8 per window before its negative caches.
Compare against the Firestore read budget before ramping.

| Rule | Test |
| --- | --- |
| `private_cloud_sync_enabled` defaults to on when absent and otherwise requires boolean true; `data_protection_level` defaults to `enhanced`, encrypts both `enhanced` and `e2ee`, and anything else (including `null`) stores plaintext, as `archive_capture_bytes` does. | `TestOwnerSettingsMatchPythonDefaults` |
| A deletion marker that forbids access refuses the settings read and both fence checks; a cancelled deletion restores them; an unreadable authority is an error. | `TestOwnerAndWritesFailClosedForADeletingAccount` |
| A tombstoned conversation (`users/{uid}/deleted_conversations/{cid}`) refuses the write, and the post-write check reports it so the writer erases its generation. An unlinked window has no tombstone. | `TestCheckWriteRefusesATombstonedConversationBeforeAndAfterTheWrite` |
| The legal-hold deletion gate follows `_validated_gate` and `_gate_blocks`: a running gate of another kind blocks for 6 h, forever while a remote erasure is in flight, and not past its expiry; a malformed gate fails closed. | `TestCheckWriteHonoursTheLegalHoldGateLikePython` |
