package pipelinehttp

import (
	"context"
	"errors"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

var (
	// ErrMissing indicates a missing mutation target.
	ErrMissing = errors.New("conversation missing")
	// ErrLocked indicates a paid plan lock.
	ErrLocked = errors.New("conversation locked")
	// ErrCursor indicates an unusable continuation.
	ErrCursor = errors.New("invalid task cursor")
)

func (p Ports) userCall(ctx context.Context, c apix.Call, path string, b Object, in apix.Input) (apix.Output, error) {
	switch path {
	case user + "task-presence":
		a := list(b["conversation_ids"])
		if len(a) == 0 || len(a) > 100 {
			return apix.Output{}, invalid(b, "conversation_ids")
		}
		var ids []string
		seen := map[string]bool{}
		for _, v := range a {
			if !id(v) {
				return apix.Output{}, invalid(b, "conversation_ids")
			}
			if !seen[str(v)] {
				ids = append(ids, str(v))
				seen[str(v)] = true
			}
		}
		presence, err := p.Store.Presence(ctx, c, ids)
		if err != nil {
			return apix.Output{}, &apix.Error{Status: 503, Reason: unavailable, Detail: "Task presence is temporarily unavailable. Please retry."}
		}
		return response(200, Object{"presence": presence}), nil
	case user + "with-tasks/page":
		req, err := page(b)
		if err != nil {
			return apix.Output{}, err
		}
		out, err := p.Store.Page(ctx, c, req)
		if errors.Is(err, ErrCursor) {
			return detail(400, "Invalid task-filter cursor. Refresh this list."), nil
		}
		if err != nil {
			return apix.Output{}, &apix.Error{Status: 503, Reason: unavailable, Detail: "Conversations with tasks are temporarily unavailable. Please retry."}
		}
		return response(200, out), nil
	default:
		return p.mutate(ctx, c, b, in.Path("conversation_id"))
	}
}

func page(b Object) (Page, error) {
	q := Page{Query: str(b["query"]), Cursor: str(b["cursor"]), Limit: 25, Start: timestamp(b["start_date"]), End: timestamp(b["end_date"])}
	for k, n := range map[string]int{"query": 2000, "cursor": 4096, "folder_id": 128} {
		if v, exists := b[k]; exists && (v != nil || k == "query") {
			s, ok := v.(string)
			if !ok || length(v) > n {
				return q, invalid(b, k)
			}
			if k == "folder_id" {
				q.Folder = &s
			}
		}
	}
	return filters(q, b)
}

func filters(q Page, b Object) (Page, error) {
	if v, ok := b["limit"]; ok {
		if !integer(v, 1, 100) {
			return q, invalid(b, "limit")
		}
		q.Limit = int(num(v))
	}
	if b["starred"] != nil {
		v, ok := b["starred"].(bool)
		if !ok {
			return q, invalid(b, "starred")
		}
		q.Starred = &v
	}
	if v, ok := b["include_discarded"]; ok {
		flag, valid := v.(bool)
		if !valid {
			return q, invalid(b, "include_discarded")
		}
		q.Discarded = flag
	}
	if b["start_date"] != nil && q.Start.IsZero() {
		return q, invalid(b, "start_date")
	}
	if b["end_date"] != nil && (q.End.IsZero() || q.Start.After(q.End)) {
		return q, invalid(b, "end_date")
	}
	return q, nil
}

func (p Ports) mutate(ctx context.Context, c apix.Call, b Object, cid string) (apix.Output, error) {
	if !id(cid) {
		return detail(404, "Conversation not found"), nil
	}
	if !only(b, "client_mutation_id", "operation", "base_revision") || !matches(b["client_mutation_id"], "^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$") {
		return apix.Output{}, invalid(b, "client_mutation_id")
	}
	m := Mutation{ID: str(b["client_mutation_id"]), ConversationID: cid, Base: timestamp(b["base_revision"]), Operation: object(b["operation"])}
	if m.Base.IsZero() {
		return apix.Output{}, invalid(b, "base_revision")
	}
	op := m.Operation
	_, boolean := op["starred"].(bool)
	title := op["type"] == "set_title" && length(op["title"]) > 0 && length(op["title"]) <= 256
	if len(op) != 2 || !title && (op["type"] != "set_starred" || !boolean) {
		return apix.Output{}, invalid(b, "operation")
	}
	out, err := p.Store.Mutate(ctx, c, m)
	switch {
	case errors.Is(err, ErrMissing):
		return detail(404, "Conversation not found"), nil
	case errors.Is(err, ErrLocked):
		return detail(402, "A paid plan is required to access this conversation."), nil
	case err != nil:
		return apix.Output{}, &apix.Error{Status: 503, Reason: unavailable, Detail: "Conversation mutation acknowledgement unavailable"}
	case out["status"] == "conflict":
		return response(409, out), nil
	default:
		return response(200, out), nil
	}
}
