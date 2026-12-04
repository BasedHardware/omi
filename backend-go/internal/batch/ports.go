package batch

import (
	"context"
	"encoding/json"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// Owner identifies the pin under which a change was planned.
type Owner struct {
	ID    string
	Epoch int64
}

// Authority binds the content and every applicable source/target to current
// privacy and engine state. The receiving store checks it inside the write.
type Authority struct {
	Owner             Owner
	PrivacyGeneration int64
	UploadID          string
	ContentID         string
	ConversationIDs   []string
}

// AdmissionReceipt proves the ledger was bound to the prepared upload digest.
type AdmissionReceipt struct {
	Authority     Authority
	Digest        string
	Accepted      time.Time
	Lane          rules.Lane
	TotalFiles    int
	TotalSegments int
}

// Intake is the cross-store admission protocol. Prepare is inert and immutable;
// Activate verifies the receipt and makes all of its siblings runnable together.
type Intake interface {
	Prepare(ctx context.Context, a queue.Admitting, decision rules.AdmissionDecision) (rules.AdmissionDecision, error)
	Activate(ctx context.Context, a queue.Admitting, receipt AdmissionReceipt, jobs []queue.NewJob) error
	Prepared(ctx context.Context, g queue.Guarded, owner Owner, uploadID string) (rules.AdmissionDecision, error)
	RecoverAdmission(ctx context.Context, g queue.Guarded, receipt AdmissionReceipt, jobs []queue.NewJob) error
	CancelPreparation(ctx context.Context, g queue.Guarded, owner Owner, uploadID string) error
}

// AdmissionLedger owns the Firestore half of admission and its lost-response lookup.
type AdmissionLedger interface {
	ObserveAdmission(ctx context.Context, a queue.Admitting, authority Authority) (rules.AdmissionInput, error)
	BindAdmission(ctx context.Context, a queue.Admitting, receipt AdmissionReceipt) (AdmissionReceipt, error)
	FindAdmission(ctx context.Context, g queue.Guarded, authority Authority) (AdmissionReceipt, bool, error)
}

// PullRequest bounds a remote pull. Limits are enforced before claims, so an
// ineligible row does not spend an attempt or block an eligible tenant.
type PullRequest struct {
	Limit          int
	BackfillSlots  int
	MaxItemSeconds float64
	Wait           time.Duration
}

// ExternalLease is a queue claim delivered to a GPU pod. Token is a fence,
// and LeasedUntil comes from the database clock.
type ExternalLease struct {
	Key         UnitKey
	JobKey      string
	Token       int64
	Attempt     int
	LeasedUntil time.Time
}

// ComputeLease is the worker's immutable input and the scope of one claim.
type ComputeLease struct {
	Lease     ExternalLease
	Unit      Unit
	Operation string
}

// ComputeGrant is the per-lease spend decision. A denied grant may name a
// bounded policy reason and a delay. An empty reason is an unevaluated refusal.
type ComputeGrant struct {
	Allowed     bool
	Reason      string
	RetryAfter  time.Duration
	UsagePeriod string
}

// Settlement carries a worker report. The server derives the outcome from
// authoritative lease state and policy.
type Settlement struct {
	Lease            ExternalLease
	Action           rules.ComputeAction
	Result           *ResultReceipt
	Evidence         rules.ComputeEvidence
	RetryAfter       time.Duration
	HeldReason       string
	AdmissionRefused bool
}

// SettlementReceipt records the accepted disposition. Changed is true only
// for the first committed transition.
type SettlementReceipt struct {
	Disposition rules.ComputeDisposition
	Changed     bool
}

// ExternalLeases is the tenant-scoped PA-2 seam. Only the queue mints claims.
// The binary performs the owner-independent pull and passes each claim to
// the family inside Store.Tenant. Admitting alone does not prove lease ownership.
type ExternalLeases interface {
	InspectExternal(ctx context.Context, a queue.Admitting, lease ExternalLease) (rules.ComputeInput, error)
	RenewExternal(ctx context.Context, a queue.Admitting, lease ExternalLease) (ExternalLease, error)
	SettleExternal(ctx context.Context, a queue.Admitting, report Settlement, decision rules.ComputeDecision, outcome queue.Outcome) (SettlementReceipt, error)
}

// ComputeStore loads the staged unit and binds dispatch authorization to the
// current claim. Grant never outlives that claim or its privacy generation.
type ComputeStore interface {
	LeasedUnit(ctx context.Context, a queue.Admitting, lease ExternalLease) (Unit, error)
	Grant(ctx context.Context, a queue.Admitting, lease ExternalLease, grant ComputeGrant) error
}

// ComputePolicy evaluates the existing Python spend policy without writing batch state.
type ComputePolicy interface {
	Authorize(ctx context.Context, a queue.Admitting, request ComputePolicyRequest) (ComputeGrant, error)
	AuthorizeProvider(ctx context.Context, g queue.Guarded, request PaidRequest) (ComputeGrant, error)
}

// ComputePolicyRequest contains the staged facts Python previously read from
// batch coordination rows. The policy backend can still read its own authorities.
type ComputePolicyRequest struct {
	Lease             ComputeLease
	Lane              rules.Lane
	ContentID         string
	TotalAudioSeconds float64
	UsagePeriod       string
}

// PaidRequest freezes the service and operation across retries and restarts.
type PaidRequest struct {
	Unit      Unit
	Operation string
	Service   string
}

// PaidState names the durable state of an operation reservation.
type PaidState string

// Provider operation states.
const (
	PaidReserved  PaidState = "reserved"
	PaidCommitted PaidState = "committed"
	PaidRefused   PaidState = "refused"
)

// PaidOperation records only the provider reservation or its recoverable receipt.
type PaidOperation struct {
	State   PaidState
	Created bool
	Receipt *ResultReceipt
}

// PaidLedger is the provider intent ledger. An existing unsettled reservation
// permits recovery by operation only. It cannot authorize another submission.
type PaidLedger interface {
	Reserve(ctx context.Context, g queue.Guarded, request PaidRequest) (PaidOperation, error)
	Settle(ctx context.Context, g queue.Guarded, request PaidRequest, operation PaidOperation) error
}

// Provider runs or recovers the paid operation. Recover starts no vendor work and
// reports found=false when no committed result is available.
type Provider interface {
	Transcribe(ctx context.Context, g queue.Guarded, request PaidRequest) (ResultReceipt, error)
	Recover(ctx context.Context, g queue.Guarded, request PaidRequest) (ResultReceipt, bool, error)
}

// CommitRule runs on a database-clock snapshot inside the owner transaction.
// It is pure and must not capture a capability or call any port.
type CommitRule func(rules.MergeInput) rules.MergeDecision

// CommitRequest identifies the unit settling and the immutable compute result.
type CommitRequest struct {
	Key     UnitKey
	Receipt ResultReceipt
	Policy  rules.MergePolicy
}

// CommitResult carries the decision and pending entries whose project jobs must
// be created, including entries found after a replay of an earlier append.
type CommitResult struct {
	Decision          rules.MergeDecision
	PendingProjection []rules.LogEntry
	// RequestEntry is the triggering unit's immutable entry, even when its
	// projection cursor has already advanced. It is present iff committed.
	RequestCommitted bool
	RequestEntry     *rules.LogEntry
}

// Store owns Postgres batch facts. Commit drains under the owner-row lock.
// Projection settlement compares the sequence to the predecessor under that same
// lock. Each method checks tenant, epoch and the expected durable state.
type Store interface {
	Commit(ctx context.Context, g queue.Guarded, request CommitRequest, decide CommitRule) (CommitResult, error)
	Projection(ctx context.Context, g queue.Guarded, key UnitKey) (Unit, rules.ProjectionInput, error)
	SettleProjection(ctx context.Context, g queue.Guarded, key UnitKey, sequence int64, receipts []EffectReceipt, decision rules.ProjectionDecision) error
	Completion(ctx context.Context, g queue.Guarded, owner Owner, uploadID string) (rules.CompletionInput, error)
	SettleCompletion(ctx context.Context, g queue.Guarded, receipt EffectReceipt) error
	SeedOwner(ctx context.Context, a queue.Admitting, owner Owner, head rules.Head) error
}

// PlanRequest carries references to committed input. The Python planner reads
// the encrypted result and the exact user snapshots needed to plan the next effect.
type PlanRequest struct {
	Upload    Upload
	Unit      Unit
	Authority Authority
	Entry     rules.LogEntry
	Applied   []rules.ProjectionPart
	Now       time.Time
}

// EditOp describes the intended conversation mutation.
type EditOp string

// Conversation edit operations.
const (
	EditAssign  EditOp = "assign"
	EditAppend  EditOp = "append_parts"
	EditReplace EditOp = "replace_parts"
)

// EffectID identifies one logical visible effect across retries and takeovers.
type EffectID struct {
	Authority Authority
	SegmentID string
	PartID    string
}

// ConversationEdit is an in-memory typed envelope for a bounded domain patch.
// Field values use the existing Firestore conversation schema. They may contain text.
type ConversationEdit struct {
	ID               EffectID
	Operation        EditOp
	ConversationID   string
	ExpectedRevision string
	Digest           string
	SpeechSeconds    float64
	Fields           map[string]json.RawMessage
}

// Plan is an ordered description of writes or a durable hold. It never
// contains an already-applied effect.
type Plan struct {
	Edits      []ConversationEdit
	HoldReason string
	RetryAt    time.Time
}

// Planner computes the next conversation effects without applying writes,
// charging vendors, arming follow-ups or sending notifications.
type Planner interface {
	Plan(ctx context.Context, g queue.Guarded, request PlanRequest) (Plan, error)
}

// EffectReceipt is persisted on the content ledger in the transaction that
// performed the visible write. Digest binds the exact authorized plan.
type EffectReceipt struct {
	ID             EffectID
	Digest         string
	ConversationID string
	SpeechSeconds  float64
	Changed        bool
}

// CompletionEffect carries the final ledger and usage outcome, including any
// independently receipted follow-up obligation.
type CompletionEffect struct {
	ID       EffectID
	Digest   string
	Decision rules.CompletionDecision
}

// StatusEffect publishes the bounded public polling fields for a transition.
type StatusEffect struct {
	ID       EffectID
	Digest   string
	Decision rules.StatusDecision
}

// Ledger is the Firestore part of the kernel. Before an effect it reads the
// deletion marker, privacy generation, pin, tombstones and target revisions in
// the same transaction. An exact receipt replay returns Changed=false.
type Ledger interface {
	CheckPaid(ctx context.Context, g queue.Guarded, authority Authority) error
	CheckExternal(ctx context.Context, a queue.Admitting, authority Authority) error
	ApplyPart(ctx context.Context, g queue.Guarded, edit ConversationEdit) (EffectReceipt, error)
	ApplyCompletion(ctx context.Context, g queue.Guarded, effect CompletionEffect) (EffectReceipt, error)
	PublishStatus(ctx context.Context, g queue.Guarded, effect StatusEffect) (EffectReceipt, error)
	HandBack(ctx context.Context, a queue.Admitting, owner Owner, head rules.Head) error
}

// EraseAuthority verifies the deletion marker, generation, tombstone or
// cancellation record that precedes object and row erasure.
type EraseAuthority interface {
	CheckErase(ctx context.Context, a queue.Admitting, scope EraseScope) error
}

// Artifact is an inventory receipt. A zero CleanupAfter retains it while held.
type Artifact struct {
	Key               UnitKey
	Object            ObjectRef
	PrivacyGeneration int64
	Kind              string
	CleanupAfter      time.Time
}

// EraseScope identifies a previously authorized erasure request.
type EraseScope struct {
	Owner             Owner
	Kind              string
	ConversationID    string
	UploadID          string
	PrivacyGeneration int64
}

// Erasure establishes write fences, enumerates objects and removes rows after
// object deletion. Each page matches the scope's generation.
type Erasure interface {
	FenceErase(ctx context.Context, a queue.Admitting, scope EraseScope) error
	EraseArtifacts(ctx context.Context, a queue.Admitting, scope EraseScope, limit int) ([]Artifact, error)
	EraseBatchRows(ctx context.Context, a queue.Admitting, scope EraseScope, deleted []Artifact) error
}

// ArtifactStore owns the retained inventory and generation-matched cleanup checkpoints.
type ArtifactStore interface {
	DueArtifacts(ctx context.Context, g queue.Guarded, owner Owner, limit int) ([]Artifact, error)
	RecordDeleted(ctx context.Context, g queue.Guarded, artifacts []Artifact) error
}

// Objects applies generation-matched deletes. Missing objects count as deleted
// and a different generation remains untouched.
type Objects interface {
	Delete(ctx context.Context, g queue.Guarded, artifact Artifact) error
	DeleteErased(ctx context.Context, a queue.Admitting, artifact Artifact) error
}

// Clock supplies authoritative database instants to worker and admission decisions.
type Clock interface {
	WorkerNow(ctx context.Context, g queue.Guarded) (time.Time, error)
	AdmissionNow(ctx context.Context, a queue.Admitting) (time.Time, error)
}

// Measurement records bounded labels and counts only. Emit committed transition
// observations once and include attempted operations, retries and empty reads in cost.
type Measurement struct {
	Caller    string
	Store     string
	Operation string
	Count     int
}

// Meter accepts value-free cost counts. The adapter does not retain the capability.
type Meter interface {
	ObserveWork(g queue.Guarded, measurement Measurement)
	ObserveAdmission(a queue.Admitting, measurement Measurement)
}
