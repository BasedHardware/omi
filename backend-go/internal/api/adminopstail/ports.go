package adminopstail

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// Config is a snapshot supplied at composition time.
type Config struct {
	LaunchDate                                   string
	CreditEnabled                                bool
	Stage                                        string
	ReleaseSHA, ReviewToken                      string
	DreamEnabled, ChunkEnabled, HalfHourDisabled bool
}

// Ports isolates remote work. Identity verification uses apix.Authenticator on the shell.
type Ports struct {
	Config      Config
	Clock       clock.Clock
	Store       Store
	Jobs        Jobs
	Storage     Storage
	Reports     Reports
	Support     Support
	Retention   func(context.Context, apix.Call, string, string, string, *Outcome) (Object, error)
	Inspections Inspections
	Customer    CustomerStore
	Balance     BalanceStore
	Commands    Commands
	Audit       Audit
	Diagnostics Diagnostics
}

// Object is an already projected JSON response or Firestore field set.
type Object = map[string]any

// Store commits owner writes with the deletion marker and hold authority in the transaction.
type Store interface {
	Check(context.Context, apix.Call, string, bool) error
	Channel(context.Context, apix.Call, string, *int) error
	Chunk(context.Context, apix.Call, time.Time, int64, []byte) error
	Prompts(context.Context, apix.Call) ([]Object, error)
}

// Diagnostics checks both account rollout and database TTL readiness.
type Diagnostics interface {
	Enrolled(context.Context, apix.Call, string) (bool, error)
	RetentionReady(context.Context, apix.Call) error
}

// Storage owns fenced GCS uploads and DSAR assembly and signing. Preview never signs.
type Storage interface {
	Upload(context.Context, apix.Call, []byte) (string, error)
	Export(context.Context, apix.Call, Action, ExportOptions) (Object, error)
}

// Jobs owns Cloud Tasks dispatch and scheduler entrypoints, keyed by Call.Operation.
type Jobs interface {
	Feedback(context.Context, apix.Call, time.Time) (Feedback, error)
	Lifecycle(context.Context, apix.Call, Lifecycle) (Counts, error)
	Canary(context.Context, apix.Call) (Object, error)
	Drain(context.Context, apix.Call, Tick) ([]string, error)
	ReviewSweep(context.Context, apix.Call) (Object, error)
	Retry(context.Context, apix.Call) (Object, error)
}

// Tick describes an authenticated scheduler invocation.
type Tick struct {
	Caller, ScheduledAt string
	RetryCount          int
}

// Lifecycle is a bounded owner-specific run.
type Lifecycle struct {
	UID, RunID  string
	EvaluatedAt time.Time
	Limit       int
}

// Counts records the worker's idempotent transition outcomes.
type Counts struct {
	Created, Existing, Skipped int
	SkippedIDs                 []string
}

// Feedback contains only the daily receipt.
type Feedback struct {
	Date          string
	TotalNegative int
	Truncated     bool
}

// Reports owns bounded projections and the submission lease transaction.
type Reports interface {
	NonActive(context.Context, apix.Call, string, string, []string) (Object, error)
	OwnerRuns(context.Context, apix.Call, int) (Object, error)
	Submit(context.Context, apix.Call, Submission) (Object, error)
}

// Submission identifies one release receipt.
type Submission struct {
	Platform string    `json:"platform"`
	Version  string    `json:"version"`
	Code     *string   `json:"version_code"`
	At       time.Time `json:"submitted_at"`
}

// Action separates authenticated principal, asserted operator and target.
type Action struct {
	Digest, Note                                                                      string
	ID, Command, UID, Principal, Ticket, Actor, Reason, Agent, Approval, Conversation string
	Apply, Consent                                                                    bool
}

// Audit persists intent before access and outcome before returning any data.
type Audit interface {
	Start(context.Context, apix.Call, Action) (string, error)
	Finish(context.Context, apix.Call, string, Outcome) error
}

// Outcome contains the content-free fields written after an audited command.
type Outcome struct {
	Summary       Object
	ErrorType     string
	Before, After *string
}

// Inspections only resolves identities and projects lifecycle metadata.
type Inspections interface {
	Transcription(context.Context, apix.Call, string, time.Time) (Object, error)
	Resolve(context.Context, apix.Call, string) (string, error)
	Trace(context.Context, apix.Call, string, time.Time, time.Time, int) ([]Object, error)
}

// CustomerStore reads the selected account and compares the observed credit before changing one grant.
type CustomerStore interface {
	DeletionPending(context.Context, apix.Call, string) (bool, error)
	LegalHolds(context.Context, apix.Call) ([]Object, error)
	Dossier(context.Context, apix.Call, string) (Object, error)
	HeldUploads(context.Context, apix.Call, string, string) ([]Object, error)
	CapHolds(context.Context, apix.Call, string, []string) ([]Object, error)
}

// BalanceStore reads the plan, monthly consumption and parked units on the same data plane.
type BalanceStore interface {
	ValidPlan(context.Context, apix.Call, string, time.Time) (string, error)
	Usage(context.Context, apix.Call, string, time.Time, string) (*int64, error)
	Parked(context.Context, apix.Call, string, string) (Object, error)
	Credit(context.Context, apix.Call, string) (any, bool, error)
	Grant(context.Context, apix.Call, string, string, Object, time.Time) error
	Revoke(context.Context, apix.Call, string, string, string) error
}

// Support supplies the remaining operator projections.
type Support interface {
	Conversation(context.Context, apix.Call, string, string) (Object, error)
}

// Commands owns authoritative CLI operations. Apply must recheck fences atomically.
type Commands interface {
	Holds(context.Context, apix.Call, Action, bool, string) (Object, error)
	Uploads(context.Context, apix.Call, Action, CancelOptions) (Object, error)
}

// CreditOptions holds grant, revoke or status arguments.
type CreditOptions struct {
	Hours     *float64 `json:"hours"`
	Seconds   *int     `json:"seconds"`
	Days      int      `json:"expires_days"`
	Partial   bool     `json:"allow_partial"`
	Namespace string   `json:"namespace"`
	GrantID   string   `json:"grant_id"`
}

// CancelOptions binds bulk cancellation to the reviewed count.
type CancelOptions struct {
	Jobs     []string `json:"job_ids"`
	All      bool     `json:"all_legacy"`
	Expected *int     `json:"expected_count"`
}

// ExportOptions bounds the lifetime of a signed export.
type ExportOptions struct {
	Note  string `json:"approval_note_id"`
	Audio bool   `json:"audio"`
	Days  int    `json:"url_days"`
}
