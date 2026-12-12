package pinecone

import (
	"context"
	"errors"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/api/actionitems"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

const actionsNamespace = "ns4"

// Embed obtains a dense vector with the caller's operation identity.
type Embed func(ctx context.Context, operation, text string) ([]float64, error)

// Actions implements semantic search and the guarded vector effects index.
type Actions struct {
	client *Client
	clock  clock.Clock
	embed  Embed
}

var _ actionitems.Search = (*Actions)(nil)

// NewActions binds an index to an embedding source without selecting a provider.
func NewActions(c *Client, clk clock.Clock, embed Embed) (*Actions, error) {
	if c == nil || clk == nil || embed == nil {
		return nil, errors.New("pinecone: missing action dependency")
	}
	return &Actions{c, clk, embed}, nil
}

// Search mirrors Python's input clipping, owner filter and score floor.
func (a *Actions) Search(ctx context.Context, call apix.Call, query string, limit int) ([]string, error) {
	if err := call.Err(); err != nil {
		return nil, err
	}
	text := []rune(strings.TrimSpace(query))
	if len(text) == 0 {
		return []string{}, nil
	}
	values, err := a.embed(ctx, call.Operation("action-search"), string(text[:min(len(text), 8000)]))
	if err != nil {
		return nil, err
	}
	matches, err := a.client.Query(ctx, actionsNamespace, values, limit, map[string]any{"uid": call.Tenant()}, true)
	if err != nil {
		return nil, err
	}
	ids := make([]string, 0, len(matches))
	for _, m := range matches {
		id, ok := m.Metadata["action_item_id"].(string)
		if ok && m.Score >= 0.3 && id != "" && m.Metadata["uid"] == call.Tenant() {
			ids = append(ids, id)
		}
	}
	return ids, nil
}

// Reconcile uses stable owner-prefixed IDs for retries of a guarded job.
func (a *Actions) Reconcile(ctx context.Context, g queue.Guarded, changes []actionitems.VectorChange) error {
	if err := g.Err(); err != nil {
		return err
	}
	for _, change := range changes {
		if err := a.apply(ctx, g.Tenant(), g.Operation("action-vector-"+change.ID), change); err != nil {
			return err
		}
	}
	return nil
}

func (a *Actions) apply(ctx context.Context, owner, op string, change actionitems.VectorChange) error {
	id := owner + "-ai-" + change.ID
	if change.Delete {
		return a.client.DeleteIDs(ctx, actionsNamespace, []string{id})
	}
	values, err := a.embed(ctx, op, change.Description)
	if err != nil {
		return err
	}
	return a.client.Upsert(ctx, actionsNamespace, []Vector{{ID: id, Values: values, Metadata: map[string]any{
		"uid": owner, "action_item_id": change.ID, "created_at": a.clock.Now().Unix(),
	}}})
}
