# Keep out-of-bounds Sync sessions separate from native recordings

During [Sync assignment](../sync-and-recovery.md#sync-overlap-visibility-and-revision-fenced-finalization),
a Go external upload could move a closed recording's finish past the native
audio and block Record admission. Initial target selection now applies the
existing batch containment rule for named and device-matched conversations.
An unmatched session follows the normal standalone path with its full span.

If a recording closes during recognition, the first publication rechecks
the entire session. On overflow it leaves the revision pending and retains
the original purge target. The next worker uses the existing recovery query,
bounded to two matches to reject ambiguity. A single provisional binding
can move to a new placeholder atomically. A retry after a lost response
finds the placeholder. The SQL destination switches under the session
lock after recovery. The admission key stays unchanged so nearby uploads
still find a device session or its deletion marker. A successful flush
is still required for receipt publication.

Keep external Go intake off. This does not repair existing rows or route
growth after a successful publication. Before rollback, drain pending
rebindings. Reverting restores the overlap-only rule and removes the
first-publication check. No new flag or schema migration.

See [the boundary and publication tests](../../../../backend-go/internal/adapters/batchconv/session_bounds_test.go).

[Close, deletion and replay test](../../../../backend-go/cmd/workerd/session_close_test.go).
