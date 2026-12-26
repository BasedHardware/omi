package searchtoolsstore

import (
	"context"
	"fmt"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/searchtools"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/playback"
)

func location(tx *docstore.Tx, uid string) (*time.Location, error) {
	ref, err := docstore.Doc("users", uid)
	if err != nil {
		return nil, err
	}
	var user fields
	if _, err = tx.Get(ref, &user); err != nil {
		return nil, err
	}
	zone, e := time.LoadLocation(str(user["time_zone"]))
	if e != nil || zone == time.Local {
		zone = time.UTC
	}
	return zone, nil
}

func display(t time.Time, zone *time.Location) string {
	local := t.In(zone)
	label := zone.String()
	if zone != time.UTC {
		label += local.Format(" (UTC-07:00)")
	}
	return local.Format("Mon 2 Jan 2006, 15:04 ") + label
}

func parse(raw string) (time.Time, error) {
	if n := len(raw); n > 6 && raw[n-6] == ' ' {
		raw = raw[:n-6] + "+" + raw[n-5:]
	}
	return time.Parse(time.RFC3339Nano, raw)
}

// Save creates or updates one fenced task and then signals reminder delivery.
func (s Store) Save(ctx context.Context, c apix.Call, id string, b searchtools.Change) (string, error) {
	uid := c.Tenant()
	create := id == ""
	if create {
		id = c.Operation("create_action_item")
	}
	ref, err := docstore.Doc("users", uid, "action_items", id)
	if err != nil {
		return taskError("Invalid action item id.")
	}
	now := s.Clock.Now().UTC()
	var text string
	err = s.Docs.Fenced(ctx, c, uid, func(tx *docstore.Tx) error {
		zone, e := location(tx, uid)
		if e != nil {
			return e
		}
		if create {
			text, e = createTask(tx, uid, ref, b, now, zone)
		} else {
			text, e = updateTask(tx, ref, id, b, now, zone)
		}
		return e
	})
	if err == nil && strings.HasPrefix(text, "✅") && s.AfterTask != nil {
		s.AfterTask(ctx, c, id, create)
	}
	return text, err
}

func createTask(tx *docstore.Tx, uid string, ref docstore.Ref, b searchtools.Change, now time.Time, zone *time.Location) (string, error) {
	if b.Description == nil || strings.TrimSpace(*b.Description) == "" {
		return taskError("Description is required.")
	}
	desc := strings.TrimSpace(*b.Description)
	data := fields{"description": desc, "created_at": now, "updated_at": now, "deleted": false, "completed": false, "conversation_id": nil}
	if b.ConversationID != nil {
		cid := *b.ConversationID
		conv, err := docstore.Doc("users", uid, "conversations", cid)
		if err != nil {
			return taskError("Invalid conversation id.")
		}
		var row fields
		found, err := tx.Get(conv, &row)
		if err != nil {
			return "", err
		}
		if !found || row["deleted"] == true || row["recording"] == true || playback.Quarantined(row) {
			return fmt.Sprintf("Error: Conversation '%s' not found.", cid), nil
		}
		data["conversation_id"] = cid
	}
	text := "✅ Added: " + desc
	if b.Due != nil {
		due, err := parse(*b.Due)
		if err != nil {
			return taskError("Invalid due_at format: timezone-aware ISO date required")
		}
		if due.Before(now.Add(-24 * time.Hour)) {
			return fmt.Sprintf("Error: due_at '%s' is in the past. Current time is %s.", *b.Due, display(now, zone)), nil
		}
		data["due_at"] = due
		text += " (due " + display(due, zone) + ")"
	}
	return text, tx.Create(ref, data)
}

func updateTask(tx *docstore.Tx, ref docstore.Ref, id string, b searchtools.Change, now time.Time, zone *time.Location) (string, error) {
	var row fields
	found, err := tx.Get(ref, &row)
	if err != nil {
		return "", err
	}
	if !found || row["deleted"] == true {
		return fmt.Sprintf("Error: Action item '%s' not found.", id), nil
	}
	if row["is_locked"] == true {
		return taskError("A paid plan is required to modify this action item.")
	}
	data := fields{"updated_at": now}
	changes := []string{}
	if b.Completed != nil {
		data["completed"] = *b.Completed
		data["completed_at"] = nil
		state := "pending"
		if *b.Completed {
			state = "completed"
			data["completed_at"] = now
		}
		changes = append(changes, "marked as "+state)
	}
	desc := str(row["description"])
	if b.Description != nil {
		desc = strings.TrimSpace(*b.Description)
		data["description"] = desc
		changes = append(changes, "description updated to '"+desc+"'")
	}
	if b.Due != nil {
		due, e := parse(*b.Due)
		if e != nil {
			return taskError("Invalid due_at format: timezone-aware ISO date required")
		}
		data["due_at"] = due
		changes = append(changes, "due date set to "+display(due, zone))
	}
	if len(changes) == 0 {
		return "No changes specified.", nil
	}
	return "✅ Updated '" + desc + "': " + strings.Join(changes, ", "), tx.Merge(ref, data)
}

// Python reports domain errors as successful HTTP tool results.
func taskError(reason string) (string, error) { return "Error: " + reason, nil }
