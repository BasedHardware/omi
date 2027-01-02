// Package supportadmin serves the staged Slice 1 inspection routes.
package supportadmin

import (
	"context"
	"errors"
	"strings"
	"time"
	"unicode"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// ErrNotFound distinguishes an absent record from unavailable authority.
var ErrNotFound = errors.New("supportadmin: record absent")

// TargetUID is a validated owner identifier.
type TargetUID struct{ raw string }

// ParseTarget checks a target from the request or a stored record once.
func ParseTarget(raw string) (TargetUID, bool) {
	if len(raw) == 0 || len(raw) > 128 || !utf8.ValidString(raw) || raw == "." || raw == ".." ||
		strings.ContainsFunc(raw, func(r rune) bool { return r == '/' || unicode.IsSpace(r) || unicode.IsControl(r) }) {
		return TargetUID{}, false
	}
	return TargetUID{raw: raw}, true
}

func (uid TargetUID) String() string { return uid.raw }

// Mechanism identifies the authority behind a persisted operator.
type Mechanism string

// Supported operator mechanisms.
const (
	AdminKey    Mechanism = "admin_key"
	SupportRole Mechanism = "support_role"
)

func (op Operator) matches(class apix.AuthClass) bool {
	return op.Principal != "" && ((class == apix.AuthAdminKey && op.Mechanism == AdminKey) ||
		(class == apix.AuthSupportCaller && op.Mechanism == SupportRole && op.ActorVerified && op.Principal == op.Actor))
}

// Operator is the identity the single route authenticator proved.
type Operator struct {
	Mechanism     Mechanism
	Principal     string
	Actor         string
	ActorVerified bool
	Ticket        string
	Reason        string
}

// OperatorIdentity bridges apix's authenticated principal to the operator contract.
type OperatorIdentity interface {
	Operator(context.Context, apix.Call, bool) (Operator, bool)
}

// TargetState combines pinned custody facts with directory-plane existence.
type TargetState struct {
	UserExists      bool
	DeletionBlocks  bool
	LegalHoldActive bool
	OnDataPlane     bool
}

// TargetStates reads custody state before any content access.
type TargetStates interface {
	ReadTarget(context.Context, apix.Call, TargetUID) (TargetState, error)
}

// Attributes is the complete audit attribute allowlist.
type Attributes struct {
	Route        string
	TargetSource string
	Stage        string
	ReportDate   string
	Window       string
	WindowFrom   time.Time
	WindowTo     time.Time
	CaseRef      string
	EventID      string
	TicketID     string
}

// AuditStart is the content-free record committed before tenant access.
type AuditStart struct {
	Operator   Operator
	Attributes Attributes
	Target     TargetUID
}

// AuditFinish updates the started record even for a refused resolved owner.
type AuditFinish struct {
	Target TargetUID
	Status int
}

// LegacyAudit keeps the fields consumed by support_audit_log readers.
type LegacyAudit struct {
	ActorUID string
	Action   string
	Target   TargetUID
	From     time.Time
	To       time.Time
}

// Audit persists a start and finish to the same pinned database.
type Audit interface {
	Start(context.Context, apix.Call, AuditStart) (string, error)
	Finish(context.Context, apix.Call, string, AuditFinish) error
	Legacy(context.Context, apix.Call, LegacyAudit) error
}

// AccountDirectory resolves only exact email lookups.
type AccountDirectory interface {
	ResolveEmail(context.Context, apix.Call, string) (string, error)
}

// AccountUsage is the compact subscription and monthly usage projection.
type AccountUsage struct {
	Plan               string
	TranscriptionUsed  float64
	TranscriptionLimit *int64
	LastActiveAt       *time.Time
	LastActivePlatform *string
}

// AccountReader returns the lookup fields, without changing activity or usage.
type AccountReader interface {
	ReadAccount(context.Context, apix.Call, TargetUID, time.Time) (AccountUsage, error)
}

// Window bounds the metadata-only conversation query.
type Window struct{ From, To time.Time }

// ConversationMetadata is the lifecycle-only response input for a trace.
type ConversationMetadata struct {
	ID                   string
	StartedAt            time.Time
	FinishedAt           *time.Time
	Status               string
	PostprocessingStatus *string
	Discarded            bool
	Deleted              bool
	AudioPresent         bool
	HasTranscript        bool
}

// Conversations reads a bounded started_at window, including discarded rows.
type Conversations interface {
	ReadWindow(context.Context, apix.Call, TargetUID, Window, int) ([]ConversationMetadata, error)
}

// CaseLocator names an event without carrying its payload.
type CaseLocator struct {
	Owner   string
	EventID string
}

// FairState contains a projected fair-use state and its optimistic write version.
type FairState struct {
	Fields  map[string]any
	Version time.Time
}

// FairUse reads state and evidence; owner resolution does not fetch the evidence.
type FairUse interface {
	Flagged(context.Context, apix.Call, string, int) ([]map[string]any, error)
	State(context.Context, apix.Call, TargetUID) (FairState, error)
	Events(context.Context, apix.Call, TargetUID) ([]map[string]any, error)
	FindCase(context.Context, apix.Call, string) (CaseLocator, error)
	CaseEvent(context.Context, apix.Call, TargetUID, string, string, bool) (map[string]any, error)
}

// ExpiryWriter fences the implicit Slice 1 normalization transaction against the pinned
// marker, target existence and the exact state version. It returns the winning state.
type ExpiryWriter interface {
	Normalize(context.Context, apix.Call, TargetUID, FairState, map[string]any) (FairState, bool, error)
}

// Speech is the rolling usage the enforcement reader sees.
type Speech struct {
	Daily    int64 `json:"daily_ms"`
	ThreeDay int64 `json:"three_day_ms"`
	Weekly   int64 `json:"weekly_ms"`
}

// FairMeter reads the shared Redis meters and invalidates a committed stage.
type FairMeter interface {
	Speech(context.Context, apix.Call, TargetUID) Speech
	DGBudget(context.Context, apix.Call, TargetUID) (used int64, available bool)
	Invalidate(context.Context, apix.Call, TargetUID) error
}

// Feedback reads reports and resolves the owner of an event before context access.
type Feedback interface {
	ReportDates(context.Context, apix.Call, int) ([]string, error)
	Report(context.Context, apix.Call, string) (map[string]any, error)
	EventOwner(context.Context, apix.Call, string) (string, error)
}

// ContextQuery names the one event and its optional materialized window.
type ContextQuery struct {
	EventID    string
	ReportDate string
}

// ChatDecrypt resolves and hydrates the exact event for the fenced owner.
// It must recheck ownership before following stored pointers, and never persist plaintext.
type ChatDecrypt interface {
	FeedbackContext(context.Context, apix.Call, TargetUID, ContextQuery) (FeedbackContext, error)
}

// FeedbackContext is the response allowlist for hydrated chat.
type FeedbackContext struct {
	EventID     string        `json:"event_id"`
	TargetKind  string        `json:"target_kind"`
	TargetID    string        `json:"target_id"`
	Turns       []ContextTurn `json:"turns"`
	Unavailable []string      `json:"unavailable"`
}

// ContextTurn is one permitted turn in the chat response.
type ContextTurn struct {
	MessageID string    `json:"message_id"`
	Sender    string    `json:"sender"`
	CreatedAt time.Time `json:"created_at"`
	Position  string    `json:"position"`
	Offset    int       `json:"seconds_from_rated"`
	Text      string    `json:"text"`
}

// Diagnostics reads a private ticket index and then an owner-bound bundle.
type Diagnostics interface {
	TicketOwner(context.Context, apix.Call, string) (string, error)
	Bundle(context.Context, apix.Call, TargetUID, string) (map[string]any, error)
}

// ChunkCursor is the lowercase digest suffix of a stored page ID.
type ChunkCursor string

// ParseChunkCursor validates both client cursors and stored document suffixes.
func ParseChunkCursor(raw string) (ChunkCursor, bool) {
	if !digest(raw) {
		return "", false
	}
	return ChunkCursor(raw), true
}

// ChunkQuery is the bounded recording diagnostics page selector.
type ChunkQuery struct {
	Window int32
	After  ChunkCursor
}

// ChunkPage is one stored report with an optional next cursor.
type ChunkPage struct {
	Report map[string]any
	Next   *ChunkCursor
}

// ChunkPages reads a directory-plane page without redriving sync.
type ChunkPages interface {
	ChunkPage(context.Context, apix.Call, TargetUID, ChunkQuery, time.Time) (ChunkPage, error)
}

// SyncEvidence contains only server milestones for receipts owned by the target.
type SyncEvidence struct {
	AcceptedMS       *int64 `json:"accepted_ms"`
	CustodySettledMS *int64 `json:"custody_settled_ms,omitempty"`
	ContentProcessed bool   `json:"content_processed,omitempty"`
	ProcessedMS      *int64 `json:"processed_ms,omitempty"`
}

// SyncLedger reads owner-validated custody evidence, without invoking status-poll.
type SyncLedger interface {
	Evidence(context.Context, apix.Call, TargetUID, []string) (map[string]SyncEvidence, error)
}

// Ports are Slice 1's dependencies. A route is staged only with its dependencies.
type Ports struct {
	Identity      OperatorIdentity
	Audit         Audit
	Targets       TargetStates
	Directory     AccountDirectory
	Accounts      AccountReader
	Conversations Conversations
	FairUse       FairUse
	Expiry        ExpiryWriter
	Meter         FairMeter
	ObserveFair   func(FairObservation)
	Feedback      Feedback
	Chat          ChatDecrypt
	Diagnostics   Diagnostics
	Chunks        ChunkPages
	Ledger        SyncLedger
	Clock         clock.Clock
}
