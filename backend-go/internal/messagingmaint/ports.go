package messagingmaint

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// Both methods leave the process, so both take a queue.Guarded: the cleanup reads and
// deletes only inside Run.Guard.

// Candidate is one row a scan returned: where it is and the content-free facts its rule
// needs. It never carries a payload.
type Candidate struct {
	Pass Pass
	// Path is the row's document path relative to the database root.
	Path string
	// At is the time the pass measures: when a proof or waitlist entry expires, when an
	// identity was last heard from, when an inbox row was completed. Zero when missing.
	At time.Time
	// Owner is the account a proof was minted for; the service fills it for a waitlist
	// entry from its path. Empty for the passes whose rows belong to no account.
	Owner string
	// Active and Linked are the truthiness of an identity's stored active and uid fields.
	Active, Linked bool
	// Status is an inbox row's stored status.
	Status string
}

// Cursor is the position after a row in a pass's order: its time, then its path. The zero
// value is the start. A time with no path is the position before every row of that time.
type Cursor struct {
	At   time.Time
	Path string
}

// Query asks for one page of a pass.
type Query struct {
	Pass  Pass
	Cut   Cut
	After Cursor
	// Limit is the largest page to return, at most rules.MaxPage.
	Limit int
}

// Store is the messaging collections, as far as the cleanup needs them.
//
// What an adapter must guarantee:
//   - Candidates returns rows oldest first by the pass's time, then by path, starting after
//     the cursor, and only rows the pass's stored filter matches at Cut.
//   - Remove deletes one candidate and says what happened. Whatever can change between the
//     scan and the delete is checked again in the same atomic step as the delete: an
//     identity is re-read and its subtree removed only while its mark is still set; a write
//     for an account is refused by the store itself while that account is being deleted,
//     and reported as KeptOwnerDeleting, not as an error.
//   - Remove is safe to repeat and safe to interrupt: a second call finishes what the
//     first left.
//   - Errors are queue.Classified, so the queue knows whether to retry.
type Store interface {
	Candidates(ctx context.Context, g queue.Guarded, q Query) ([]Candidate, error)
	Remove(ctx context.Context, g queue.Guarded, c Candidate, cut Cut) (Disposition, error)
}
