package workstreams

import (
	"context"
	"errors"
	"math"
	"slices"
	"strings"
	"time"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

const (
	reasonWorkflowMissing  apix.Reason = "workflow_resource_missing"
	reasonWorkflowConflict apix.Reason = "workflow_conflict"
	reasonBlankID          apix.Reason = "workflow_blank_id"
)

// ErrMalformedJournal identifies stored data that cannot be used by a workflow mutation.
var ErrMalformedJournal = errors.New("invalid stored workstream journal")

// ErrWorkflowMissing reports a missing workflow resource.
var ErrWorkflowMissing = errors.New("workflow resource missing")

// ErrWorkflowConflict reports incompatible generation or replay content.
var ErrWorkflowConflict = errors.New("workflow conflict")

// EventProposal contains the journal fields provided by a caller.
type EventProposal struct {
	Kind        string        `json:"kind" firestore:"kind"`
	Summary     string        `json:"summary" firestore:"summary"`
	Evidence    []EvidenceRef `json:"evidence_refs" firestore:"evidence_refs"`
	Sensitivity string        `json:"sensitivity" firestore:"sensitivity"`
}

// EvidenceRef identifies public or device-local evidence.
type EvidenceRef struct {
	Kind        string   `json:"kind" firestore:"kind"`
	ID          string   `json:"id" firestore:"id"`
	Version     *string  `json:"version" firestore:"version"`
	Scope       string   `json:"scope" firestore:"scope"`
	DeviceID    *string  `json:"device_id" firestore:"device_id"`
	ExcerptHash *string  `json:"excerpt_hash" firestore:"excerpt_hash"`
	SegmentIDs  []string `json:"transcript_segment_ids" firestore:"transcript_segment_ids"`
	Start       *float64 `json:"start_seconds" firestore:"start_seconds"`
	End         *float64 `json:"end_seconds" firestore:"end_seconds"`
}

// Event is a stored journal row and its wire projection.
type Event struct {
	EventProposal
	ID           string    `json:"event_id" firestore:"event_id"`
	WorkstreamID string    `json:"workstream_id" firestore:"workstream_id"`
	Sequence     int64     `json:"sequence" firestore:"sequence"`
	CreatedAt    time.Time `json:"created_at" firestore:"created_at"`
}

// EventAppend is a generation-scoped journal mutation.
type EventAppend struct {
	WorkstreamID string
	Key          string
	Generation   int64
	Proposal     EventProposal
}

// EventPage is a bounded sequence window.
type EventPage struct {
	WorkstreamID string
	After        int64
	Limit        int
}

// EventStore reads and appends owner-scoped journal rows.
type EventStore interface {
	AppendEvent(context.Context, apix.Call, EventAppend) (Event, error)
	ListEvents(context.Context, apix.Call, EventPage) ([]Event, error)
}

func eventRoutes(store EventStore) []apix.Route {
	const pattern = "/v1/workstreams/{workstream_id}/events"
	write := workflowWritePolicy()
	read := readPolicy()
	read.DataDomain = apix.DomainActionItems
	return []apix.Route{
		{Method: "POST", Pattern: pattern, Policy: write, Handle: apix.Typed(decodeEvent,
			func(ctx context.Context, call apix.Call, in EventAppend) (Event, error) {
				event, err := store.AppendEvent(ctx, call, in)
				return event, workflowError(err)
			}, jsonResponse[Event])},
		{Method: "GET", Pattern: pattern, Policy: read, Handle: apix.Typed(decodeEventPage, store.ListEvents, jsonResponse[[]Event])},
	}
}

func workflowError(err error) error {
	switch {
	case errors.Is(err, ErrMalformedJournal):
		return &apix.Error{Status: 500, Reason: apix.ReasonUnknown, Detail: "An internal server error occurred"}
	case errors.Is(err, ErrWorkflowMissing):
		return &apix.Error{Status: 404, Reason: reasonWorkflowMissing, Detail: "Workflow resource not found"}
	case errors.Is(err, ErrWorkflowConflict):
		return &apix.Error{Status: 409, Reason: reasonWorkflowConflict, Detail: "Workflow operation conflicts with current state"}
	default:
		return err
	}
}

func workflowID(in apix.Input, field string) (string, *apix.Error) {
	id := strings.TrimSpace(in.Path(field))
	if id == "" {
		return "", &apix.Error{Status: 400, Reason: reasonBlankID, Detail: field + " must not be empty or whitespace"}
	}
	return id, nil
}

func decodeEvent(in apix.Input) (EventAppend, *apix.Error) {
	mutation, refused := decodeMutation(in)
	if refused != nil {
		return EventAppend{}, refused
	}
	d, refused := requestBody(in.Body)
	if refused != nil {
		return EventAppend{}, refused
	}
	proposal := EventProposal{
		Kind: d.enum("kind", eventKinds(), ""), Summary: d.requiredText("summary", 1, 2000),
		Evidence: d.evidence(), Sensitivity: d.enum("sensitivity", eventSensitivities(), "normal"),
	}
	d.extras("kind", "summary", "evidence_refs", "sensitivity")
	if err := d.finish(); err != nil {
		return EventAppend{}, err
	}
	return EventAppend{WorkstreamID: mutation.WorkstreamID, Key: mutation.Key, Generation: mutation.Generation, Proposal: proposal}, nil
}

func decodeEventPage(in apix.Input) (EventPage, *apix.Error) {
	id, refused := workflowID(in, "workstream_id")
	if refused != nil {
		return EventPage{}, refused
	}
	page := EventPage{WorkstreamID: id, Limit: 100}
	var issues []apix.Issue
	if values := in.Query("after_sequence"); len(values) > 0 {
		number, issue := queryInteger(in, "after_sequence", 0, math.MaxInt64)
		if issue != nil {
			issues = append(issues, *issue)
		}
		page.After = number
	}
	if values := in.Query("limit"); len(values) > 0 {
		number, issue := queryInteger(in, "limit", 1, 500)
		if issue != nil {
			issues = append(issues, *issue)
		}
		page.Limit = int(number)
	}
	if len(issues) > 0 {
		return EventPage{}, apix.Invalid(issues...)
	}
	return page, nil
}

func eventKinds() []string {
	return []string{"user_note", "conversation", "message", "screen_observation", "task_change", "decision", "agent_update", "artifact_version", "external_update", "system"}
}

func eventSensitivities() []string { return []string{"normal", "sensitive", "restricted"} }

func (p EventProposal) invalidField() string {
	switch {
	case !slices.Contains(eventKinds(), p.Kind):
		return "kind"
	case p.Summary == "" || utf8.RuneCountInString(p.Summary) > 2000:
		return "summary"
	case !slices.Contains(eventSensitivities(), p.Sensitivity):
		return "sensitivity"
	case p.Evidence == nil || len(p.Evidence) > 50:
		return "evidence_refs"
	}
	for _, e := range p.Evidence {
		if !e.valid() {
			return "evidence_refs"
		}
	}
	return ""
}

// Valid checks whether the stored row can be presented through the event API.
func (e Event) Valid() bool {
	return stableID(e.ID) && stableID(e.WorkstreamID) && e.Sequence > 0 && !e.CreatedAt.IsZero() && e.invalidField() == ""
}

func (e EvidenceRef) valid() bool {
	if !slices.Contains([]string{"conversation", "memory_item", "workstream_event", "artifact", "chat_message", "local_screen", "external"}, e.Kind) ||
		!stableID(e.ID) || e.Version != nil && utf8.RuneCountInString(*e.Version) > 128 {
		return false
	}
	if !e.validScope() || !e.validRange() {
		return false
	}
	if e.ExcerptHash != nil && (len(*e.ExcerptHash) != 64 || strings.ContainsFunc(*e.ExcerptHash, func(r rune) bool {
		return !strings.ContainsRune("0123456789abcdef", r)
	})) {
		return false
	}
	return !slices.ContainsFunc(e.SegmentIDs, func(id string) bool { return !stableID(id) })
}

func (e EvidenceRef) validScope() bool {
	switch e.Scope {
	case "canonical":
		return e.DeviceID == nil && e.Kind != "local_screen"
	case "device_local":
		return e.DeviceID != nil && stableID(*e.DeviceID)
	default:
		return false
	}
}

func (e EvidenceRef) validRange() bool {
	return (e.Start == nil || *e.Start >= 0) && (e.End == nil || *e.End >= 0) && (e.Start == nil || e.End == nil || *e.Start <= *e.End)
}

func stableID(id string) bool {
	const alnum = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789"
	return len(id) >= 1 && len(id) <= 128 && strings.ContainsRune(alnum, rune(id[0])) &&
		!strings.ContainsFunc(id[1:], func(r rune) bool { return !strings.ContainsRune(alnum+"._:-", r) })
}
