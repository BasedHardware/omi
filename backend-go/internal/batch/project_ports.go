package batch

import (
	"context"
	"encoding/json"
	"errors"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// GoStatusJobPrefix distinguishes newly Go-bound public handles from opaque
// legacy and Python batch handles. Admission must return the first bound handle.
const GoStatusJobPrefix = "bp_go_"

// Projection steps share the batch_project order lane. The queue's settled step
// checkpoints each completed obligation together with its successor.
type ProjectionStep string

const (
	ProjectAssign   ProjectionStep = "assign"
	ProjectFollowup ProjectionStep = "followup"
	ProjectComplete ProjectionStep = "completion"
)

var (
	// ErrProjectionConflict means a read witness changed before a write committed.
	ErrProjectionConflict = errors.New("batch: projection read changed")
	// ErrProjectionInvariant means durable projection facts disagree.
	ErrProjectionInvariant = errors.New("batch: inconsistent projection facts")
)

// ProjectionSnapshot joins the committed entry, predecessor cursor, frozen
// upload metadata and durable disposition. It contains no transcript text.
type ProjectionSnapshot struct {
	Unit      Unit
	Upload    Upload
	Authority Authority
	Input     rules.ProjectionInput
}

// ProjectionPolicy is frozen at intake. Additional assignment policy fields
// retain their versioned Python names during the port.
type ProjectionPolicy struct {
	AuthoritativeSpeakerLabels bool
	Fields                     map[string]json.RawMessage
}

// ProjectionPartInput is the authenticated, split input to one assignment.
// Payload and Context are transient (worker result and capture/manifest fields).
// Part IDs, indices and ranges are stable across worker attempts.
type ProjectionPartInput struct {
	ID                     string
	Index                  int
	Count                  int
	CaptureAt              float64
	AudioEnd               float64
	SpeechSeconds          float64
	Audio                  ObjectRef
	TargetConversationID   string
	PrivacyConversationIDs []string
	Payload                json.RawMessage
	Context                map[string]json.RawMessage
}

// ProjectionMaterial is supplied by local result decoding and manifest
// resolution, in capture order. HoldReason and RetryAt carry closed dispositions
// for input failures. No remote planner is involved.
type ProjectionMaterial struct {
	Parts      []ProjectionPartInput
	Policy     ProjectionPolicy
	HoldReason string
	RetryAt    time.Time
}

// ProjectionInputs reads authoritative coordination, result and manifest facts.
// LoadProjection checks the owner epoch and loads the predecessor under the owner
// lock. SettleProjection advances only from sequence-1 and is idempotent on
// the very same settlement, including when DoneThen must be retried.
type ProjectionInputs interface {
	LoadProjection(ctx context.Context, g queue.Guarded, key UnitKey) (ProjectionSnapshot, error)
	LoadProjectionMaterial(ctx context.Context, g queue.Guarded, snapshot ProjectionSnapshot) (ProjectionMaterial, error)
	SettleProjection(ctx context.Context, g queue.Guarded, key UnitKey, sequence int64, receipts []EffectReceipt, decision rules.ProjectionDecision) error
}

// ConversationRow names a bounded logical assignment row, addressed using the
// existing per-owner schema. Only the conversation adapter translates it to a
// physical document path.
type ConversationRow struct {
	Collection string
	ID         string
}

// ConversationDocument is an in-memory snapshot in the Python assignment
// schema. An empty Revision represents an observed absent row.
type ConversationDocument struct {
	Row      ConversationRow
	Revision string
	Fields   map[string]json.RawMessage
}

// CandidateQuery requests the bounded closest/live candidates for one part,
// including direct-target/capture-lineage evidence.
type CandidateQuery struct {
	Authority Authority
	Unit      Unit
	Part      ProjectionPartInput
	Policy    ProjectionPolicy
}

// ConversationReadSet includes point reads and bounded candidate results.
// CandidateRevision is an opaque witness for predicates whose membership may
// change. ApplyWriteGroup must validate it when a write depended on the query.
type ConversationReadSet struct {
	Documents         []ConversationDocument
	CandidateIDs      []string
	CandidateRevision string
}

// ProjectionConversations reads only user-facing conversation facts. Point
// reads include missing rows so the write group can predicate a creation on them.
type ProjectionConversations interface {
	FindCandidates(ctx context.Context, g queue.Guarded, query CandidateQuery) (ConversationReadSet, error)
	ReadConversations(ctx context.Context, g queue.Guarded, authority Authority, rows []ConversationRow) ([]ConversationDocument, error)
}

// ConversationMutation is one validated write in the existing assignment
// schema. RemoveFields means field deletion; Delete means whole-row deletion.
type ConversationMutation struct {
	Row          ConversationRow
	Fields       map[string]json.RawMessage
	RemoveFields []string
	Delete       bool
}

// ConversationWriteGroup commits all assignment edits and its part receipt in
// one fenced transaction. It may contain plaintext only until that transaction;
// the receiving adapter applies storage protection before persisting it.
type ConversationWriteGroup struct {
	ID        EffectID
	ReadSet   ConversationReadSet
	Mutations []ConversationMutation
	Receipt   AssignmentReceipt
}

// PartDisposition describes the assignment effect independent of follow-up.
type PartDisposition string

const (
	PartAssigned   PartDisposition = "assigned"
	PartEmpty      PartDisposition = "empty"
	PartSuperseded PartDisposition = "superseded"
	PartDeleted    PartDisposition = "source_deleted"
	PartHeld       PartDisposition = "held"
)

// ProjectionOutput is the reference-only output, including rollover rows and
// survivor intervals used by private playback. Times are seconds on the
// original capture timeline.
type ProjectionOutput struct {
	ConversationID     string
	Created            bool
	ContentRevision    int64
	Language           string
	PlaybackRequired   bool
	EnrichmentRequired bool
	EndTail            bool
	Survivors          []SurvivorInterval
}

// SurvivorInterval identifies audio kept by assignment, without text.
type SurvivorInterval struct {
	Start float64
	End   float64
}

// AssignmentReceipt is written with the assignment group, even for a
// no-conversation part. It binds the exact group and the downstream inputs.
type AssignmentReceipt struct {
	EffectReceipt
	Disposition PartDisposition
	PartIndex   int
	PartCount   int
	Audio       ObjectRef
	CaptureAt   float64
	AudioEnd    float64
	Outputs     []ProjectionOutput
}

// ProjectionWrites owns the atomic assignment effect. A lost reply is recovered
// before reading or recomputing a part; a different digest for an already
// applied part must conflict. Reads of receipts keep the same privacy fence.
type ProjectionWrites interface {
	ReadAssignment(ctx context.Context, g queue.Guarded, id EffectID) (AssignmentReceipt, bool, error)
	ApplyWriteGroup(ctx context.Context, g queue.Guarded, group ConversationWriteGroup) (AssignmentReceipt, error)
}

// ProjectionAssignment is a pure Go assignment rule. PointReads requests more
// observed rows when the plan cannot yet be decided from the bounded snapshot.
// The shell passes prior receipts in part order and calls it again after reads.
type ProjectionAssignment func(input AssignmentInput) (AssignmentPlan, error)

type AssignmentInput struct {
	Snapshot ProjectionSnapshot
	Part     ProjectionPartInput
	Policy   ProjectionPolicy
	ReadSet  ConversationReadSet
	Prior    []AssignmentReceipt
}

type AssignmentPlan struct {
	PointReads []ConversationRow
	Group      ConversationWriteGroup
	HoldReason string
	RetryAt    time.Time
}

// FollowupRequest binds a committed part and its frozen policy. ArmFollowup
// may reconcile redirects and copy required playback, but enrichment only
// arms Python work (task + ready receipt + wake).
type FollowupRequest struct {
	Snapshot   ProjectionSnapshot
	Assignment AssignmentReceipt
}

// FollowupReceipt proves the part is ready for completion. Outputs reflect
// canonical redirects after assignment and playback.
type FollowupReceipt struct {
	ID      EffectID
	Outputs []ProjectionOutput
	Ready   bool
}

// ProjectionFollowup recovers or applies each logical follow-up once. A
// successful return with Ready=false means the part still needs a retry.
type ProjectionFollowup interface {
	ArmFollowup(ctx context.Context, g queue.Guarded, request FollowupRequest) (FollowupReceipt, error)
}

// CompletionSnapshot holds the ordered siblings and other durable inputs to a
// completion decision. SeenSequence is the trigger being settled, not the
// upload-wide idempotency key. StatusVersion increases on visible transitions.
type CompletionSnapshot struct {
	Authority     Authority
	Input         rules.CompletionInput
	Status        rules.StatusInput
	SeenSequence  int64
	StatusVersion int64
	SourceDeleted bool
	Followups     []FollowupReceipt
}

// CompletionInputs loads the current authoritative sibling and follow-up facts.
type CompletionInputs interface {
	LoadCompletion(ctx context.Context, g queue.Guarded, owner Owner, uploadID string, sequence int64) (CompletionSnapshot, error)
}

// UsageStep advances a single upload's cumulative speech within its frozen
// period. Operation is stable for a charge from PreviousMilliseconds, even
// when a later completion uses a different queue job.
type UsageStep struct {
	Operation            string
	Period               string
	PreviousMilliseconds int64
	TotalMilliseconds    int64
}

// CompletionWrite starts a fenced settlement for this ordered trigger. The
// ledger reserves it before usage or retention effects may leave the process.
type CompletionWrite struct {
	Snapshot CompletionSnapshot
	Decision rules.CompletionDecision
	Usage    *UsageStep
}

// CompletionReceipt is the immutable replay decision for one trigger.
// A partial receipt retains all siblings. Publish and Retain are separate from
// speech because source-deleted uploads must not emit conversation IDs.
type CompletionReceipt struct {
	Authority Authority
	Sequence  int64
	Version   int64
	Decision  rules.CompletionDecision
	Usage     *UsageStep
	Publish   bool
	Retain    []UnitKey
}

// PhoneStatus is the existing public sync poll shape. RetryAt is an absolute
// deadline so the edge can compute retry_after at read time.
type PhoneStatus struct {
	Decision           rules.StatusDecision
	Lane               rules.Lane
	TotalSegments      int
	ProcessedSegments  int
	SuccessfulSegments int
	FailedSegments     int
	Errors             []string
	Result             *PhoneResult
	CompletedAt        time.Time
	RetryAt            time.Time
	PrivacyBlocked     bool
}

// PhoneResult is the public result only. FrameOutcomes contains numeric/enum
// evidence for experiment-gated verdicts; it must never contain transcript text.
type PhoneResult struct {
	NewMemories     []string
	UpdatedMemories []string
	FailedSegments  int
	TotalSegments   int
	Errors          []string
	FrameOutcomes   map[string]json.RawMessage
}

// PhoneStatusWrite is the monotonic public view under batch_go.status.
// Wire names follow backend/models/sync_job_status.py.
type PhoneStatusWrite struct {
	Authority Authority
	Version   int64
	Status    PhoneStatus
}

// ProjectionStatusLedger persists the reference-only completion intent and
// public view on the protected content row. Versions must not regress; an exact
// trigger replay returns the same intent and never reserves a second charge.
type ProjectionStatusLedger interface {
	FindCompletion(ctx context.Context, g queue.Guarded, authority Authority, sequence int64) (CompletionReceipt, bool, error)
	PrepareCompletion(ctx context.Context, g queue.Guarded, write CompletionWrite) (CompletionReceipt, error)
	PublishPhoneStatus(ctx context.Context, g queue.Guarded, write PhoneStatusWrite) error
}

// ProjectionUsage settles the cumulative range once under its immutable
// Operation. It must recover an applied range after a lost reply and refuse a
// different range with the same operation; it also fences against deletion.
type ProjectionUsage interface {
	SettleUsage(ctx context.Context, g queue.Guarded, authority Authority, step UsageStep) error
}

// ProjectionRetention records the safe cleanup deadline and acknowledgment for
// one sibling, idempotently. Held and erased siblings are not acknowledged.
type ProjectionRetention interface {
	AcknowledgeRetention(ctx context.Context, g queue.Guarded, receipt CompletionReceipt, sibling UnitKey) error
}
