package workstreams

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

const reasonAttentionMissing apix.Reason = "attention_item_missing"

// ErrAttentionMissing reports that the owner's attention row does not exist.
var ErrAttentionMissing = errors.New("attention item missing")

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
			if errors.Is(err, ErrAttentionMissing) {
				err = &apix.Error{Status: 404, Reason: reasonAttentionMissing, Detail: "Attention item not found"}
			}
			return struct{}{}, err
		}, func(struct{}) apix.Output { return apix.Output{Status: 204} }),
	}
}

// AttentionItem is the client projection of a summary failure.
type AttentionItem struct {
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
	Enabled bool            `json:"enabled"`
	Items   []AttentionItem `json:"items"`
	Unseen  int             `json:"unseen_count"`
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
				return attentionPage{Enabled: true, Items: items, Unseen: unseen}, err
			}, jsonResponse[attentionPage])},
		{Method: "POST", Pattern: "/v1/attention-items/seen", Policy: focusPolicy(128 << 10), Handle: apix.Typed(decodeSeen,
			func(ctx context.Context, call apix.Call, selection SeenSelection) (struct{}, error) {
				return struct{}{}, store.MarkAttentionSeen(ctx, call, selection)
			}, func(struct{}) apix.Output { return apix.Output{Status: 204} })},
	}
}

func decodeSeen(in apix.Input) (SeenSelection, *apix.Error) {
	result := SeenSelection{IDs: []string{}}
	if err := json.Unmarshal(in.Body, &result); err != nil || bytes.Equal(bytes.TrimSpace(in.Body), []byte("null")) {
		return SeenSelection{}, apix.BadJSON(0)
	}
	if result.IDs == nil {
		return SeenSelection{}, validationError("list_type", "body", "ids", nil)
	}
	if len(result.IDs) > 100 {
		return SeenSelection{}, validationError("too_long", "body", "ids", result.IDs)
	}
	return result, nil
}
