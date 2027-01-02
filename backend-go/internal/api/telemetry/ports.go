package telemetry

import (
	"context"
	"errors"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/telemetry/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Errors an adapter returns for the cases a handler answers by name. An owner who is being
// deleted is not one of them: the adapter returns the store's own error for that and the
// shell answers with the gate's response.
var (
	// ErrUnavailable is a store or limiter that could not answer.
	ErrUnavailable = errors.New("telemetry: store unavailable")
	// ErrExists is a create for a document that is already there.
	ErrExists = errors.New("telemetry: document exists")
	// ErrConflict is an idempotency key reused for a different event.
	ErrConflict = errors.New("telemetry: idempotency key reused")
	// ErrBindingUnavailable is a recording-session binding that could not be read.
	ErrBindingUnavailable = errors.New("telemetry: recording binding unavailable")
)

// BatchResult is what accepting one batch did.
type BatchResult struct {
	// Conflict means an event id was stored with another payload; nothing but the rate
	// window was written.
	Conflict  bool
	Accepted  int
	Duplicate int
}

// Batches accepts a client-telemetry batch.
type Batches interface {
	// Accept decides and writes one batch for the call's tenant in one fenced transaction,
	// with rules.PlanBatch as the decision. A refusal the contract names (rate limit, a day
	// outside retention, a full aggregate document) is a *rules.ContractError.
	Accept(ctx context.Context, call apix.Call, batch rules.Batch, now time.Time) (BatchResult, error)
}

// Aggregates reads the stored aggregates for the admin feed.
type Aggregates interface {
	// Days loads each day's summary with its shard documents; a day with no summary is
	// left out.
	Days(ctx context.Context, call apix.Call, days []string) (map[string]rules.QueryDay, error)
	// Roster reads the channel roster for exactly these actors. With no actors it reads
	// nothing and reports a seeded, empty roster.
	Roster(ctx context.Context, call apix.Call, actors []string) (rules.Roster, error)
}

// Purged counts what one retention pass deleted.
type Purged struct {
	Dedup        int
	Observations int
	Attempts     int
}

// Operations are the cron-invoked maintenance writes.
type Operations interface {
	// SealDay rechecks rules.SealCheck against the day read in the sealing transaction and
	// writes rules.Seal. A refusal is a *rules.ContractError.
	SealDay(ctx context.Context, call apix.Call, day string, now time.Time) (*rules.Day, error)
	// PurgeExpired deletes a bounded number of expired dedup, observation and attempt documents.
	PurgeExpired(ctx context.Context, call apix.Call, now time.Time) (Purged, error)
	// Enroll writes one roster entry.
	Enroll(ctx context.Context, call apix.Call, entry rules.Enrollment, now time.Time) error
}

// FleetAdmission is the fleet limiter's answer.
type FleetAdmission struct {
	Allowed bool
	// RetryAfter is the seconds until the window resets.
	RetryAfter int
}

// FleetLimiter spends one of the caller's twelve fleet beacons per hour.
type FleetLimiter interface {
	// Reserve counts one beacon for the call's tenant. An error means the limiter could not
	// answer, and the route refuses.
	Reserve(ctx context.Context, call apix.Call) (FleetAdmission, error)
}

// IngestResult is the closed label of the client-telemetry ingest counter.
type IngestResult string

// The ingest results (backend/utils/client_telemetry_metrics.py). "forbidden" is not here:
// a refused admin key is the shell's to count.
const (
	IngestAccepted    IngestResult = "accepted"
	IngestInvalid     IngestResult = "invalid"
	IngestTooLarge    IngestResult = "too_large"
	IngestConflict    IngestResult = "conflict"
	IngestRateLimited IngestResult = "rate_limited"
	IngestUnavailable IngestResult = "unavailable"
	IngestTruncated   IngestResult = "truncated"
	IngestStale       IngestResult = "stale"
	IngestSealed      IngestResult = "sealed"
	IngestPurged      IngestResult = "purged"
	IngestEnrolled    IngestResult = "enrolled"
)

// IngestResults lists every ingest result once.
func IngestResults() []IngestResult {
	return []IngestResult{
		IngestAccepted, IngestInvalid, IngestTooLarge, IngestConflict, IngestRateLimited, IngestUnavailable,
		IngestTruncated, IngestStale, IngestSealed, IngestPurged, IngestEnrolled,
	}
}

// Metrics are the unit's process-local series. No method leaves the process; every label
// value comes from a closed set.
type Metrics interface {
	Ingest(result IngestResult)
	FleetRejected(reason rules.FleetReason)
	// FleetAccepted adds a validated beacon. buildBand is rules.FleetBuildBand's value.
	FleetAccepted(summary rules.FleetSummary, buildBand string)
	// HomeRows raises the owner's peak of visible Home rows for the UTC day of now.
	HomeRows(owner string, rowCount int, now time.Time)
	// ServedEmpty counts a store fault that was answered as an empty announcement list.
	ServedEmpty()
}

// FeedbackReceipt is a stored feedback event.
type FeedbackReceipt struct {
	EventID string
	Created bool
	// Record is the event as stored and ProductAppBuild its build label, for the product
	// event that follows a first creation.
	Record          rules.FeedbackRecord
	ProductAppBuild string
}

// Feedback stores mobile feedback.
type Feedback interface {
	// Submit reads the target (the caller's recording binding and conversation), decides
	// with rules.ResolveFeedbackTarget and creates the event once, all in one fenced
	// transaction. A target the caller does not have is a refusal, not an error.
	Submit(ctx context.Context, call apix.Call, request rules.FeedbackRequest, headers rules.FeedbackClientHeaders, now time.Time) (FeedbackReceipt, *rules.FeedbackRefusal, error)
}

// FeedbackActivity records the authenticated client's activity before handler validation.
type FeedbackActivity func(ctx context.Context, call apix.Call, platform, deviceHash, version string)

// ProductEvents sends product analytics.
type ProductEvents interface {
	// FeedbackSubmitted sends "Product Feedback Submitted" once, best effort. It never
	// fails the request; the adapter counts the outcome.
	FeedbackSubmitted(ctx context.Context, call apix.Call, receipt FeedbackReceipt)
}

// CSAT reads the CSAT configuration and stores ratings.
type CSAT interface {
	// Config is the product configuration; defaults when there is none or it cannot be read.
	Config(ctx context.Context, call apix.Call) rules.CSATConfig
	// Rate creates the caller's one rating for the platform. created false means one was
	// already there; its id is returned.
	Rate(ctx context.Context, call apix.Call, request rules.CSATRatingRequest, now time.Time) (id string, created bool, err error)
}

// Preferences stores email preferences.
type Preferences interface {
	// OptOut marks the call's tenant as opted out of lifecycle email. It writes only to a
	// user document that exists.
	OptOut(ctx context.Context, call apix.Call, now time.Time) error
}

// Announcements reads announcements and stores dismissals.
type Announcements interface {
	// Changelogs are the active changelogs, in query order.
	Changelogs(ctx context.Context, call apix.Call) ([]rules.Announcement, error)
	// Features are the active features whose versionField equals version.
	Features(ctx context.Context, call apix.Call, versionField, version string) ([]rules.Announcement, error)
	// General are the active general announcements.
	General(ctx context.Context, call apix.Call) ([]rules.Announcement, error)
	// Pending are every active announcement and the ids the call's tenant dismissed.
	Pending(ctx context.Context, call apix.Call) (active []rules.Announcement, dismissed map[string]bool, err error)
	// Dismiss records a dismissal for the call's tenant. Without allowMissing the
	// announcement must exist; found false means it does not and nothing was written.
	Dismiss(ctx context.Context, call apix.Call, id string, ctaClicked, allowMissing bool, now time.Time) (found bool, err error)
}

// AnnouncementAdmin is the admin view of the announcements collection.
type AnnouncementAdmin interface {
	// List returns announcements, optionally of one type and only active ones.
	List(ctx context.Context, call apix.Call, kind string, activeOnly bool) ([]rules.Announcement, error)
	Get(ctx context.Context, call apix.Call, id string) (rules.Announcement, bool, error)
	// Create writes a new document; ErrExists when the id is taken.
	Create(ctx context.Context, call apix.Call, announcement rules.Announcement) error
	// Update applies fields and returns the document as it then is; found false when there
	// is none.
	Update(ctx context.Context, call apix.Call, id string, fields map[string]any) (rules.Announcement, bool, error)
	// Delete deactivates (soft) or removes the document; found false when there is none.
	Delete(ctx context.Context, call apix.Call, id string, soft bool) (bool, error)
}

// NoticeRule is the maintenance-notice flag rule as it applies to one caller.
type NoticeRule struct {
	// Admits is true when the rule is on for the caller; Payload is then its payload.
	Admits  bool
	Payload string
	// RulePayload is the rule's payload whoever the caller is; the dismiss route accepts
	// its notice id.
	RulePayload string
}

// Notices reads the maintenance-notice rule from the flag store.
type Notices interface {
	Rule(ctx context.Context, call apix.Call) (NoticeRule, error)
}
