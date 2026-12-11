// Package conversations exposes the staged tenant-fenced conversation read API.
package conversations

import (
	"context"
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
	// ErrSource reports an unsupported provenance constraint.
	ErrSource = errors.New("unsupported conversation source")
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
	ID                     *string `json:"id"`
	Text                   string  `json:"text"`
	OriginalText           *string `json:"original_text,omitempty"`
	Start                  float64 `json:"start"`
	End                    float64 `json:"end"`
	IsUser                 bool    `json:"is_user"`
	Speaker                string  `json:"speaker"`
	SpeakerID              int     `json:"speaker_id"`
	PersonID               *string `json:"person_id"`
	IdentityStatus         string  `json:"speaker_identity_status"`
	LabelSource            *string `json:"speaker_label_source"`
	MatchSource            *string `json:"speaker_match_source"`
	IDScope                *string `json:"speaker_id_scope"`
	Provider               *string `json:"stt_provider"`
	Translations           []any   `json:"translations"`
	SpeechProfileProcessed bool    `json:"speech_profile_processed"`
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

// Detail holds the supported view of a conversation.
type Detail struct {
	Recording, HomeHidden, Derived         *bool
	Language, Emoji, Category              *string
	Photos                                 []Photo
	AppResults                             []AppResult
	StoredTiming                           *Timing
	ID, Title, Overview                    string
	Source, Status, Protection, Visibility string
	CreatedAt, UpdatedAt                   time.Time
	StartedAt, FinishedAt                  *time.Time
	FolderID                               *string
	Discarded, Starred, Locked, Compressed bool
	Segments                               []Segment
}

// Reader supplies the conversation read projections.
type Reader interface {
	collectionReader
	mediaReader
	Detail(context.Context, apix.Call, DetailQuery) (Detail, error)
}

const (
	missing     apix.Reason = "conversation_missing"
	locked      apix.Reason = "conversation_locked"
	unavailable apix.Reason = "conversation_projection_unavailable"
	private     apix.Reason = "conversation_private"
)

// Unit binds the conversation routes to the shared HTTP shell.
func Unit(reader Reader, clk clock.Clock) apix.Unit {
	policy := apix.Policy{
		Effect:   apix.EffectPureRead,
		Auth:     []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID},
		Deletion: apix.GateEnforced, RateLimit: apix.NoRateLimit(),
		Timeout: apix.TimeoutDefault, MaxBodyBytes: apix.BodyNone,
		Surface: apix.SurfaceFirstPartyApp, DataDomain: apix.DomainConversations,
	}
	routes := append(collectionRoutes(reader, policy, clk), apix.Route{
		Method: "GET", Pattern: "/v1/conversations/{conversation_id}", Policy: policy,
		Handle: apix.Typed(decodeDetail, func(ctx context.Context, call apix.Call, query DetailQuery) (Detail, error) {
			query.Now = clk.Now()
			detail, err := reader.Detail(ctx, call, query)
			return detail, responseError(err)
		}, func(detail Detail) apix.Output {
			return apix.Output{Body: Render(detail)}
		}),
	})
	routes = append(routes, mediaRoutes(reader, policy)...)
	return apix.Unit{Name: "conversations", Reasons: Reasons(), Routes: routes}
}

func decodeDetail(in apix.Input) (DetailQuery, *apix.Error) {
	query := DetailQuery{ID: in.Path("conversation_id"), IncludeDiscarded: true, DefaultDiscarded: true}
	if values := in.Query("source"); len(values) > 0 {
		query.Source = new(values[len(values)-1])
	}
	if values := in.Query("include_discarded"); len(values) > 0 {
		query.DefaultDiscarded = false
		value := values[len(values)-1]
		switch strings.ToLower(value) {
		case "1", "true", "t", "yes", "y", "on":
		case "0", "false", "f", "no", "n", "off":
			query.IncludeDiscarded = false
		default:
			return query, apix.Invalid(apix.Issue{Loc: []any{"query", "include_discarded"}, Type: "bool_parsing", Msg: "Input should be a valid boolean, unable to interpret input", Input: value})
		}
	}
	return query, nil
}

// Reasons declares the unit-specific request outcomes.
func Reasons() []apix.Reason {
	return []apix.Reason{missing, locked, unavailable, invalidFilter, private}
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
	case errors.Is(err, ErrUnsupported):
		return &apix.Error{Status: 503, Reason: unavailable, Detail: "Conversation projection unavailable"}
	default:
		return err
	}
}
