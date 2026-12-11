package edge

import (
	"context"
	"maps"

	"github.com/BasedHardware/omi/backend-go/internal/api/edge/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Wire types: the JSON this unit sends, written from the Python response models. Domain
// types carry no JSON tags; the encode functions below are the only translation.

type statusWire struct {
	Status string `json:"status"`
}

type retiredWire struct {
	Error string `json:"error"`
}

type feedWire struct {
	SchemaVersion int        `json:"schema_version"`
	Enabled       bool       `json:"enabled"`
	Items         []struct{} `json:"items"`
	NextCursor    string     `json:"next_cursor"`
	HasMore       bool       `json:"has_more"`
	ServerTime    string     `json:"server_time"`
}

type outcomeWire struct {
	ItemID   string `json:"item_id"`
	Recorded bool   `json:"recorded"`
	Acted24h bool   `json:"acted_24h"`
	Negative bool   `json:"negative"`
}

type flagWire struct {
	Key         string  `json:"key"`
	Enabled     bool    `json:"enabled"`
	Variant     *string `json:"variant"`
	PayloadJSON *string `json:"payload_json"`
}

type flagsWire struct {
	Version *int64     `json:"version"`
	Flags   []flagWire `json:"flags"`
}

type topicWire struct {
	ID            string `json:"id,omitempty"`
	Topic         string `json:"topic"`
	MemoriesCount int    `json:"memories_count"`
}

type categoryWire struct {
	ID        string      `json:"id"`
	Category  string      `json:"category"`
	Type      string      `json:"type,omitempty"`
	CreatedAt string      `json:"created_at,omitempty"`
	Topics    []topicWire `json:"topics"`
}

// nothing is the request or response of a route that carries none.
type nothing struct{}

func decodeNothing(apix.Input) (nothing, *apix.Error) { return nothing{}, nil }

func encodeNothing(nothing) apix.Output { return apix.Output{} }

func encodeHealth(nothing) apix.Output {
	return apix.Output{Body: statusWire{Status: "ok"}}
}

type validationIssue struct {
	Type    string         `json:"type"`
	Loc     []any          `json:"loc"`
	Msg     string         `json:"msg"`
	Input   any            `json:"input"`
	Context map[string]any `json:"ctx,omitempty"`
}

// invalid includes the constraint context FastAPI returns with validation errors.
func invalid(errs []rules.FieldError) *apix.Error {
	issues := make([]validationIssue, len(errs))
	for i, e := range errs {
		issues[i] = validationIssue{Type: e.Type, Loc: e.Loc, Msg: e.Msg, Input: e.Input, Context: e.Context}
	}
	return &apix.Error{Status: 422, Reason: apix.ReasonInvalidRequest, Detail: issues}
}

func encodeFeed(serverTime string) apix.Output {
	return apix.Output{Body: feedWire{SchemaVersion: 1, Items: []struct{}{}, ServerTime: serverTime}}
}

func encodeOutcome(itemID string) apix.Output {
	return apix.Output{Body: outcomeWire{ItemID: itemID}}
}

func optional(s string) *string {
	if s == "" {
		return nil
	}
	return &s
}

func encodeFlags(a flagsAnswer) apix.Output {
	wire := flagsWire{Flags: make([]flagWire, len(a.flags))}
	if a.state == rules.SnapshotLive {
		wire.Version = &a.version
	}
	for i, flag := range a.flags {
		wire.Flags[i] = flagWire{
			Key: flag.Key, Enabled: flag.Enabled,
			Variant: optional(flag.Variant), PayloadJSON: optional(flag.Payload),
		}
	}
	// A degraded answer is still a 200. Its reason (flagsReason) reaches the request metric
	// once apix.Output can carry one: docs/ports/edge/requests/apix-output-reason.md.
	return apix.Output{Body: wire}
}

func encodeTrends(categories []trendAnswer) apix.Output {
	wire := make([]categoryWire, len(categories))
	for i, c := range categories {
		topics := make([]topicWire, len(c.topics))
		for j, topic := range c.topics {
			topics[j] = topicWire{ID: topic.ID, Topic: topic.Topic, MemoriesCount: topic.Memories}
		}
		wire[i] = categoryWire{
			ID: c.category.ID, Category: c.category.Category, Type: c.category.Type,
			CreatedAt: c.category.CreatedAt, Topics: topics,
		}
	}
	return apix.Output{Body: wire}
}

// raw sends bytes that are not JSON. Output.Body is always marshalled, so the bytes go
// through Stream: docs/ports/edge/requests/apix-raw-body.md asks for a plain form.
func raw(contentType string, body []byte, header map[string]string) apix.Output {
	out := map[string]string{"Content-Type": contentType}
	maps.Copy(out, header)
	return apix.Output{Header: out, Stream: func(_ context.Context, w apix.StreamWriter) error {
		_, err := w.Write(body)
		return err
	}}
}

func encodeMap(image mapImage) apix.Output {
	return raw("image/png", image.png, map[string]string{"Cache-Control": "private, max-age=86400"})
}

func encodeMetrics(m exposition) apix.Output { return raw(m.contentType, m.body, nil) }
