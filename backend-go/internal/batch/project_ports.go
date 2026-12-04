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

// ProjectionStep names work in the batch_project order lane. The queue's settled step
// checkpoints each completed obligation together with its successor.
type ProjectionStep string

// Ordered projection stages.
const (
	ProjectAssign   ProjectionStep = "assign"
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
	Disposition            PartDisposition // Empty means the part needs assignment.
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

// Assignment dispositions recorded on part receipts.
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
	Disposition      PartDisposition
	PartIndex        int
	PartCount        int
	HoldReason       string
	IncomingSegments int
	SpeakerScope     string
	Audio            ObjectRef
	CaptureAt        float64
	AudioEnd         float64
	Outputs          []ProjectionOutput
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

// AtomicProjectionAssignment runs the pure assignment rule with incremental
// reads and the protected write in one attempt. It recovers existing receipts
// before discovery and avoids rereading the detached plan's witnesses.
type AtomicProjectionAssignment interface {
	AssignPart(ctx context.Context, g queue.Guarded, input AssignmentInput, assign ProjectionAssignment) (AssignmentReceipt, error)
}

// AssignmentInput is the pure rule's transient one-part snapshot.
type AssignmentInput struct {
	Snapshot ProjectionSnapshot
	Part     ProjectionPartInput
	Policy   ProjectionPolicy
	ReadSet  ConversationReadSet
	Prior    []AssignmentReceipt
}

// AssignmentPlan requests more reads or supplies the effect and its disposition.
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

// CompletionSnapshot carries authoritative facts from the upload ledger and
// all bound siblings. StatusVersion is a monotonic ledger write witness;
// AwaitingFollowup covers the triggering unit's asynchronous readiness.
type CompletionSnapshot struct {
	Authority        Authority
	Settlement       rules.SettlementInput
	Poll             rules.PhonePollInput
	Usage            rules.UsageInput
	SeenSequence     int64
	StatusVersion    int64
	AwaitingFollowup bool
}

// CompletionInputs loads the current authoritative sibling and follow-up facts.
type CompletionInputs interface {
	LoadCompletion(ctx context.Context, g queue.Guarded, owner Owner, uploadID string, sequence int64) (CompletionSnapshot, error)
}

// UsageStep is one idempotent fair-use increment. The historical once-key is
// scoped to the owner and is independent of the triggering queue job.
type UsageStep = rules.SpeechStep

// CompletionWrite reserves the immutable settlement for one ordered trigger.
// An atomic CommitCompletion subsequently applies the authoritative usage and
// publishes status on the protected ledger.
type CompletionWrite struct {
	Snapshot CompletionSnapshot
	Decision rules.SettlementDecision
	Usage    rules.UsageDecision
	Status   PhoneStatus
}

// CompletionReceipt is the immutable replay intent for one trigger. Partial
// receipts hold all siblings; a full receipt acks the rule's RetentionIDs.
type CompletionReceipt struct {
	Authority   Authority
	Sequence    int64
	Version     int64
	Decision    rules.SettlementDecision
	Usage       rules.UsageDecision
	UsagePeriod string
	Status      PhoneStatus
}

// PhoneStatus is the public response plus an absolute retry deadline. The
// edge computes retry_after when it reads the row.
type PhoneStatus struct {
	Poll    rules.PhonePoll
	RetryAt time.Time
}

// PhoneStatusWrite is the monotonic public view under batch_go.status.
type PhoneStatusWrite struct {
	Authority Authority
	Version   int64
	Status    PhoneStatus
}

// ProjectionStatusLedger persists the reference-only completion intent and
// public view on the protected content row. Prepare is CAS on the snapshot and
// returns the original intent on replay. Commit is atomic across the billing
// update, content result and public view; it is fenced and monotonic, including
// under source or output deletion after prepare.
type ProjectionStatusLedger interface {
	FindCompletion(ctx context.Context, g queue.Guarded, authority Authority, sequence int64) (CompletionReceipt, bool, error)
	PrepareCompletion(ctx context.Context, g queue.Guarded, write CompletionWrite) (CompletionReceipt, error)
	CommitCompletion(ctx context.Context, g queue.Guarded, receipt CompletionReceipt) error
	PublishPhoneStatus(ctx context.Context, g queue.Guarded, write PhoneStatusWrite) error
}

// ProjectionUsage applies a fair-use step once by OnceKey, including after a
// lost reply. The adapter refuses a different increment with the same key and
// fences against deletion. The ledger owns the authoritative billing update.
type ProjectionUsage interface {
	SettleUsage(ctx context.Context, g queue.Guarded, authority Authority, step UsageStep) error
}

// ProjectionRetention records the safe cleanup deadline and acknowledgment for
// one sibling, idempotently. Held and erased siblings are not acknowledged.
type ProjectionRetention interface {
	AcknowledgeRetention(ctx context.Context, g queue.Guarded, receipt CompletionReceipt, sibling UnitKey) error
}
