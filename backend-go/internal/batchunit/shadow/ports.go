// Package shadow runs Go's batch decisions beside Python for a small internal cohort and
// records both sides for comparison. It reads Python's batch state, never writes it, makes no
// paid call and writes nothing a user can see. Its only store is the shadow database.
package shadow

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batchunit"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// PythonJob is the read-only view of batch_pipeline_<stage>_jobs/{segment}. It carries no
// transcript and no audio URI.
type PythonJob struct {
	SegmentID, OwnerID, State, Route string
	// CaptureAt and DurationSeconds are Python's stored floats, kept as-is for comparison.
	CaptureAt, DurationSeconds float64
	Attempt, VendorAttempts    int
	// HeldSpeechSeconds is nil when Python did not record it, which is distinct from 0.
	HeldSpeechSeconds *float64
	// ResultDigest is hex sha256(result_uri ‖ outcome), or "" when there is no result.
	ResultDigest string
	Held, Exists bool
	UpdateTime   time.Time
}

// PythonResult is the read-only view of batch_pipeline_<stage>_results/{segment}.
type PythonResult struct {
	SegmentID, PreviousSegmentID, ConversationID string
	LogSequence                                  int64
	LateCapture                                  bool
	CommittedAt                                  float64
	UpdateTime                                   time.Time
	Exists                                       bool
}

// LedgerRow is one users/{uid}/sync_content_ledger row, limited to the fields the shadow needs.
type LedgerRow struct {
	ContentKey            string
	CreatedAt             time.Time
	SegmentIDs            []string
	Namespace, Protocol   string
	UsageCommittedSeconds *float64
	Status                string
}

// LedgerCursor is the position after a row in the ledger's order: its creation time, then its
// content key. Without a key it is the position after every row of that time.
type LedgerCursor struct {
	At         time.Time
	ContentKey string
}

// PythonState reads Python's batch state for one owner. Every method is read-only and
// non-transactional, so it can never abort one of Python's transactions. Every call runs
// inside queue.Store.Tenant for that owner (the queue.Admitting is the proof), so an erase of
// the owner waits for reads in flight and no read starts after it.
type PythonState interface {
	// Ledger returns rows in LedgerCursor order, starting after the cursor.
	Ledger(ctx context.Context, a queue.Admitting, owner string, after LedgerCursor, limit int) ([]LedgerRow, error)
	// Jobs and Results take at most 100 segments, all of a's owner.
	Jobs(ctx context.Context, a queue.Admitting, segments []string) ([]PythonJob, error)
	Results(ctx context.Context, a queue.Admitting, segments []string) ([]PythonResult, error)
	OwnerTail(ctx context.Context, a queue.Admitting, owner string) (tail string, sequence int64, err error)
	Deleting(ctx context.Context, a queue.Admitting, owner string) (bool, error)
}

// AdmissionOutcome is what the shadow did with one ledger row.
type AdmissionOutcome string

// The admission outcomes. The set is closed.
const (
	Admitted        AdmissionOutcome = "admitted"
	Replayed        AdmissionOutcome = "replayed"
	InputIncomplete AdmissionOutcome = "input_incomplete"
	Deleting        AdmissionOutcome = "deleting"
)

// Sink is the shadow database, per owner. It never holds transcript text or a result URI.
// Every call runs inside queue.Store.Tenant for that owner. Age-based purge is not part of
// this port: the binary calls the sink adapter's Purge directly on a timer.
type Sink interface {
	Cursor(ctx context.Context, a queue.Admitting, owner string) (time.Time, error)
	SetCursor(ctx context.Context, a queue.Admitting, owner string, at time.Time) error
	RecordAdmission(ctx context.Context, a queue.Admitting, owner string, row LedgerRow, unit string, outcome AdmissionOutcome) error
	RecordPython(ctx context.Context, a queue.Admitting, owner string, jobs []PythonJob, results []PythonResult) error
	EraseOwner(ctx context.Context, a queue.Admitting, owner string) error
}

// Units is the batch kind the shadow admits into. It is batchunit.Service itself, held as a
// concrete type so admission keeps batchunit's own tenant scope and validation.
type Units = *batchunit.Service

// Key is the shadow's job key for one owner's unit. The prefix keeps shadow jobs apart from
// any other kind in the same queue schema.
func Key(owner, unit string) string { return "bshadow:" + owner + "/" + unit }
