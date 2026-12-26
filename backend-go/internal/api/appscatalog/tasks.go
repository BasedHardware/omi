package appscatalog

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// TaskQuery is the integration route's window and date filters.
type TaskQuery struct {
	Limit, Offset                int
	ConversationID               *string
	Completed                    *bool
	Start, End, DueStart, DueEnd *time.Time
}

// ListTasks reads a page in the action-item service's product order.
type ListTasks func(context.Context, apix.Call, TaskQuery) ([]map[string]any, error)

// TaskStore checks the installed grant and source tombstones.
type TaskStore interface {
	RequireRead(context.Context, apix.Call, string, string) error
	DeletedSources(context.Context, apix.Call, []string) (map[string]bool, error)
}

// TaskParams validates query parameters before the app-key check, as FastAPI does.
func TaskParams(in apix.Input) (TaskQuery, *apix.Error) {
	q := query{in: in}
	if _, ok := q.last("uid"); !ok {
		q.add(apix.Issue{Type: "missing", Loc: []any{"query", "uid"}, Msg: "Field required"})
	}
	opts := TaskQuery{Limit: q.whole("limit", 100, rules.Limit(1), rules.Limit(1000)), Offset: q.whole("offset", 0, rules.Limit(0), rules.Bound{}), Completed: q.flag("completed"), ConversationID: q.text("conversation_id")}
	return opts, q.refusal()
}

func taskDates(in apix.Input, opts *TaskQuery) error {
	q := query{in: in}
	for i, f := range []struct {
		name  string
		field **time.Time
	}{
		{"start_date", &opts.Start}, {"end_date", &opts.End}, {"due_start_date", &opts.DueStart}, {"due_end_date", &opts.DueEnd},
	} {
		value, ok := q.last(f.name)
		if !ok || value == "" {
			continue
		}
		parsed, valid := rules.ParseStamp(value)
		if !valid {
			return refusal(400, apix.ReasonInvalidRequest, "Invalid "+f.name+" format. Use ISO format (YYYY-MM-DDTHH:MM:SS.sssZ) or YYYY-MM-DD")
		}
		at := parsed.At.UTC()
		if len(value) == 10 && i%2 == 1 {
			at = at.Add(24*time.Hour - time.Microsecond)
		}
		*f.field = &at
	}
	return nil
}

func taskWire(row map[string]any) (map[string]any, bool) {
	description, ok := row["description"].(string)
	if !ok {
		return nil, false
	}
	if present(row["is_locked"]) && len([]rune(description)) > 70 {
		description = string([]rune(description)[:70]) + "..."
	}
	completed, ok := asBool(row["completed"])
	if !ok {
		return nil, false
	}
	out := map[string]any{"id": row["id"], "description": description, "completed": completed}
	if row["conversation_id"] != nil {
		out["conversation_id"] = row["conversation_id"]
	}
	for _, key := range []string{"created_at", "updated_at", "due_at", "completed_at"} {
		if row[key] == nil {
			continue
		}
		when, valid := rules.ParseStamp(row[key])
		if !valid {
			return nil, false
		}
		out[key] = rules.Stamp{At: when.At.UTC()}.String()
	}
	return out, true
}

// TaskUnit applies source deletion after paging, before projecting the locked preview.
func TaskUnit(store TaskStore, list ListTasks) apix.Unit {
	p := policy(true, apix.EffectPureRead)
	p.Auth = []apix.AuthClass{apix.AuthDevAPIKey}
	p.Surface = apix.SurfaceDeveloperAPI
	p.DataDomain = apix.DomainActionItems
	handler := func(ctx context.Context, c apix.Call, in apix.Input) (apix.Output, error) {
		opts, invalid := TaskParams(in)
		if invalid != nil {
			return apix.Output{}, invalid
		}
		if err := store.RequireRead(ctx, c, in.Path("app_id"), "tasks"); err != nil {
			return apix.Output{}, refused(err)
		}
		if err := taskDates(in, &opts); err != nil {
			return apix.Output{}, err
		}
		rows, err := list(ctx, c, opts)
		if err != nil {
			return apix.Output{}, err
		}
		return visibleTasks(ctx, c, store, rows)
	}
	return apix.Unit{Name: "app-tasks", Reasons: Reasons(), Routes: []apix.Route{{Method: "GET", Pattern: "/v2/integrations/{app_id}/tasks", Policy: p, Handle: handler}}}
}

func visibleTasks(ctx context.Context, c apix.Call, store TaskStore, rows []map[string]any) (apix.Output, error) {
	var sources []string
	for _, row := range rows {
		if row["conversation_id"] == nil {
			continue
		}
		id, ok := row["conversation_id"].(string)
		if !ok || id == "" {
			return apix.Output{}, internalRefusal(ReasonRecordMalformed)
		}
		sources = append(sources, id)
	}
	deleted, err := store.DeletedSources(ctx, c, sources)
	if err != nil {
		return apix.Output{}, refusal(503, apix.ReasonGateUnavailable, "Action items temporarily unavailable")
	}
	tasks := make([]map[string]any, 0, len(rows))
	for _, row := range rows {
		if id, ok := row["conversation_id"].(string); ok && deleted[id] {
			continue
		}
		if item, valid := taskWire(row); valid {
			tasks = append(tasks, item)
		}
	}
	return apix.Output{Body: map[string]any{"tasks": tasks}}, nil
}
