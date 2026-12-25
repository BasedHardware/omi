package finalization

import (
	"context"
	"encoding/json"
	"errors"
	"regexp"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/finalization/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// BatchWake is an existing session outbox delivery, never an ordinary sync
// intent. Its SQL reference contains no transcript, provider input or output.
type BatchWake struct {
	Session  string `json:"session"`
	Revision int64  `json:"session_revision"`
	Token    string `json:"wake"`
	Version  int64  `json:"version"`
}

// BatchSummaryKind identifies the session producer, separate from sync admission.
const BatchSummaryKind = "batch_session_summary"

// BatchNotDueError yields an early, unreserved SQL delivery without
// consuming its attempt budget or generating another Cloud Task.
type BatchNotDueError struct{ Delay time.Duration }

func (*BatchNotDueError) Error() string { return "batch summary not due" }

const causeBatchNotDue queue.Cause = "batch_not_due"

// BatchDeclaration describes the single managed turn.
func BatchDeclaration() queue.Kind {
	return queue.Kind{Name: BatchSummaryKind, PaidProcessing: true, Formats: []int{1}, Steps: []string{StepNotes}, Causes: []queue.Cause{CauseInvalid, CauseStale, CauseStore, causeBatchNotDue}}
}

// Job binds one SQL delivery to a specific outbox generation.
func (w BatchWake) Job(ref Ref) (queue.NewJob, error) {
	if ref.ID == "" || ref.Owner == "" || w.Session == "" || w.Revision <= 0 || len(w.Token) != 32 || w.Version <= 0 {
		return queue.NewJob{}, ErrInvalid
	}
	meta, err := json.Marshal(w)
	if err != nil {
		return queue.NewJob{}, err
	}
	key := queue.OperationID(JobID(ref, w.Version), "batch-session:"+JobID(ref, w.Revision)+":"+w.Session+":"+w.Token)
	return queue.NewJob{Key: key, Tenant: ref.Owner, Subject: ref.ID, Kind: BatchSummaryKind, Format: 1, Meta: meta, Step: StepNotes}, nil
}

// BatchDelivery owns the independent outbox lease and the atomic notes,
// effects and receipt commit. SQL retries never take ordinary sync ownership.
type BatchDelivery interface {
	DeliverBatchSummary(context.Context, queue.Guarded, Claim, BatchWake, time.Time) error
}

// BatchHandler executes session work under a live SQL guard.
type BatchHandler struct{ Delivery BatchDelivery }

// Work validates the job binding before opening a paid turn.
func (h BatchHandler) Work(ctx context.Context, run *queue.Run) queue.Outcome {
	job := run.Job()
	var wake BatchWake
	ref := Ref{Owner: job.Tenant, ID: job.Subject}
	if json.Unmarshal(job.Meta, &wake) != nil {
		return queue.Fail(CauseInvalid)
	}
	expected, err := wake.Job(ref)
	if err != nil || job.Key != expected.Key || job.Kind != BatchSummaryKind || job.Format != 1 || job.Gated || job.Step != StepNotes {
		return queue.Fail(CauseInvalid)
	}
	claim := Claim{Epoch: job.Token, Intent: Intent{Ref: ref, JobID: job.Key, Revision: wake.Version, Trigger: rules.SyncUpdate}}
	err = run.Guard(ctx, func(ctx context.Context, g queue.Guarded) error {
		return h.Delivery.DeliverBatchSummary(ctx, g, claim, wake, job.CreatedAt)
	})
	if early, ok := errors.AsType[*BatchNotDueError](err); ok {
		return queue.Yield(causeBatchNotDue, early.Delay)
	}
	switch {
	case err == nil:
		return queue.Done()
	case errors.Is(err, ErrSourceChanged):
		// A same-version paid reservation blocks Python. Preserve a redrive
		// path if the source or privacy fence no longer permits publication.
		return queue.Fail(CauseStale)
	case errors.Is(err, ErrStale):
		return queue.Fence(CauseStale)
	case errors.Is(err, ErrInvalid):
		return queue.Fail(CauseInvalid)
	default:
		return queue.Retry(CauseStore, 0)
	}
}

// Exhausted parks ambiguous paid work for a keyed SQL redrive. Python may
// handle newer versions but must not independently repeat this paid turn.
func (BatchHandler) Exhausted(context.Context, *queue.Reconcile) queue.Resolution {
	return queue.Park()
}

// BatchRequest accepts only the serving legacy one-shot profile.
func BatchRequest(plan NotesPlan, platform string) (CompletionRequest, string, error) {
	if plan.Minimum != nil || plan.RichSections || plan.InlineFanout || !plan.OpenLoopsEnabled {
		return CompletionRequest{}, "", ErrInvalid
	}
	req, hash, _, err := servingNotesRequest(plan, platform)
	return req, hash, err
}

// Match utils.summary_quality.content_units, including CJK word boundaries.
var batchUnits = regexp.MustCompile(`[\x{3040}-\x{30ff}\x{3400}-\x{9fff}]|[\pL\pN]+`)

// BatchTitle uses the current transcript and the stored title on the claimed revision.
func BatchTitle(transcript []json.RawMessage, structured map[string]any, previous int64) (*SyncSourceProjection, error) {
	prior, ok := structured["title"].(string)
	if !ok && structured["title"] != nil {
		return nil, ErrInvalid
	}
	if structured["title_provenance"] == "server_minimum" {
		prior = ""
	}
	evidence := &SyncTitleEvidence{Prior: prior, ValidPrior: validSyncTitle(prior), PreviousUnits: float64(previous)}
	projection := &SyncSourceProjection{TitleEvidence: evidence}
	for _, raw := range transcript {
		var segment struct {
			Text string `json:"text"`
		}
		if json.Unmarshal(raw, &segment) != nil {
			return nil, ErrInvalid
		}
		projection.ContentUnits += int64(len(batchUnits.FindAllIndex([]byte(segment.Text), -1)))
	}
	return projection, nil
}

// BatchNotes shares the serving parser, citation cleanup and action validator
// with ordinary sync, without creating an ordinary finalization job.
func BatchNotes(ctx context.Context, g queue.Guarded, claim Claim, row Conversation, prompt NotesPrompt, text string) (Notes, string, error) {
	notes, _, err := parseNotes(text, sectionKindLegacy)
	if err != nil {
		return Notes{}, "", err
	}
	notes.keepEvidenceFrom(row.Transcript)
	validator, ok := prompt.(notesActionValidator)
	if !ok {
		return Notes{}, "", ErrInvalid
	}
	var payload struct {
		Actions []json.RawMessage `json:"action_items"`
	}
	if json.Unmarshal([]byte(text), &payload) != nil || len(payload.Actions) > 64 {
		return Notes{}, "", ErrInvalid
	}
	actions, err := validator.ValidateActions(ctx, g, claim, row, payload.Actions)
	if err != nil {
		return Notes{}, "", err
	}
	notes.ActionItems = &actions
	notes.OpenLoops = parseSyncOpenLoops(text)
	if row.SourceProjection != nil {
		stabilizeSyncTitle(&notes, row.SourceProjection)
	}
	hash, err := canonicalNotes(notes)
	return notes, hash, err
}
