package review

import (
	"context"
	"encoding/json"
	"errors"
	"math/big"
	"regexp"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Capture describes the original lines still visible on one journal source.
type Capture struct {
	Cut bool
	// Removed tells a cut by a removed recording from a card that cannot be verified.
	Removed bool
	// Keeps reports whether every correction still has its line. moved says that lines may have
	// changed places since.
	Keeps func(corrections []map[string]any, moved bool) bool
}

// ChangesReader pages the owner journal in a deletion-fenced snapshot.
type ChangesReader interface {
	Changes(context.Context, apix.Call, string) (ChangesPage, error)
}

// SpacesReader separates directory authorization from the cell snapshot.
type SpacesReader interface {
	SpaceRoute(context.Context, apix.Call) (cell string, activeOwner bool, err error)
	SpaceChanges(context.Context, apix.Call, *big.Int, int) (SpaceChangesPage, error)
}

// ChangesPage preserves the physical page boundary even when rows are hidden.
type ChangesPage struct {
	Changes    []Change `json:"changes"`
	NextCursor *string  `json:"next_cursor"`
}

// Change is the released Review journal wire shape.
type Change struct {
	ID        string         `json:"change_id"`
	Kind      string         `json:"kind"`
	Title     string         `json:"title"`
	Reason    *string        `json:"reason"`
	Snippet   *string        `json:"snippet"`
	EditKind  *string        `json:"edit_kind"`
	Before    *string        `json:"before"`
	After     *string        `json:"after"`
	Context   *ChangeContext `json:"context"`
	Refs      []ChangeRef    `json:"refs"`
	CreatedAt string         `json:"created_at"`
	Undone    bool           `json:"undone"`
	Diff      *ChangeDiff    `json:"diff,omitempty"`
}

// ChangeRef names an entity associated with the change.
type ChangeRef struct {
	Type  string `json:"type"`
	ID    string `json:"id"`
	Label string `json:"label"`
}

// ChangeContext is the persisted spelling context.
type ChangeContext struct {
	ConversationTitle string          `json:"conversation_title"`
	ConversationDate  *string         `json:"conversation_date"`
	Segments          []ChangeSegment `json:"segments"`
	MainIndex         int             `json:"main_index"`
	QuoteStart        *int            `json:"quote_start"`
	QuoteEnd          *int            `json:"quote_end"`
}

// ChangeSegment is a released spelling context segment.
type ChangeSegment struct {
	Text         string  `json:"text"`
	SpeakerLabel *string `json:"speaker_label"`
	IsUser       bool    `json:"is_user"`
}

// ChangeDiff is a bounded before/after excerpt. Missing diff fields are omitted.
type ChangeDiff struct {
	TargetLabel     *string `json:"target_label,omitempty"`
	Field           *string `json:"field,omitempty"`
	Before          *string `json:"before,omitempty"`
	After           *string `json:"after,omitempty"`
	ContextBefore   *string `json:"context_before,omitempty"`
	ContextAfter    *string `json:"context_after,omitempty"`
	Occurrences     *int    `json:"occurrences,omitempty"`
	SourceTitle     *string `json:"source_title,omitempty"`
	SourceStartedAt *string `json:"source_started_at,omitempty"`
	GroupKey        *string `json:"group_key,omitempty"`
}

// SpaceChangesPage is the cell's current-state projection and sequence position.
type SpaceChangesPage struct {
	Entries    []SpaceChangeEntry `json:"entries"`
	Rows       []SpaceRow         `json:"rows"`
	NextCursor int64              `json:"next_cursor"`
	Head       int64              `json:"head"`
	Epoch      int64              `json:"epoch"`
}

// SpaceChangeEntry is the latest feed entry per address on this physical page.
type SpaceChangeEntry struct {
	Seq              int64   `json:"seq"`
	Entity           string  `json:"entity"`
	EntityID         string  `json:"entity_id"`
	Op               string  `json:"op"`
	Rev              int64   `json:"rev"`
	ActorUID         string  `json:"actor_uid"`
	ClientMutationID *string `json:"client_mutation_id"`
	TS               float64 `json:"ts"`
}

// SpaceRow is the current document for an address. JSONB retains the cell's
// reserved $bytes objects and arbitrary JSON integer precision.
type SpaceRow struct {
	Entity    string          `json:"entity"`
	EntityID  string          `json:"entity_id"`
	AuthorID  string          `json:"author_id"`
	Rev       int64           `json:"rev"`
	Doc       json.RawMessage `json:"doc"`
	UpdatedAt float64         `json:"updated_at"`
}

const (
	invalidChangeCursor  apix.Reason = "invalid_change_cursor"
	reviewGateBusy       apix.Reason = "account_gate_busy"
	spacesDisabled       apix.Reason = "spaces_sync_api_disabled"
	spaceNotFound        apix.Reason = "space_not_found"
	spaceNotCellServed   apix.Reason = "space_not_cell_served"
	directoryUnavailable apix.Reason = "directory_routing_unavailable"
	cellUnavailable      apix.Reason = "cell_space_unavailable"
	cellContention       apix.Reason = "cell_contention"
	resyncRequired       apix.Reason = "resync_required"
)

// InvalidChangeCursor is the refusal for a missing or expired review cursor.
func InvalidChangeCursor() *apix.Error {
	return &apix.Error{Status: 409, Reason: invalidChangeCursor, Detail: "Invalid change cursor"}
}

// ChangesGateBusy is the retryable refusal after an admitted call loses its read fence, or cannot
// read which conversations are deleted.
func ChangesGateBusy() *apix.Error {
	return &apix.Error{Status: 503, Reason: reviewGateBusy, Detail: string(reviewGateBusy), Header: map[string]string{"Retry-After": "2"}}
}

// CursorResyncError reports the cell snapshot's boundary and epoch.
type CursorResyncError struct {
	Ahead bool
	Bound int64
	Epoch int64
}

func (e *CursorResyncError) Error() string { return "spaces: cursor requires resync" }

// ErrCellContention is a retryable transaction failure from the cell.
var ErrCellContention = errors.New("spaces: cell transaction contention")

// ChangesUnit builds only the two staging routes. Serving registries must keep
// using Unit until the raw parity receipts are accepted.
func ChangesUnit(changes ChangesReader, spaces SpacesReader, reviewOn, spacesOn bool) apix.Unit {
	return apix.Unit{Name: "review", Reasons: Reasons(),
		Routes: []apix.Route{reviewChangesRoute(changes, reviewOn), spacesChangesRoute(spaces, spacesOn)}}
}

func feedPolicy(bucket string, maximum int, window time.Duration) apix.Policy {
	return apix.Policy{
		Effect: apix.EffectPureRead,
		Auth:   []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID}, Deletion: apix.GateEnforced,
		RateLimit: apix.RateLimit{Name: bucket, Subject: apix.SubjectUID, Max: maximum, Window: window, Outage: apix.OutageAllow},
		Timeout:   apix.TimeoutDefault, MaxBodyBytes: apix.BodyNone,
		Surface: apix.SurfaceFirstPartyApp, DataDomain: apix.DomainConversations,
	}
}

// Construct a refusal-only route so the shell does not authenticate or charge a disabled surface.
func disabledRoute(pattern string, refusal func() *apix.Error) apix.Route {
	policy := feedPolicy("none", 0, 0)
	policy.Auth, policy.Deletion, policy.RateLimit = []apix.AuthClass{apix.AuthNone}, apix.GateNone, apix.NoRateLimit()
	return apix.Route{Method: "GET", Pattern: pattern, Policy: policy, Handle: apix.Typed(
		func(apix.Input) (struct{}, *apix.Error) { return struct{}{}, nil },
		func(context.Context, apix.Call, struct{}) (struct{}, error) { return struct{}{}, refusal() },
		func(struct{}) apix.Output { return apix.Output{} },
	)}
}

func reviewChangesRoute(reader ChangesReader, enabled bool) apix.Route {
	const pattern = "/v1/review/changes"
	if !enabled {
		return disabledRoute(pattern, disabledError)
	}
	return apix.Route{Method: "GET", Pattern: pattern, Policy: feedPolicy("review:read", 120, time.Hour), Handle: apix.Typed(
		func(in apix.Input) (string, *apix.Error) {
			value := lastQuery(in, "cursor", "")
			if utf8.RuneCountInString(value) > 256 {
				return "", invalidQuery("cursor", "string_too_long", "String should have at most 256 characters", value,
					map[string]any{"max_length": 256})
			}
			return value, nil
		}, reader.Changes, func(page ChangesPage) apix.Output { return apix.Output{Body: page} },
	)}
}

type spaceChangesRequest struct {
	sid    string
	cursor *big.Int
	limit  int
}

func spacesChangesRoute(reader SpacesReader, enabled bool) apix.Route {
	const pattern = "/v1/spaces/{sid}/changes"
	if !enabled {
		return disabledRoute(pattern, func() *apix.Error { return unavailable(spacesDisabled, false) })
	}
	return apix.Route{Method: "GET", Pattern: pattern, Policy: feedPolicy("spaces:changes", 600, time.Minute), Handle: apix.Typed(
		spaceChangesDecoder(),
		func(ctx context.Context, call apix.Call, req spaceChangesRequest) (SpaceChangesPage, error) {
			if err := admitSpace(ctx, call, reader, req.sid); err != nil {
				return SpaceChangesPage{}, err
			}
			page, err := reader.SpaceChanges(ctx, call, req.cursor, req.limit)
			if err != nil {
				return SpaceChangesPage{}, cellRefusal(err)
			}
			return page, nil
		}, func(page SpaceChangesPage) apix.Output { return apix.Output{Body: page} },
	)}
}

func lastQuery(in apix.Input, name, fallback string) string {
	values := in.Query(name)
	if len(values) == 0 {
		return fallback
	}
	return values[len(values)-1]
}

func spaceChangesDecoder() func(apix.Input) (spaceChangesRequest, *apix.Error) {
	integer := regexp.MustCompile(`^[+-]?[0-9](?:_?[0-9])*(?:\.0+)?$`)
	return func(in apix.Input) (spaceChangesRequest, *apix.Error) {
		cursor, cursorIssue := queryInteger(integer, "cursor", lastQuery(in, "cursor", "0"), 0, 0)
		limit, limitIssue := queryInteger(integer, "limit", lastQuery(in, "limit", "200"), 1, 500)
		var issues []map[string]any
		for _, issue := range []map[string]any{cursorIssue, limitIssue} {
			if issue != nil {
				issues = append(issues, issue)
			}
		}
		if len(issues) != 0 {
			return spaceChangesRequest{}, &apix.Error{Status: 422, Reason: apix.ReasonInvalidRequest, Detail: issues}
		}
		return spaceChangesRequest{sid: in.Path("sid"), cursor: cursor, limit: int(limit.Int64())}, nil
	}
}

func queryInteger(integer *regexp.Regexp, field, raw string, low, high int64) (*big.Int, map[string]any) {
	value := strings.TrimSpace(raw)
	kind, msg := "int_parsing", "Input should be a valid integer, unable to parse string as an integer"
	var bounds map[string]int64
	matches := integer.MatchString(value)
	if len(value) > 4300 && matches {
		kind, msg = "int_parsing_size", "Unable to parse input string as an integer, exceeded maximum size"
	} else if matches {
		whole, _, _ := strings.Cut(value, ".")
		n, ok := new(big.Int).SetString(strings.ReplaceAll(whole, "_", ""), 10)
		switch {
		case !ok:
		case n.Cmp(big.NewInt(low)) < 0:
			kind, msg, bounds = "greater_than_equal", "Input should be greater than or equal to "+strconv.FormatInt(low, 10), map[string]int64{"ge": low}
		case high != 0 && n.Cmp(big.NewInt(high)) > 0:
			kind, msg, bounds = "less_than_equal", "Input should be less than or equal to "+strconv.FormatInt(high, 10), map[string]int64{"le": high}
		default:
			return n, nil
		}
	}
	issue := map[string]any{"type": kind, "msg": msg, "loc": []string{"query", field}, "input": raw}
	if bounds != nil {
		issue["ctx"] = bounds
	}
	return nil, issue
}

func admitSpace(ctx context.Context, call apix.Call, reader SpacesReader, sid string) error {
	if sid != call.Tenant() || !validSpaceID(sid) {
		return spaceMissing()
	}
	cell, owner, err := reader.SpaceRoute(ctx, call)
	switch {
	case err != nil:
		return unavailable(directoryUnavailable, true)
	case !owner:
		return spaceMissing()
	case cell == "firestore":
		return unavailable(spaceNotCellServed, false)
	case cell != "cell1":
		return unavailable(directoryUnavailable, true)
	default:
		return nil
	}
}

func validSpaceID(sid string) bool {
	if len(sid) == 0 || len(sid) > 128 {
		return false
	}
	for _, c := range sid {
		if (c < 'A' || c > 'Z') && (c < 'a' || c > 'z') && (c < '0' || c > '9') && !strings.ContainsRune("_.:@-", c) {
			return false
		}
	}
	return true
}

func spaceMissing() *apix.Error {
	return &apix.Error{Status: 404, Reason: spaceNotFound, Detail: "Space not found"}
}

func unavailable(code apix.Reason, retryable bool) *apix.Error {
	return &apix.Error{Status: 503, Reason: code, Detail: map[string]any{"code": code, "retryable": retryable}}
}

func cellRefusal(err error) *apix.Error {
	if boundary, ok := errors.AsType[*CursorResyncError](err); ok {
		detail := map[string]any{"code": resyncRequired, "epoch": boundary.Epoch}
		if boundary.Ahead {
			detail["reason"], detail["head"] = "cursor_ahead_of_head", boundary.Bound
		} else {
			detail["reason"], detail["floor"] = "cursor_below_floor", boundary.Bound
		}
		return &apix.Error{Status: 425, Reason: resyncRequired, Detail: detail}
	}
	if errors.Is(err, ErrCellContention) {
		return unavailable(cellContention, true)
	}
	return unavailable(cellUnavailable, true)
}
