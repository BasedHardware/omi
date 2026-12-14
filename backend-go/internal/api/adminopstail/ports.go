package adminopstail

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// Config is a snapshot supplied at composition time.
type Config struct {
	ReleaseSHA, ReviewToken                                    string
	DreamEnabled, ChunkEnabled, HalfHourDisabled, DecayEnabled bool
	QuietPeriod                                                time.Duration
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
	Commands    Commands
	Audit       Audit
	Diagnostics Diagnostics
}

// Object is an already projected JSON response or Firestore field set.
type Object = map[string]any

// Store commits owner writes with the deletion marker and hold authority in the transaction.
type Store interface {
	Check(context.Context, apix.Call, string, bool) error
	FairUse(context.Context, apix.Call, string, string, Object) error
	Channel(context.Context, apix.Call, string, *int) error
	Chunk(context.Context, apix.Call, int64, []byte) error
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
	Census(context.Context, apix.Call, float64, float64) (Object, error)
	Explain(context.Context, apix.Call, string, string) (Object, error)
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
	Finish(context.Context, apix.Call, string, bool) error
}

// Support supplies bounded operator projections. Trace must be metadata only.
type Support interface {
	Resolve(context.Context, apix.Call, string) (string, error)
	Dossier(context.Context, apix.Call, string) (Object, error)
	Section(context.Context, apix.Call, string, string) (Object, error)
	Trace(context.Context, apix.Call, string, time.Time, time.Time, int) ([]Object, error)
	Conversation(context.Context, apix.Call, string, string) (Object, error)
	Retention(context.Context, apix.Call, string, string, string) (Object, error)
}

// Commands owns authoritative CLI operations. Apply must recheck fences atomically.
type Commands interface {
	Holds(context.Context, apix.Call, Action, bool, string) (Object, error)
	Credits(context.Context, apix.Call, Action, CreditOptions) (Object, error)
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
