// Package rules decides what the messaging cleanup may delete. Every function is a function
// of values: the caller reads the facts, asks here, and performs the answer.
//
// The Python it replaces is MessagingStore.cleanup (backend/database/messaging.py) and the
// retention check in backend/utils/messaging/maintenance.py. Where the two agree, the
// vectors in internal/adapters/messagingstore/testdata pin Go to Python.
package rules

import (
	"errors"
	"fmt"
	"strconv"
	"strings"
	"time"
)

const (
	// Floor is the fewest days of retention any run may use.
	Floor = 7
	// DefaultDays is the retention when none is configured.
	DefaultDays = 30

	// MaxDays is the largest whole-day interval that fits in time.Duration.
	MaxDays = int((1<<63 - 1) / day)
	day     = 24 * time.Hour
)

// Errors a caller can match with errors.Is.
var (
	// ErrBelowFloor means the configured retention is under Floor days.
	ErrBelowFloor = errors.New("messaging retention must be at least seven days")
	// ErrNotANumber means the configured retention is not a whole number of days.
	ErrNotANumber = errors.New("messaging retention must be a whole number of days")
	// ErrBudget means the batch limits cannot bound a pass.
	ErrBudget = errors.New("messaging cleanup limits are out of range")
)

// Retention is a checked number of retention days. NewRetention is the only way to set
// one, so a cutoff can never be computed from a value below the floor. The zero value is
// DefaultDays.
type Retention struct{ days int }

// NewRetention refuses a retention under Floor days.
func NewRetention(days int) (Retention, error) {
	if days < Floor {
		return Retention{}, fmt.Errorf("%w: %d", ErrBelowFloor, days)
	}
	if days > MaxDays {
		return Retention{}, fmt.Errorf("messaging retention exceeds %d days", MaxDays)
	}
	return Retention{days: days}, nil
}

// ParseRetention reads the configured value. An unset value is DefaultDays; a value that
// is set must be a whole number at or above the floor, so an empty or mistyped setting
// stops the run instead of silently choosing a retention.
func ParseRetention(raw string, set bool) (Retention, error) {
	if !set {
		return Retention{days: DefaultDays}, nil
	}
	days, err := strconv.Atoi(strings.TrimSpace(raw))
	if err != nil {
		return Retention{}, ErrNotANumber
	}
	return NewRetention(days)
}

// Days returns the retention in days.
func (r Retention) Days() int {
	if r.days == 0 {
		return DefaultDays
	}
	return r.days
}

// Cutoff returns the instant at or before which a retained row is old enough to delete.
func (r Retention) Cutoff(now time.Time) time.Time {
	return now.Add(-time.Duration(r.Days()) * day)
}

// Verdict is what to do with one candidate row. The set is closed.
type Verdict string

// The verdicts.
const (
	// Remove means the row is past its time and nothing protects it.
	Remove Verdict = "remove"
	// KeepRecent means the row's time has not come, or it has no usable time.
	KeepRecent Verdict = "keep_recent"
	// KeepActive means the identity is linked and in use.
	KeepActive Verdict = "keep_active"
	// KeepLinked means the identity still names an account.
	KeepLinked Verdict = "keep_linked"
	// KeepRunning means the identity has a running inbox row: evidence of a send whose
	// outcome is not known.
	KeepRunning Verdict = "keep_running"
	// KeepMalformed means the row lacks a field the delete needs.
	KeepMalformed Verdict = "keep_malformed"
	// KeepForeign means the row is in a collection of the same name that this job does
	// not own.
	KeepForeign Verdict = "keep_foreign"
	// Gone means the row no longer exists.
	Gone Verdict = "gone"
)

// Verdicts lists every verdict.
func Verdicts() []Verdict {
	return []Verdict{Remove, KeepRecent, KeepActive, KeepLinked, KeepRunning, KeepMalformed, KeepForeign, Gone}
}

// due reports whether at is set and not after limit. The boundary is inclusive, as in
// Python's "<=" filters.
func due(at, limit time.Time) bool {
	return !at.IsZero() && !at.After(limit)
}

// ProofFacts is what the store knows about one link proof.
type ProofFacts struct {
	// Owner is the account the proof was minted for; empty when the row has none.
	Owner string
	// ExpiresAt is zero when the row has no expiry.
	ExpiresAt time.Time
}

// Proof decides one link proof. A proof is removed once it has expired, whatever the
// retention: an expired proof can no longer be consumed.
func Proof(f ProofFacts, now time.Time) Verdict {
	switch {
	case !due(f.ExpiresAt, now):
		return KeepRecent
	case f.Owner == "":
		return KeepMalformed
	default:
		return Remove
	}
}

// IdentityFacts is what the store knows about one channel identity, read in the
// transaction that would mark it.
type IdentityFacts struct {
	Exists bool
	// Active and Linked are the truthiness of the stored active and uid fields.
	Active, Linked bool
	// LastInboundAt is zero when the field is missing or not a time.
	LastInboundAt time.Time
	// Running is true when any inbox row of the identity has status running.
	Running bool
}

// Identity decides whether an unknown sender's identity and its subtree may be purged.
// Only an identity that is inactive, names no account, has been silent since the cutoff
// and has no running inbox row is removed.
func Identity(f IdentityFacts, cutoff time.Time) Verdict {
	switch {
	case !f.Exists:
		return Gone
	case f.Active:
		return KeepActive
	case f.Linked:
		return KeepLinked
	case !due(f.LastInboundAt, cutoff):
		return KeepRecent
	case f.Running:
		return KeepRunning
	default:
		return Remove
	}
}

// StatusDone is the stored status of a completed inbox row.
const StatusDone = "done"

// StatusRunning protects delivery evidence from an identity purge.
const StatusRunning = "running"

// InboxFacts is what the store knows about one inbox row found by the collection-group
// query.
type InboxFacts struct {
	// Path is the row's document path relative to the database root.
	Path   string
	Status string
	// DoneAt is zero when the field is missing or not a time.
	DoneAt time.Time
}

// identityRoot is the collection whose inbox rows this job owns.
const identityRoot = "channel_identities/"

// Inbox decides one completed inbox row. Rows of any other collection named inbox are
// never touched.
func Inbox(f InboxFacts, cutoff time.Time) Verdict {
	switch {
	case !strings.HasPrefix(f.Path, identityRoot):
		return KeepForeign
	case f.Status != StatusDone || !due(f.DoneAt, cutoff):
		return KeepRecent
	default:
		return Remove
	}
}

// WaitlistFacts is what the store knows about one waitlist entry.
type WaitlistFacts struct {
	// Path is the entry's document path relative to the database root.
	Path string
	// ExpiresAt is zero when the entry has no expiry.
	ExpiresAt time.Time
}

// Waitlist decides one waitlist entry and names its owner. An entry is removed once it
// has expired. An entry that is not at users/{owner}/channel_waitlist/{channel} has no
// owner to fence the delete on, and is kept.
func Waitlist(f WaitlistFacts, now time.Time) (Verdict, string) {
	owner, ok := waitlistOwner(f.Path)
	switch {
	case !ok:
		return KeepForeign, ""
	case !due(f.ExpiresAt, now):
		return KeepRecent, ""
	default:
		return Remove, owner
	}
}

func waitlistOwner(path string) (string, bool) {
	parts := strings.Split(path, "/")
	if len(parts) != 4 || parts[0] != "users" || parts[1] == "" || parts[2] != "channel_waitlist" || parts[3] == "" {
		return "", false
	}
	return parts[1], true
}

// MaxPage is the largest page one scan may ask the store for.
const MaxPage = 500

// Budget bounds one pass. Limit is how many rows it may remove; Examine is how many it may
// look at, so rows that are kept cannot hold a pass on the same first page forever.
type Budget struct{ limit, examine int }

// NewBudget checks the limits. Examine must be at least Limit.
func NewBudget(limit, examine int) (Budget, error) {
	if limit < 1 || limit > MaxPage || examine < limit {
		return Budget{}, fmt.Errorf("%w: limit %d, examine %d", ErrBudget, limit, examine)
	}
	return Budget{limit: limit, examine: examine}, nil
}

// Limit returns the removals allowed per pass.
func (b Budget) Limit() int { return b.limit }

// Examine returns the rows a pass may look at.
func (b Budget) Examine() int { return b.examine }

// Next returns the size of the next page to read, given what the pass has done so far.
// Zero means stop. A page is never larger than what may still be removed, so a pass that
// keeps nothing reads exactly as many rows as it removes.
func (b Budget) Next(removed, examined int) int {
	return max(0, min(b.limit-removed, b.examine-examined, MaxPage))
}
