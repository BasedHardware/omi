// Package pinecone speaks the Pinecone index REST API.
package pinecone

import (
	"context"
	"encoding/json"
	"errors"

	"github.com/BasedHardware/omi/backend-go/internal/platform/cloudhttp"
)

// Client targets a single index host.
type Client struct {
	http *cloudhttp.Client
	key  string
}

// New binds an index and API key.
func New(endpoint cloudhttp.Config, key string) (*Client, error) {
	if key == "" {
		return nil, errors.New("pinecone: missing key")
	}
	c, err := cloudhttp.New(endpoint)
	if err != nil {
		return nil, err
	}
	return &Client{c, key}, nil
}

// Vector is a dense record with provider metadata.
type Vector struct {
	ID       string         `json:"id"`
	Values   []float64      `json:"values"`
	Metadata map[string]any `json:"metadata,omitempty"`
}

// Match preserves the provider's relevance order.
type Match struct {
	ID       string         `json:"id"`
	Score    float64        `json:"score"`
	Metadata map[string]any `json:"metadata"`
}

func (c *Client) post(ctx context.Context, path, namespace string, in map[string]any, out any) error {
	if namespace == "" {
		return errors.New("pinecone: missing namespace")
	}
	in["namespace"] = namespace
	data, err := c.http.JSON(ctx, cloudhttp.Request{Path: path, APIKey: c.key, Limit: 4 << 20}, in, 2<<20)
	if err != nil {
		return err
	}
	return json.Unmarshal(data, out)
}

// Upsert requires acknowledgement of the entire batch.
func (c *Client) Upsert(ctx context.Context, ns string, records []Vector) error {
	if len(records) == 0 {
		return errors.New("pinecone: empty upsert")
	}
	var ack struct {
		Count int `json:"upsertedCount"`
	}
	if err := c.post(ctx, "/vectors/upsert", ns, map[string]any{"vectors": records}, &ack); err != nil {
		return err
	}
	if ack.Count != len(records) {
		return errors.New("pinecone: incomplete upsert")
	}
	return nil
}

// Query accepts native filter operators including nested $and and $in.
func (c *Client) Query(ctx context.Context, ns string, values []float64, k int, filter map[string]any, metadata bool) ([]Match, error) {
	if k < 1 || len(values) == 0 {
		return nil, errors.New("pinecone: invalid query")
	}
	payload := map[string]any{"vector": values, "topK": k, "includeMetadata": metadata}
	if len(filter) > 0 {
		payload["filter"] = filter
	}
	var response struct {
		Matches []Match `json:"matches"`
	}
	if err := c.post(ctx, "/query", ns, payload, &response); err != nil {
		return nil, err
	}
	return response.Matches, nil
}

// DeleteIDs removes only the named records.
func (c *Client) DeleteIDs(ctx context.Context, ns string, ids []string) error {
	if len(ids) == 0 {
		return errors.New("pinecone: missing ids")
	}
	return c.post(ctx, "/vectors/delete", ns, map[string]any{"ids": ids}, &struct{}{})
}

// DeleteFilter refuses an unbounded deletion.
func (c *Client) DeleteFilter(ctx context.Context, ns string, filter map[string]any) error {
	if len(filter) == 0 {
		return errors.New("pinecone: missing filter")
	}
	return c.post(ctx, "/vectors/delete", ns, map[string]any{"filter": filter}, &struct{}{})
}
