// Package rules defines the inputs and outputs of batch decisions. Decision code
// receives observations and policy as values and returns changes for the kernel to apply.
package rules

import "time"

// UnitKind identifies the shape of admitted audio.
type UnitKind string

// Admitted unit kinds.
const (
	Conversation UnitKind = "conversation"
	CaptureSpan  UnitKind = "capture_span"
)

// Priority is the frozen scheduling class. Its order matches the Python wire.
type Priority uint8

// Priority values on the Python wire.
const (
	Fresh Priority = iota
	Recent
	Deep
)

// Lane identifies the upload's user-facing intake lane.
type Lane string

// Upload intake lanes.
const (
	FreshLane    Lane = "fresh"
	BackfillLane Lane = "backfill"
)

// Route selects the recognizer or a proven no-compute path.
type Route string

// Frozen recognition routes.
const (
	Parakeet Route = "parakeet"
	Provider Route = "provider"
	Silent   Route = "silent"
)

// Funding identifies which units consume new platform allowance.
type Funding string

// Admitted funding dispositions.
const (
	Platform    Funding = "platform"
	BYOK        Funding = "byok"
	AlreadyPaid Funding = "already_paid"
)

// ObjectRef pins immutable bytes. A locator conveys no write authority.
type ObjectRef struct {
	URI        string
	Generation int64
}

// UnitKey identifies a segment in one owner's engine epoch.
type UnitKey struct {
	OwnerID   string
	Epoch     int64
	SegmentID string
}

// Position preserves the exact binary64 capture time and the segment-ID tie-break.
type Position struct {
	CaptureAt float64
	SegmentID string
}

// Unit is the immutable admitted segment. Text, decoded audio and credentials
// stay in the systems that own them.
type Unit struct {
	Key                    UnitKey
	Format                 int
	UploadID               string
	Ordinal                int
	Position               Position
	DurationSeconds        float64
	Kind                   UnitKind
	Priority               Priority
	FreshCapture           bool
	Audio                  ObjectRef
	TargetConversationID   string
	CaptureSourceID        string
	SourceConversationIDs  []string
	PrivacyGeneration      int64
	CustodyDeadline        time.Time
	TimingStore            string
	UntrustedCapture       bool
	LanguageReceiptEnabled bool
	RequiresAdmission      bool
	Route                  Route
	Funding                Funding
	Recognizer             string
	Language               string
	RouteReason            string
}

// ProjectionBinding contains the user-facing metadata fixed at intake.
type ProjectionBinding struct {
	Source                  string
	ClientDeviceID          string
	ClientPlatform          string
	Locked                  bool
	PrivateCloudSyncEnabled bool
	DataProtectionLevel     string
	Language                string
}

// Upload binds an ordered list of already-staged units to the stable public job.
type Upload struct {
	Format            int
	OwnerID           string
	Epoch             int64
	UploadID          string
	ContentID         string
	ConversationID    string
	Lane              Lane
	TotalFiles        int
	PrivacyGeneration int64
	Archive           []ObjectRef
	Binding           ProjectionBinding
	Units             []Unit
	UsagePeriod       string
}

// UnitState is a batch fact independent of queue claim and attempt state.
type UnitState string

// Durable batch unit states.
const (
	Binding         UnitState = "binding"
	Pending         UnitState = "pending"
	ResultReady     UnitState = "result_ready"
	Committed       UnitState = "committed"
	Held            UnitState = "held"
	Dead            UnitState = "dead"
	ExpiredUnfunded UnitState = "expired_unfunded"
	Fenced          UnitState = "fenced"
)

// Outcome is the worker disposition attached to a successful result receipt.
type Outcome string

// Settled result outcomes.
const (
	Success             Outcome = "success"
	Silence             Outcome = "silence"
	NoRecoverableSpeech Outcome = "no_recoverable_speech"
)

// VADReceipt binds measured speech to the original audio input.
type VADReceipt struct {
	State          string
	Version        int
	SpeechSamples  int64
	CaptureSamples int64
	SampleRateHz   int
	InputURISHA256 string
}

// ResultReceipt locates an encrypted worker result and records bounded evidence.
// A nil speech measurement denotes unknown and a pointer to zero denotes measured silence.
type ResultReceipt struct {
	Operation         string
	Object            ObjectRef
	Outcome           Outcome
	SpeechSeconds     *float64
	VAD               *VADReceipt
	LanguageReceipt   []byte
	WorkerImageDigest string
}

// AdmissionInput contains the staged envelope and one authoritative funding observation.
type AdmissionInput struct {
	Upload                Upload
	OwnKey                bool
	Exhausted             bool
	EntitlementGeneration int64
	Existing              *AdmissionDecision
	AlreadyPaid           map[string]ResultReceipt
}

// AdmissionDisposition is the result of validating the complete upload.
type AdmissionDisposition string

// Public intake dispositions.
const (
	Accepted   AdmissionDisposition = "accepted"
	CacheHit   AdmissionDisposition = "cache_hit"
	Busy       AdmissionDisposition = "busy"
	Refused422 AdmissionDisposition = "refused_422"
	Retry503   AdmissionDisposition = "retry_503"
)

// AdmissionDecision carries all siblings of a successful admission in ordinal order.
type AdmissionDecision struct {
	Disposition AdmissionDisposition
	UploadID    string
	Digest      string
	Units       []AdmissionUnit
}

// AdmissionUnit records a validated unit, its starting state and any recovered result.
type AdmissionUnit struct {
	Unit   Unit
	State  UnitState
	Reason string
	Result *ResultReceipt
}

// Head is the owner's committed chain and projection cursor.
type Head struct {
	Sequence          int64
	Tail              string
	Watermark         *Position
	ProjectedSequence int64
}

// MergeCandidate contains the durable facts that can affect head selection.
type MergeCandidate struct {
	Unit             Unit
	State            UnitState
	Result           *ResultReceipt
	ReadyAt          time.Time
	AvailableAt      time.Time
	LeaseUntil       time.Time
	HeadSince        time.Time
	RecoveryDeadline time.Time
	RecoveryPending  bool
	Promotable       bool
	BacklogHeld      bool
	RecoveredRelease bool
}

// MergePolicy is the frozen input to head selection.
type MergePolicy struct {
	HeadWait             time.Duration
	FreshFirst           bool
	GoneHeadSkip         bool
	ProjectionDepthLimit int
}

// MergeInput is the bounded ordered snapshot read under the owner lock.
type MergeInput struct {
	Head          Head
	Pending       []MergeCandidate
	Now           time.Time
	Policy        MergePolicy
	ScanExhausted bool
}

// LogEntry is the immutable outcome of appending a unit to an owner's chain.
type LogEntry struct {
	Unit     UnitKey
	Position Position
	Sequence int64
	Previous string
	Late     bool
	CommitAt time.Time
	Result   ResultReceipt
}

// MergeDecision carries the append order, final cursor and earliest durable wake.
type MergeDecision struct {
	Appends []LogEntry
	Head    Head
	WakeAt  time.Time
}

// ComputeAction names the requested worker transition.
type ComputeAction string

// Compute transition requests.
const (
	ComputeComplete ComputeAction = "complete"
	ComputeFail     ComputeAction = "fail"
	ComputeDefer    ComputeAction = "defer"
	ComputeRelease  ComputeAction = "release"
	ComputeExpire   ComputeAction = "expire"
)

// ComputeEvidence carries bounded failure facts and the optional acoustic observation.
type ComputeEvidence struct {
	Quarantine    bool
	PaddedRetry   string
	WorkerFailure []byte
	SpeechSeconds *float64
	VAD           *VADReceipt
}

// ComputeInput is a database-clock lease observation plus a worker report.
type ComputeInput struct {
	Unit              Unit
	Action            ComputeAction
	Now               time.Time
	LeaseUntil        time.Time
	Token             int64
	CurrentToken      int64
	AdmissionToken    int64
	Attempt           int
	MaxAttempts       int
	ExpiryMaxAttempts int
	PreviousSpeech    *float64
	PreviousVAD       *VADReceipt
	Evidence          ComputeEvidence
	Result            *ResultReceipt
	SettledResult     *ResultReceipt
	SettledToken      int64
	RetryAfter        time.Duration
	HeldReason        string
	AdmissionRefused  bool
	RefusalStreak     int
}

// ComputeDisposition identifies the state change chosen for a compute report.
type ComputeDisposition string

// Compute settlement dispositions.
const (
	ComputeReady      ComputeDisposition = "result_ready"
	ComputeReplay     ComputeDisposition = "replay_same"
	ComputeStale      ComputeDisposition = "refused_stale"
	ComputeRetry      ComputeDisposition = "retry"
	ComputeQuarantine ComputeDisposition = "quarantine"
	ComputeDeadLetter ComputeDisposition = "dead_letter"
	ComputeWait       ComputeDisposition = "deferred"
)

// ComputeDecision supplies the durable state and evidence to settle.
type ComputeDecision struct {
	Disposition   ComputeDisposition
	Reason        string
	DueAt         time.Time
	RefundAttempt bool
	RefusalStreak int
	SpeechSeconds *float64
	VAD           *VADReceipt
	Result        *ResultReceipt
}

// ProjectionState is the user's transcript disposition of a committed unit.
type ProjectionState string

// Durable projection states.
const (
	ProjectionPending   ProjectionState = "pending"
	ProjectionProjected ProjectionState = "projected"
	ProjectionHeld      ProjectionState = "held"
	ProjectionFenced    ProjectionState = "fenced"
)

// ProjectionPart is the durable proof of one applied part.
type ProjectionPart struct {
	ID             string
	ConversationID string
	Digest         string
	SpeechSeconds  float64
}

// ProjectionInput is the ordered continuation and the observed result of planning.
type ProjectionInput struct {
	Entry          LogEntry
	Head           Head
	State          ProjectionState
	PlannedPartIDs []string
	AppliedParts   []ProjectionPart
	HoldReason     string
	Conflict       bool
	Now            time.Time
}

// ProjectionDecision says what to apply or whether the cursor can advance.
type ProjectionDecision struct {
	State        ProjectionState
	ApplyPartIDs []string
	Advance      bool
	WakeAt       time.Time
	HoldReason   string
}

// Sibling is the completion-relevant slice of one bound unit.
type Sibling struct {
	SegmentID string
	State     UnitState
	Projected ProjectionState
	Outcome   Outcome
	Parts     []ProjectionPart
	Erased    bool
}

// CompletionInput holds the facts for upload settlement and usage.
type CompletionInput struct {
	Upload          Upload
	Siblings        []Sibling
	AlreadySettled  bool
	PriorCharge     *float64
	FollowupSettled bool
}

// CompletionDecision supplies the deterministic upload effect.
type CompletionDecision struct {
	Ready           bool
	Held            bool
	ConversationIDs []string
	ChargedSeconds  float64
	UsagePeriod     string
	FollowupReady   bool
	ErasedSiblings  int
}

// StatusInput is the ledger projection of durable upload and sibling facts.
type StatusInput struct {
	UploadID          string
	PinMatches        bool
	GenerationMatches bool
	Cancelled         bool
	VisibleStatus     string
	Completion        CompletionDecision
	Siblings          []Sibling
	TotalFiles        int
}

// StatusDecision contains the values exposed by the existing public poll contract.
type StatusDecision struct {
	Found           bool
	Status          string
	Reason          string
	ConversationIDs []string
	PollAfter       time.Duration
	TotalFiles      int
}
