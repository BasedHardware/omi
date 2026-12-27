package apidreplay

import (
	"context"
	"strings"
	"testing"
)

type invalidator interface {
	Begin(context.Context, string) func(context.Context, bool)
}
type concurrentEdit struct {
	invalidator
	apply func(string)
}

func (e concurrentEdit) Begin(ctx context.Context, uid string) func(context.Context, bool) {
	release := e.invalidator.Begin(ctx, uid)
	return func(ctx context.Context, ok bool) {
		release(ctx, ok)
		if ok {
			e.apply(uid)
		}
	}
}

// Use a separate emulator writer at the same boundary as task_edits.py.
// Its writes appear in the state comparison, outside the request read meter.
func editAfterCommit(t *testing.T, e env, items invalidator) invalidator {
	t.Helper()
	edit := e.Variables["PARITY_TASK_EDIT"]
	if edit == "" {
		return items
	}
	return concurrentEdit{items, func(uid string) {
		id := e.Variables["PARITY_TASK_ID"]
		if id == "" {
			id = "a"
		}
		name := e.emulator.documents + "/users/" + uid + "/"
		if strings.HasPrefix(edit, "stream-") {
			name += "workstreams/w"
		} else {
			name += "action_items/" + id
		}
		fields := map[string]any{}
		switch edit {
		case "stream-delete":
			e.emulator.call(t, ":commit", map[string]any{"writes": []any{map[string]string{"delete": name}}})
			return
		case "stream-invalid":
			fields["unexpected"] = map[string]bool{"booleanValue": true}
		case "stream-close":
			fields["status"] = map[string]string{"stringValue": "completed"}
		case "stream-edit":
			fields["current_state_summary"] = map[string]string{"stringValue": "Edited"}
		case "delete":
			fields["deleted"] = map[string]bool{"booleanValue": true}
		case "complete":
			fields["completed"] = map[string]bool{"booleanValue": true}
			fields["status"] = map[string]string{"stringValue": "completed"}
		case "edit":
			fields["description"] = map[string]string{"stringValue": "Edited"}
			fields["due_at"] = map[string]string{"timestampValue": "2027-01-01T00:00:00Z"}
		default:
			t.Fatal("unknown concurrent edit")
		}
		var mask []string
		for k := range fields {
			mask = append(mask, k)
		}
		write := map[string]any{"update": map[string]any{"name": name, "fields": fields}, "updateMask": map[string]any{"fieldPaths": mask}, "currentDocument": map[string]bool{"exists": true}}
		e.emulator.call(t, ":commit", map[string]any{"writes": []any{write}})
	}}
}
