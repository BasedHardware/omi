// Package conversations exposes the staged tenant-fenced conversation read API.
package conversations

import (
	"context"
	"encoding/json"
	"errors"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

var (
	// ErrMissing reports an excluded or absent row.
	ErrMissing = errors.New("conversation not found")
	// ErrLocked reports a row behind the stored entitlement.
	ErrLocked = errors.New("conversation locked")
	// ErrUnsupported reports a projection unavailable in the draft.
	ErrUnsupported = errors.New("conversation projection unavailable")
	// ErrPendingAudio marks a failed lookup of the synthetic processing row.
	ErrPendingAudio = errors.New("pending audio temporarily unavailable")
	// ErrSource reports an unsupported provenance constraint.
	ErrSource = errors.New("unsupported conversation source")
	// ErrRefused reports a row Python serves whose bytes Go cannot prove: the request answers
	// Python's retryable 503 instead of a guess. The adapter counts the reason.
	ErrRefused = errors.New("conversation read refused")
	// ErrPythonRaises reports a request Python answers 500 for: Go serves no row of it.
	ErrPythonRaises = errors.New("conversation read raises in Python")
	// ErrScanBudget is Python's own 503 for a filtered count past 10,000 hidden-layer rows.
	ErrScanBudget = errors.New("filtered conversation count exceeds scan budget")
)

// DetailQuery is a request for one owner conversation.
type DetailQuery struct {
	Now              time.Time
	DefaultDiscarded bool
	ID               string
	Source           *string
	IncludeDiscarded bool
}

// Segment is a supported transcript turn.
type Segment struct {
	ID                     *string    `json:"id"`
	Text                   string     `json:"text"`
	OriginalText           *string    `json:"original_text,omitempty"`
	Start                  apix.Float `json:"start"` // Python TranscriptSegment floats
	End                    apix.Float `json:"end"`
	IsUser                 bool       `json:"is_user"`
	Speaker                string     `json:"speaker"`
	SpeakerID              int        `json:"speaker_id"`
	PersonID               *string    `json:"person_id"`
	IdentityStatus         string     `json:"speaker_identity_status"`
	LabelSource            *string    `json:"speaker_label_source"`
	MatchSource            *string    `json:"speaker_match_source"`
	IDScope                *string    `json:"speaker_id_scope"`
	Provider               *string    `json:"stt_provider"`
	Translations           []any      `json:"translations"`
	SpeechProfileProcessed bool       `json:"speech_profile_processed"`
}

// AppResult is a rendered app result.
type AppResult struct {
	AppID   *string `json:"app_id" firestore:"app_id"`
	Content string  `json:"content" firestore:"content"`
}

// Timing carries explicit stored timestamps when a caller needs the unhydrated list view.
type Timing struct {
	Arrival, Start, End *time.Time
	Clock               *string
}

// Admission comes from the authenticated owner's current batch jobs.
type Admission string

// Transcription admission states on the conversation wire.
const (
	AllowanceHeld Admission = "allowance_held"
	Processing    Admission = "processing"
)

// Detail holds the supported view of a conversation.
type Detail struct {
	SummaryFailed                          bool
	SummaryRetryable                       *bool
	CaptureCoverage                        string
	ClientProcessing                       map[string]any
	Admission                              Admission
	Overdue, Transcribing, Noise           bool
	Recording, HomeHidden, Derived         *bool
	Language, Emoji, Category              *string
	Photos                                 []Photo
	AppResults                             []AppResult
	StoredTiming                           *Timing
	ID, Title, Overview                    string
	Sections, Events, ActionItems          []any
	Source, Status, Protection, Visibility string
	CreatedAt, UpdatedAt                   time.Time
	StartedAt, FinishedAt                  *time.Time
	FolderID                               *string
	Discarded, Starred, Locked, Compressed bool
	Segments                               []Segment
	// Stored holds wire fields copied from the document as Python serializes them.
	Stored map[string]any
}

// Reader supplies the conversation read projections.
type Reader interface {
	collectionReader
	mediaReader
	// DetailBody serves a detail status poll or source-constrained read through the
	// conversation read components, encoded as Python's response body.
	DetailBody(context.Context, apix.Call, DetailRead) (json.RawMessage, error)
}

// DetailRead is a detail request on a shape the unit serves (see detailShape).
type DetailRead struct {
	CanForwardDetail bool
	ID               string
	Source           *string
	IncludeDiscarded *bool // nil = omitted
	StatusPoll       bool
	Platform         string
	// Opens is v3_unopened.opened_by: the read is a GUI open. A phone marks every open with
	// X-Omi-Recording-Detail; without it, any client but iOS and Android opens.
	Opens bool
}

const (
	missing     apix.Reason = "conversation_missing"
	locked      apix.Reason = "conversation_locked"
	unavailable apix.Reason = "conversation_projection_unavailable"
	private     apix.Reason = "conversation_private"
	refused     apix.Reason = "conversation_read_refused"
	raises      apix.Reason = "conversation_read_python_raises"
	// scanBudget is Python's answer, not a Go refusal, so it has a reason of its own.
	scanBudget apix.Reason = "conversation_count_scan_budget"
)

// Unit binds the conversation routes to the shared HTTP shell.
func Unit(reader Reader, clk clock.Clock) apix.Unit {
	policy := apix.Policy{
		Effect:   apix.EffectMutation, // Python can persist paid lock recovery.
		Auth:     []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID},
		Deletion: apix.GateEnforced, RateLimit: apix.NoRateLimit(),
		Timeout: apix.TimeoutDefault, MaxBodyBytes: apix.BodyNone,
		Surface: apix.SurfaceFirstPartyApp, DataDomain: apix.DomainConversations,
	}
	// The detail read never heals a locked row or enriches a deferred one: it refuses those rows
	// (ErrUnsupported), so the route is a pure read.
	detail := policy
	detail.Effect = apix.EffectPureRead
	detail.Headers = []string{explicitOpenHeader, platformHeader, DetailFallbackHeader}
	routes := append(collectionRoutes(reader, policy, clk), apix.Route{
		Method: "GET", Pattern: "/v1/conversations/{conversation_id}", Policy: detail,
		Handle: apix.Typed(decodeDetail, func(ctx context.Context, call apix.Call, query DetailRead) (json.RawMessage, error) {
			body, err := reader.DetailBody(ctx, call, query)
			return body, responseError(err)
		}, func(body json.RawMessage) apix.Output {
			return apix.Output{Raw: body, Header: map[string]string{"Content-Type": "application/json"}}
		}),
	})
	routes = append(routes, mediaRoutes(reader, policy)...)
	return apix.Unit{Name: "conversations", Reasons: Reasons(), Routes: routes}
}

// DetailFallbackHeader routes the second hop to Python. It grants no authority.
const DetailFallbackHeader = "X-Omi-Apid-Fallback"

// explicitOpenHeader is the phone app's explicit open of a conversation (X-Omi-Recording-Detail: 1).
const explicitOpenHeader = "X-Omi-Recording-Detail"

// detailShape admits the status poll (status_poll=1, once) and the plain read (no status_poll),
// both without on-open translation, and the plain read only without X-Omi-Recording-Detail: 1.
// That header is the phone app's explicit open, which writes a first-open receipt and starts
// outline recovery (routers/conversations.py get_conversation_by_id), so it stays on Python by
// route rule; translation runs an LLM pass and writes. A plain read of a row Python would
// enrich is the store's refusal (enrichment_owed), decided from the row.
func detailShape(in apix.Input) (poll, ok bool) {
	if len(in.Query("include_translations")) != 0 || len(in.Query("translation_cursor")) != 0 {
		return false, false
	}
	switch values := in.Query("status_poll"); {
	case len(values) == 1 && values[0] == "1":
		return true, true
	case len(values) == 0:
		// Fail closed if a missing or stale LB guard sends our handoff back to Go.
		return false, in.Header(explicitOpenHeader) != "1" && in.Header(DetailFallbackHeader) == ""
	}
	return false, false
}

// ForwardableQuery names the detail query parameters a handoff to Python carries, once each and
// unchanged: the Mac app sends include_discarded and source. Anything else stays refused.
func ForwardableQuery(name string) bool { return name == "source" || name == "include_discarded" }

func forwardableQuery(in apix.Input) bool {
	if in.QueryNames == nil {
		return false
	}
	names, err := in.QueryNames()
	if err != nil {
		return false
	}
	for _, name := range names {
		if !ForwardableQuery(name) || len(in.Query(name)) != 1 {
			return false
		}
	}
	return true
}

func decodeDetail(in apix.Input) (DetailRead, *apix.Error) {
	query := DetailRead{ID: in.Path("conversation_id"), Platform: in.Header(platformHeader)}
	if value, ok := queryValue(in, "source"); ok {
		query.Source = &value
	}
	discarded, issue := queryBool(in, "include_discarded")
	if issue != nil {
		return DetailRead{}, issue
	}
	poll, ok := detailShape(in)
	if !ok {
		return DetailRead{}, &apix.Error{Status: 503, Reason: unavailable, Detail: "Conversation projection unavailable"}
	}
	query.IncludeDiscarded, query.StatusPoll = discarded, poll
	query.CanForwardDetail = in.CanForwardDetail && !poll && forwardableQuery(in)
	// ShapeReason builds an Input with no HeaderValues; its answer does not depend on Opens.
	if in.HeaderValues == nil {
		query.Opens = true
	} else if intent := in.HeaderValues(explicitOpenHeader); len(intent) > 0 {
		query.Opens = intent[0] == "1"
	} else {
		platform := strings.ToLower(strings.TrimSpace(query.Platform))
		query.Opens = platform != "ios" && platform != "android"
	}
	return query, nil
}

// Reasons declares the unit-specific request outcomes.
func Reasons() []apix.Reason {
	return []apix.Reason{missing, locked, unavailable, invalidFilter, private, refused, raises, scanBudget}
}

func responseError(err error) error {
	switch {
	case errors.Is(err, ErrPrivate):
		return &apix.Error{Status: 404, Reason: private, Detail: "Conversation is private"}
	case errors.Is(err, ErrSource):
		return badFilter("Only source=omi is supported for provenance-constrained detail reads")
	case errors.Is(err, ErrMissing):
		return &apix.Error{Status: 404, Reason: missing, Detail: "Conversation not found"}
	case errors.Is(err, ErrLocked):
		return &apix.Error{Status: 402, Reason: locked, Detail: "A paid plan is required to access this conversation."}
	case errors.Is(err, ErrScanBudget):
		return &apix.Error{Status: 503, Reason: scanBudget, Detail: "Filtered conversation count exceeds scan budget"}
	case errors.Is(err, ErrPendingAudio):
		return &apix.Error{Status: 503, Reason: refused, Detail: "Pending audio temporarily unavailable", Header: map[string]string{"Retry-After": "2"}}
	case errors.Is(err, ErrUnsupported):
		return &apix.Error{Status: 503, Reason: unavailable, Detail: "Conversation projection unavailable"}
	case errors.Is(err, ErrRefused):
		return &apix.Error{Status: 503, Reason: refused, Detail: "Conversation projection unavailable", Header: map[string]string{"Retry-After": "2"}}
	case errors.Is(err, ErrPythonRaises):
		// Starlette's ServerErrorMiddleware answer to an unhandled exception.
		return &apix.Error{Status: 500, Reason: raises, Raw: []byte("Internal Server Error"),
			Header: map[string]string{"Content-Type": "text/plain; charset=utf-8"}}
	default:
		return err
	}
}
