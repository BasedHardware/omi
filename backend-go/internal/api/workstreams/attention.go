package workstreams

import (
	"context"
	"encoding/json"
	"errors"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

const reasonAttentionMissing apix.Reason = "attention_item_missing"

// ErrAttentionMissing reports that the owner's attention row does not exist.
var ErrAttentionMissing = errors.New("attention item missing")

// ErrAttentionVisibility indicates that source markers could not be verified.
var ErrAttentionVisibility = errors.New("attention markers unavailable")

// AttentionStore mutates the owner's processing attention ledger.
type AttentionStore interface {
	ListAttention(context.Context, apix.Call, bool, int) ([]AttentionItem, error)
	MarkAttentionSeen(context.Context, apix.Call, SeenSelection) error
	DismissAttention(context.Context, apix.Call, string) error
}

func dismissAttention(store AttentionStore) apix.Route {
	return apix.Route{
		Method: "POST", Pattern: "/v1/attention-items/{item_id}/dismiss", Policy: focusPolicy(apix.BodyNone),
		Handle: apix.Typed(func(in apix.Input) (string, *apix.Error) {
			return in.Path("item_id"), nil
		}, func(ctx context.Context, call apix.Call, id string) (struct{}, error) {
			err := store.DismissAttention(ctx, call, id)
			if errors.Is(err, ErrAttentionVisibility) {
				err = &apix.Error{Status: 503, Reason: reasonAttentionVisibility, Header: map[string]string{"Retry-After": "2"}, Detail: map[string]string{"code": "conversation_processing_retryable", "message": "Conversation processing is temporarily unavailable. Please retry."}}
			} else if errors.Is(err, ErrAttentionMissing) {
				err = &apix.Error{Status: 404, Reason: reasonAttentionMissing, Detail: "Attention item not found"}
			}
			return struct{}{}, err
		}, func(struct{}) apix.Output { return apix.Output{Status: 204} }),
	}
}

// AttentionItem is the client projection of a summary failure.
type AttentionItem struct {
	StoredID       string         `json:"-" firestore:"-"` // Legacy conversation ID for deletion checks.
	ID             string         `json:"id" firestore:"id"`
	Kind           string         `json:"kind" firestore:"kind"`
	ConversationID string         `json:"conversation_id" firestore:"conversation_id"`
	Title          *string        `json:"title" firestore:"title"`
	StartedAt      *time.Time     `json:"started_at" firestore:"started_at"`
	Duration       float64        `json:"duration_seconds" firestore:"duration_seconds"`
	Failure        string         `json:"failure_code" firestore:"failure_code"`
	Retryable      bool           `json:"retryable" firestore:"retryable"`
	CreatedAt      time.Time      `json:"created_at" firestore:"created_at"`
	Seen           bool           `json:"seen" firestore:"seen"`
	Retry          AttentionRetry `json:"retry" firestore:"retry"`
}

// AttentionRetry describes the current Python-owned retry claim.
type AttentionRetry struct {
	State       string  `json:"state" firestore:"state"`
	OperationID *string `json:"operation_id" firestore:"operation_id"`
}

// SeenSelection names explicit ledger rows or selects the full active ledger.
type SeenSelection struct {
	IDs []string `json:"ids"`
	All bool     `json:"all"`
}

type attentionPage struct {
	Incomplete bool            `json:"incomplete,omitempty"`
	Enabled    bool            `json:"enabled"`
	Items      []AttentionItem `json:"items"`
	Unseen     int             `json:"unseen_count"`
}

func attentionRoutes(store AttentionStore) []apix.Route {
	return []apix.Route{
		dismissAttention(store),
		{Method: "GET", Pattern: "/v1/attention-items", Policy: focusPolicy(apix.BodyNone), Handle: apix.Typed(
			func(apix.Input) (struct{}, *apix.Error) { return struct{}{}, nil },
			func(ctx context.Context, call apix.Call, _ struct{}) (attentionPage, error) {
				items, err := store.ListAttention(ctx, call, true, 0)
				unseen := 0
				for _, item := range items {
					if !item.Seen {
						unseen++
					}
				}
				partial := errors.Is(err, ErrAttentionVisibility)
				if partial {
					err = nil
				}
				return attentionPage{Enabled: true, Items: items, Unseen: unseen, Incomplete: partial}, err
			}, attentionResponse)},
		{Method: "POST", Pattern: "/v1/attention-items/seen", Policy: focusPolicy(128 << 10), Handle: apix.Typed(decodeSeen,
			func(ctx context.Context, call apix.Call, selection SeenSelection) (struct{}, error) {
				return struct{}{}, store.MarkAttentionSeen(ctx, call, selection)
			}, func(struct{}) apix.Output { return apix.Output{Status: 204} })},
	}
}

func attentionResponse(page attentionPage) apix.Output {
	out := jsonResponse(page)
	if page.Incomplete {
		out.Header = map[string]string{"Cache-Control": "no-store"}
	}
	return out
}

func decodeSeen(in apix.Input) (SeenSelection, *apix.Error) {
	d, refused := requestBody(in.Body)
	if refused != nil {
		return SeenSelection{}, refused
	}
	// SeenRequest ignores unknown keys. A case-insensitive match on "all"
	// would turn an ignored field into a ledger-wide mutation.
	result := SeenSelection{IDs: []string{}}
	if raw, present := d.payload["ids"]; present {
		ids, ok := raw.([]any)
		switch {
		case !ok:
			d.add("ids", "list_type", "Input should be a valid list")
		case len(ids) > 100:
			d.add("ids", "too_long", "List should have at most 100 items after validation")
		default:
			for i, value := range ids {
				id, ok := value.(string)
				if !ok {
					d.issues = append(d.issues, apix.Issue{Type: "string_type", Loc: []any{"body", "ids", i}, Msg: "Input should be a valid string", Input: value})
					continue
				}
				result.IDs = append(result.IDs, id)
			}
		}
	}
	if raw, present := d.payload["all"]; present {
		result.All = seenAll(d, raw)
	}
	if err := d.finish(); err != nil {
		return SeenSelection{}, err
	}
	return result, nil
}

func seenAll(d *bodyDecoder, raw any) bool {
	switch v := raw.(type) {
	case bool:
		return v
	case json.Number:
		if n, err := v.Float64(); err == nil && (n == 0 || n == 1) {
			return n == 1
		}
	case string:
		switch strings.ToLower(v) {
		case "true", "1", "t", "y", "yes", "on":
			return true
		case "false", "0", "f", "n", "no", "off":
			return false
		}
	default:
		d.add("all", "bool_type", "Input should be a valid boolean")
		return false
	}
	d.add("all", "bool_parsing", "Input should be a valid boolean, unable to interpret input")
	return false
}
