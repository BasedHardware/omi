// Package finalization runs a conversation's ordinary finalization intent.
package finalization

import (
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/finalization/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

const (
	// Kind identifies the ordinary finalization queue family.
	Kind = "finalization"
	// Format distinguishes durable intents from the conformance-only job format.
	Format = 2
	// FoldedSyncFormat pins the queue intent to conversation-owned custody.
	FoldedSyncFormat = 3
	// FoldedCustodyField is the server-owned coordination map on sync sources.
	FoldedCustodyField = "go_finalization_custody"
	// StepLoad reads the bound snapshot.
	StepLoad = "load"
	// StepNotes requests and persists structure.
	StepNotes = "notes"
	// StepFanout acquires and completes durable delivery.
	StepFanout = "fanout"
)

// Closed causes emitted by the finalization family.
const (
	CauseInvalid         queue.Cause = "finalization_invalid"
	CauseStore           queue.Cause = "finalization_store"
	CauseUnreadable      queue.Cause = "conversation_unreadable"
	CauseStale           queue.Cause = "finalization_stale"
	CauseChanged         queue.Cause = "finalization_source_changed"
	CauseArchiveOpen     queue.Cause = "finalization_archive_open"
	CauseDeliveryDropped queue.Cause = "integration_dropped"
)

// Declaration registers this format and the closed causes that its collaborators can return.
func Declaration(adapterCauses ...queue.Cause) queue.Kind {
	causes := []queue.Cause{CauseInvalid, CauseStore, CauseStale, CauseChanged, CauseArchiveOpen, CauseDeliveryDropped}
	for _, cause := range adapterCauses {
		if !slices.Contains(causes, cause) {
			causes = append(causes, cause)
		}
	}
	return queue.Kind{Name: Kind, Formats: []int{Format}, Steps: []string{StepLoad, StepNotes, StepFanout}, Causes: causes}
}

var (
	// ErrInvalid indicates an invalid or incompatible intent.
	ErrInvalid = errors.New("finalization: invalid intent")
	// ErrDispatchUnavailable indicates the caller required durable dispatch.
	ErrDispatchUnavailable = errors.New("finalization: required durable dispatch unavailable")
	// ErrCompletionAbsent means recovery found no committed notes response.
	ErrCompletionAbsent = errors.New("finalization: no committed completion")
	// ErrStale fences work for a missing or superseded conversation.
	ErrStale = errors.New("finalization: conversation is missing or no longer bound")
	// ErrFoldedUnbound keeps an inert SQL sync intent from doing work before
	// admission has installed its conversation binding.
	ErrFoldedUnbound = errors.New("finalization: folded sync awaiting binding")
)

// Ref locates a conversation under its owner.
type Ref struct {
	Owner, ID string
}

// Intent is the durable outbox entry, without transcript or credentials.
type Intent struct {
	Ref          Ref
	JobID        string
	Revision     int64
	Trigger      rules.Trigger
	RequiresBYOK bool
	// OwnerEpoch is present only for conversation-owned sync custody.
	OwnerEpoch int64
	// SourceRevision pins the source accepted by folded admission.
	SourceRevision int64
}

// AdmissionRequest supplies the entry point's dispatch policy and recovery evidence.
type AdmissionRequest struct {
	Ref                     Ref
	Trigger                 rules.Trigger
	RequiresBYOK            bool
	RequiresDispatch        bool
	DispatchAvailable       bool
	PendingOwnerEpoch       int64
	ExpectedSourceRevision  int64
	OutboxWake              string
	OutboxSnapshot          OutboxSnapshot
	RecoveryCutoff          time.Time
	QuietGeneration         int64
	RequireExpiredLease     bool
	BackfillRunID           string
	ExpectedUpdateTime      time.Time
	ExpectedSessionRevision string
}

// OutboxSnapshot describes the exact ordinary held wake read by the producer.
type OutboxSnapshot struct {
	UpdateTime time.Time `json:"update_time"`
	DueAt      float64   `json:"due_at"`
}

// JobID is the stable Firestore id for a conversation's immutable revision. The
// UUID version and variant bits match Python's document_id_from_seed.
func JobID(ref Ref, revision int64) string {
	sum := sha256.Sum256(fmt.Appendf(nil, "listen-finalization:%s:%s:%d", ref.Owner, ref.ID, revision))
	sum[6] = sum[6]&0x0f | 0x40
	sum[8] = sum[8]&0x3f | 0x80
	return fmt.Sprintf("%x-%x-%x-%x-%x", sum[:4], sum[4:6], sum[6:8], sum[8:10], sum[10:16])
}

type stored struct {
	Revision       int64         `json:"revision"`
	Trigger        rules.Trigger `json:"trigger"`
	OwnerEpoch     int64         `json:"owner_epoch,omitempty"`
	SourceRevision int64         `json:"source_revision,omitempty"`
}

// FoldedSync identifies the conversation-owned storage generation.
func (in Intent) FoldedSync() bool { return in.OwnerEpoch > 0 }

func (in Intent) valid() bool {
	_, known := rules.ProcessingMode(in.Trigger)
	return known && in.Ref.Owner != "" && in.Ref.ID != "" && in.Revision > 0 && in.JobID == JobID(in.Ref, in.Revision) &&
		(in.OwnerEpoch == 0 && in.SourceRevision == 0 ||
			in.OwnerEpoch > 0 && in.SourceRevision >= 0 && in.Trigger == rules.SyncUpdate && !in.RequiresBYOK)
}

func (in Intent) newJob() (queue.NewJob, error) {
	if !in.valid() {
		return queue.NewJob{}, ErrInvalid
	}
	meta, err := json.Marshal(stored{Revision: in.Revision, Trigger: in.Trigger, OwnerEpoch: in.OwnerEpoch, SourceRevision: in.SourceRevision})
	if err != nil {
		return queue.NewJob{}, err
	}
	format := Format
	if in.FoldedSync() {
		format = FoldedSyncFormat
	}
	return queue.NewJob{
		Key: in.JobID, Tenant: in.Ref.Owner, Kind: Kind, Format: format, Subject: in.Ref.ID,
		Step: StepLoad, Meta: meta, Gated: in.RequiresBYOK, Initializing: in.FoldedSync(),
		BudgetAllowed: !in.RequiresBYOK && in.Trigger != rules.SilentBackfill,
	}, nil
}

func readIntent(job queue.Job) (Intent, error) {
	var meta stored
	if json.Unmarshal(job.Meta, &meta) != nil ||
		(job.Format != Format && job.Format != FoldedSyncFormat) ||
		(job.Format == FoldedSyncFormat) != (meta.OwnerEpoch > 0) {
		return Intent{}, ErrInvalid
	}
	in := Intent{
		Ref: Ref{Owner: job.Tenant, ID: job.Subject}, JobID: job.Key, Revision: meta.Revision,
		Trigger: meta.Trigger, RequiresBYOK: job.Gated, OwnerEpoch: meta.OwnerEpoch, SourceRevision: meta.SourceRevision,
	}
	if !in.valid() {
		return Intent{}, ErrInvalid
	}
	return in, nil
}

// ReconcileStaleness is the default delay before revisiting a queued dispatch.
const ReconcileStaleness = 5 * time.Minute

// Defaults returns the ordinary finalization lease, gated inactivity period,
// deterministic cap and delayed budget grant. The binary must combine these
// with its transient and reconciliation budgets.
func Defaults() (lease, gateTimeout, budgetDelay time.Duration, deterministicMax int) {
	return 1500 * time.Second, 14 * 24 * time.Hour, 2700 * time.Second, 4
}
