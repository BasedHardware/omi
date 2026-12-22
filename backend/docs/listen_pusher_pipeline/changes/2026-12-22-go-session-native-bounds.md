# Keep out-of-bounds Sync sessions separate from native recordings

During [Sync assignment](../sync-and-recovery.md#sync-overlap-visibility-and-revision-fenced-finalization),
a Go external upload could move a closed recording's finish past the native
audio and block Record admission. Initial target selection now applies the
existing batch containment rule for named and device-matched conversations.
An unmatched session follows the normal standalone path with its full span.

No new flag or reads. Reverting restores overlap-only selection for new
bindings. This does not repair existing rows or route later chunks that
extend an already bound live session. Keep external Go intake off while
that case remains unresolved.

See [the boundary and publication tests](../../../../backend-go/internal/adapters/batchconv/session_bounds_test.go).
