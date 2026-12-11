package integrationsstore

import (
	"context"
	"net/http"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/integrations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

type meetingsQuery struct {
	integrations.Window
	limit int
}

type participant struct {
	Name  *string `json:"name"`
	Email *string `json:"email"`
}

type provenance struct {
	Expected  []participant `json:"expected_calendar"`
	Observed  []participant `json:"observed_screen_listing"`
	CallTiles any           `json:"observed_call_tiles"`
}

type meeting struct {
	EventID      string        `json:"calendar_event_id"`
	Title        string        `json:"title"`
	Participants []participant `json:"participants"`
	Platform     *string       `json:"platform"`
	Link         *string       `json:"meeting_link"`
	Start        string        `json:"start_time"`
	Duration     int64         `json:"duration_minutes"`
	Notes        *string       `json:"notes"`
	Source       *string       `json:"calendar_source"`
	Provenance   *provenance   `json:"participant_sources"`
}

func (s *Store) meeting(ctx context.Context, call apix.Call, id string) (meeting, error) {
	owner := call.Tenant()
	var out meeting
	notFound := responseError(http.StatusNotFound, apix.ReasonInvalidRequest, "Meeting not found")
	if !integrations.DocumentID(id) {
		return out, notFound
	}
	err := s.fenced(ctx, call, func(tx *docstore.Tx) error {
		row, err := get(tx, "users", owner, "meetings", id)
		if err != nil {
			return err
		}
		var valid bool
		out, valid = meetingView(row)
		if !valid {
			return notFound
		}
		return nil
	})
	return out, err
}

func (s *Store) meetings(ctx context.Context, call apix.Call, req meetingsQuery) ([]meeting, error) {
	owner := call.Tenant()
	out := []meeting{}
	scan := docstore.GroupScan{
		Collection: "meetings", Fields: []string{"calendar_event_id", "title", "participants", "platform", "meeting_link",
			"start_time", "duration_minutes", "notes", "calendar_source", "participant_sources", "removed_at"},
		Orders: []docstore.ScanOrder{{Field: "start_time", Descending: true}}, DocumentIDDescending: true,
	}
	if req.Start != nil {
		scan.Filters = append(scan.Filters, docstore.Filter{Field: "start_time", Operator: ">=", Value: *req.Start})
	}
	if req.End != nil {
		scan.Filters = append(scan.Filters, docstore.Filter{Field: "start_time", Operator: "<=", Value: *req.End})
	}
	err := s.fenced(ctx, call, func(tx *docstore.Tx) error {
		rows, err := scanChildren(tx, owner, scan, req.limit)
		if err != nil {
			return err
		}
		out = make([]meeting, 0, len(rows))
		for _, row := range rows {
			if parsed, ok := meetingView(row.Fields); ok && !truth(row.Fields["removed_at"]) {
				out = append(out, parsed)
			}
		}
		return nil
	})
	return out, err
}

func meetingView(row map[string]any) (meeting, bool) {
	id, title, duration := text(row["calendar_event_id"]), text(row["title"]), integer(row["duration_minutes"])
	start, ok := storedDate(row["start_time"])
	if id == nil || title == nil || duration == nil || !ok {
		return meeting{}, false
	}
	out := meeting{EventID: *id, Title: *title, Start: start, Duration: *duration, Participants: []participant{},
		Source: new("system_calendar")}
	if raw, present := row["participants"]; present {
		out.Participants, ok = participantList(raw)
		if !ok {
			return meeting{}, false
		}
	}
	for key, field := range map[string]**string{"platform": &out.Platform, "meeting_link": &out.Link,
		"notes": &out.Notes, "calendar_source": &out.Source} {
		if value, present := row[key]; present {
			*field = text(value)
			if value != nil && *field == nil {
				return meeting{}, false
			}
		}
	}
	if row["participant_sources"] != nil {
		out.Provenance, ok = meetingProvenance(row["participant_sources"])
	}
	return out, ok
}

func meetingProvenance(raw any) (*provenance, bool) {
	row, ok := raw.(map[string]any)
	if !ok {
		return nil, false
	}
	out := &provenance{}
	for key, dest := range map[string]*[]participant{
		"expected_calendar": &out.Expected, "observed_screen_listing": &out.Observed, "observed_call_tiles": nil,
	} {
		if row[key] == nil {
			continue
		}
		value, valid := participantList(row[key])
		if !valid {
			return nil, false
		}
		if dest != nil {
			*dest = value
		}
	}
	return out, true
}

func participantList(raw any) ([]participant, bool) {
	items, ok := raw.([]any)
	if !ok {
		return nil, false
	}
	out := make([]participant, 0, len(items))
	for _, item := range items {
		row, ok := item.(map[string]any)
		if !ok {
			return nil, false
		}
		name, email := text(row["name"]), text(row["email"])
		if row["name"] != nil && name == nil || row["email"] != nil && email == nil {
			return nil, false
		}
		out = append(out, participant{Name: name, Email: email})
	}
	return out, true
}

func storedDate(value any) (string, bool) {
	switch raw := value.(type) {
	case time.Time:
		return timestamp(raw), true
	case string:
		date, naive, err := parseDate(raw)
		if err != nil {
			return "", false
		}
		out := timestamp(date)
		if naive {
			out = out[:len(out)-1]
		}
		return out, true
	case int64:
		date, err := parseEpoch(float64(raw))
		return timestamp(date), err == nil
	case float64:
		date, err := parseEpoch(raw)
		return timestamp(date), err == nil
	default:
		return "", false
	}
}
