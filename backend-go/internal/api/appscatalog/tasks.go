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
	Start, End, DueStart, DueEnd any
}

// TaskStore reads the requested page and its source markers together.
type TaskStore interface {
	Tasks(context.Context, apix.Call) ([]map[string]any, error)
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

// TaskDates parses date filters. Report any error only after the capability check.
func TaskDates(in apix.Input, opts *TaskQuery) error {
	q := query{in: in}
	for i, f := range []struct {
		name  string
		field *any
	}{
		{"start_date", &opts.Start}, {"end_date", &opts.End}, {"due_start_date", &opts.DueStart}, {"due_end_date", &opts.DueEnd},
	} {
		value, ok := q.last(f.name)
		if !ok {
			continue
		}
		if value == "" {
			// FastAPI retains an explicitly empty date as the empty string.
			*f.field = value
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
		*f.field = at
	}
	return nil
}

func taskWire(row map[string]any) (map[string]any, bool) {
	description, ok := row["description"].(string)
	if !ok && (!Present(row["is_locked"]) || Present(row["description"])) {
		return nil, false
	}
	if Present(row["is_locked"]) && len([]rune(description)) > 70 {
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
func TaskUnit(store TaskStore) apix.Unit {
	p := policy(true, apix.EffectPureRead)
	p.Auth = []apix.AuthClass{apix.AuthDevAPIKey}
	p.Surface = apix.SurfaceDeveloperAPI
	p.DataDomain = apix.DomainActionItems
	handler := func(ctx context.Context, c apix.Call, in apix.Input) (apix.Output, error) {
		if c.Principal().Class != apix.AuthDevAPIKey || c.Principal().RateKey != in.Path("app_id")+":"+c.Tenant() {
			return apix.Output{}, refusal(403, apix.ReasonForbidden, "Invalid API key")
		}
		rows, err := store.Tasks(ctx, c)
		if err != nil {
			return apix.Output{}, err
		}
		return visibleTasks(rows)
	}
	return apix.Unit{Name: "app-tasks", Reasons: Reasons(), Routes: []apix.Route{{Method: "GET", Pattern: "/v2/integrations/{app_id}/tasks", Policy: p, Handle: handler}}}
}

func visibleTasks(rows []map[string]any) (apix.Output, error) {
	tasks := make([]map[string]any, 0, len(rows))
	for _, row := range rows {
		// Python takes len() before the per-row validation guard.
		if Present(row["is_locked"]) && Present(row["description"]) {
			switch row["description"].(type) {
			case string, []any, map[string]any:
			default:
				return apix.Output{}, internalRefusal(reasonManagedMalformed)
			}
		}
		if item, valid := taskWire(row); valid {
			tasks = append(tasks, item)
		}
	}
	return apix.Output{Body: map[string]any{"tasks": tasks}}, nil
}
