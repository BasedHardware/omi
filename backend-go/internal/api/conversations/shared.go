package conversations

import (
	"regexp"
	"strings"
	"time"
)

// SharedPerson contains only the public speaker label.
type SharedPerson struct {
	ID   string `json:"id"`
	Name string `json:"name"`
}

var emailOwner = regexp.MustCompile(`[^\s@]+@[^\s@]+\.[^\s@]+`)

// The shared summary has its own nested allowlists. Owner-side fields (including
// calendar identifiers and contact addresses) must not pass through Render.
func sharedNote(row Detail, note map[string]any) {
	sections := []map[string]any{}
	for _, value := range row.Sections {
		item, ok := value.(map[string]any)
		if !ok {
			continue
		}
		section := map[string]any{"kind": "main", "source_segment_ids": []string{}}
		copyShared(section, item, "heading", "body_markdown", "kind", "source_segment_ids")
		sections = append(sections, section)
	}
	actions := []map[string]any{}
	for _, value := range row.ActionItems {
		item, ok := value.(map[string]any)
		if !ok {
			continue
		}
		action := map[string]any{"completed": false, "owner_name": nil, "due_at": nil, "due_certainty": nil, "context": nil}
		copyShared(action, item, "description", "completed", "owner_name", "due_at", "due_certainty", "context")
		if name, ok := action["owner_name"].(string); ok && emailOwner.MatchString(name) {
			action["owner_name"] = nil
		}
		actions = append(actions, action)
	}
	events := []map[string]any{}
	for _, value := range row.Events {
		item, ok := value.(map[string]any)
		if !ok {
			continue
		}
		event := map[string]any{"description": "", "duration": 30, "created": false}
		copyShared(event, item, "title", "description", "start", "duration", "created")
		events = append(events, event)
	}
	note["sections"], note["action_items"], note["events"] = sections, actions, events
	if row.HasMeetingType || row.MeetingType != nil {
		note["meeting_type"] = row.MeetingType
	}
	if row.Participants != nil {
		note["participants"] = sharedParticipants(row.Participants)
	}
}

func sharedParticipants(raw []any) []map[string]any {
	participants := []map[string]any{}
	for _, value := range raw {
		item, ok := value.(map[string]any)
		if !ok {
			continue
		}
		name, ok := item["name"].(string)
		if !ok || strings.TrimSpace(name) == "" {
			continue
		}
		person := map[string]any{"organization": nil, "role": nil, "is_ai_agent": false, "source": nil}
		copyShared(person, item, "name", "organization", "role", "is_ai_agent", "source")
		if person["source"] == nil {
			person["source"] = "transcript"
		}
		participants = append(participants, person)
	}
	return participants
}

func copyShared(dst, src map[string]any, keys ...string) {
	for _, key := range keys {
		if v, ok := src[key]; ok {
			if stamp, ok := v.(time.Time); ok {
				v = wireTime(stamp)
			}
			dst[key] = v
		}
	}
}
