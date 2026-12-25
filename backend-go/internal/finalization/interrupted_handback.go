package finalization

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"math"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// NotesReceipt locates the committed v2 result using the snapshot submitted by Go.
type NotesReceipt struct {
	JobID         string
	OperationID   string
	InputRevision int64
}

// NotesV2OperationID is shared with Python. The fingerprint of the POST body
// remains a separate gateway check.
func NotesV2OperationID(jobID string, inputRevision int64) string {
	sum := sha256.Sum256(fmt.Appendf(nil, "omi:finalization:notes:v2\x00%s\x00%d", jobID, inputRevision))
	sum[6] = sum[6]&0x0f | 0x40
	sum[8] = sum[8]&0x3f | 0x80
	return fmt.Sprintf("%x-%x-%x-%x-%x", sum[:4], sum[4:6], sum[6:8], sum[8:10], sum[10:16])
}

// CommittedNotesLookup is a read-only gateway call in the tenant's backend
// scope. It succeeds only for an acknowledged, decodable committed v2 result.
type CommittedNotesLookup func(context.Context, queue.Admitting, NotesReceipt) error

// ValidateNotesReceipt rejects a committed gateway result that cannot supply notes.
func ValidateNotesReceipt(text string) error {
	_, _, err := parseNotes(text, sectionKindRich)
	return err
}

// InterruptedNotesHandback transfers custody after rechecking the settled receipt.
type InterruptedNotesHandback interface {
	TransferInterruptedNotes(context.Context, queue.Admitting, Intent, int64, NotesReceipt, CommittedNotesLookup) error
}

// HandbackInterruptedSync adopts a settled paid completion even though Go
// stopped before writing its notes. The subject lock serializes operator
// redrive, and the Firestore transfer fences old Go writes. A positive receipt
// is required so a formerly in-flight POST still meets the gateway claim.
func (s *Service) HandbackInterruptedSync(ctx context.Context, ref Ref, revision, ownerEpoch, queueEpoch int64) error {
	if s.InterruptedHandback == nil || s.ConfirmNotesReceipt == nil || ref.Owner == "" || ref.ID == "" ||
		revision <= 0 || ownerEpoch <= 0 || ownerEpoch == math.MaxInt64 || queueEpoch <= 0 {
		return ErrInvalid
	}
	return s.Queue.Tenant(ctx, ref.Owner, func(scope *queue.Scope) error {
		return scope.Subject(ctx, Kind, ref.ID, func() error {
			job, err := scope.Get(ctx, JobID(ref, revision))
			if errors.Is(err, queue.ErrAbsent) {
				return ErrStale
			}
			if err != nil {
				return err
			}
			intent, err := readIntent(job)
			if err != nil || job.Kind != Kind || intent.Ref != ref || intent.Revision != revision || intent.OwnerEpoch != ownerEpoch {
				return ErrStale
			}
			if job.State != queue.StateParked || job.Outcome == nil || *job.Outcome != queue.TerminalFailure ||
				job.Token != queueEpoch || job.Step != StepNotes {
				return queue.ErrState
			}
			var op notesOperation
			if json.Unmarshal(job.Checkpoint, &op) != nil || op.Protocol != 2 || op.Step == "" ||
				op.SyncRevision <= 0 || op.InputHash == "" || op.ID != NotesV2OperationID(intent.JobID, op.SyncRevision) {
				return queue.ErrState
			}
			receipt := NotesReceipt{JobID: intent.JobID, OperationID: op.ID, InputRevision: op.SyncRevision}
			return s.InterruptedHandback.TransferInterruptedNotes(ctx, scope.Admitting(), intent, queueEpoch, receipt, s.ConfirmNotesReceipt)
		})
	})
}
