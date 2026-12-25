package pipelinehttp

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"strconv"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// issue is one FastAPI validation entry, in Pydantic's key order. ctx holds numbers and
// objects, which apix.Issue cannot carry.
type issue struct {
	Type  string `json:"type"`
	Loc   []any  `json:"loc"`
	Msg   string `json:"msg"`
	Input any    `json:"input"`
	Ctx   Object `json:"ctx,omitempty"`
}

func rejected(issues ...issue) error {
	return &apix.Error{Status: 422, Reason: apix.ReasonInvalidRequest, Detail: issues}
}

// presenceIDs validates a body as ConversationTaskPresenceRequest does in
// backend/models/conversation_tasks.py, with the error bodies FastAPI sends. The shell has
// already answered a body that is not JSON.
func presenceIDs(raw []byte) ([]string, error) {
	var body any
	decoder := json.NewDecoder(bytes.NewReader(raw))
	decoder.UseNumber()
	if len(bytes.TrimSpace(raw)) > 0 && decoder.Decode(&body) != nil {
		return nil, apix.BadJSON(0)
	}
	if body == nil {
		return nil, rejected(issue{Type: "missing", Loc: []any{"body"}, Msg: "Field required"})
	}
	b, ok := body.(map[string]any)
	if !ok {
		return nil, rejected(issue{Type: "model_attributes_type", Loc: []any{"body"}, Msg: "Input should be a valid dictionary or object to extract fields from", Input: body})
	}
	field := []any{"body", "conversation_ids"}
	v, ok := b["conversation_ids"]
	if !ok {
		return nil, rejected(issue{Type: "missing", Loc: field, Msg: "Field required", Input: b})
	}
	a, ok := v.([]any)
	switch {
	case !ok:
		return nil, rejected(issue{Type: "list_type", Loc: field, Msg: "Input should be a valid list", Input: v})
	case len(a) > 100:
		return nil, rejected(issue{Type: "too_long", Loc: field, Msg: "List should have at most 100 items after validation, not " + strconv.Itoa(len(a)), Input: a,
			Ctx: Object{"field_type": "List", "max_length": 100, "actual_length": len(a)}})
	}
	var issues []issue
	for i, item := range a {
		if _, text := item.(string); !text {
			issues = append(issues, issue{Type: "string_type", Loc: []any{"body", "conversation_ids", i}, Msg: "Input should be a valid string", Input: item})
		}
	}
	switch {
	case issues != nil:
		return nil, rejected(issues...)
	case len(a) == 0:
		return nil, rejected(issue{Type: "too_short", Loc: field, Msg: "List should have at least 1 item after validation, not 0", Input: a,
			Ctx: Object{"field_type": "List", "min_length": 1, "actual_length": 0}})
	}
	var ids []string
	seen := map[string]bool{}
	for _, item := range a {
		if !id(item) {
			return nil, rejected(issue{Type: "value_error", Loc: field, Msg: "Value error, invalid conversation id", Input: a, Ctx: Object{"error": Object{}}})
		}
		if !seen[str(item)] {
			ids = append(ids, str(item))
			seen[str(item)] = true
		}
	}
	return ids, nil
}

// ErrDeleting tags a store's deletion-fence refusal so the shell answers it with the
// account-deletion response Python's auth dependency sends.
var ErrDeleting = errors.New("pipelinehttp: owner is deleting")

func (p Ports) presence(ctx context.Context, c apix.Call, raw []byte) (apix.Output, error) {
	ids, err := presenceIDs(raw)
	if err != nil {
		return apix.Output{}, err
	}
	presence, err := p.Store.Presence(ctx, c, ids)
	if errors.Is(err, ErrDeleting) {
		return apix.Output{}, err
	}
	if err != nil {
		return apix.Output{}, &apix.Error{Status: 503, Reason: unavailable, Detail: "Task presence is temporarily unavailable. Please retry."}
	}
	return response(200, Object{"presence": presence}), nil
}
