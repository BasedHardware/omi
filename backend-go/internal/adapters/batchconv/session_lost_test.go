package batchconv

import (
	"errors"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// Only an unlinked session is looked up once more. One that is taken for deleted loses the sound that joined it since.
func TestLostSession(t *testing.T) {
	const own, matched = "session", "recording"
	for name, tc := range map[string]struct {
		row    session.Session
		fields map[string]any // None: the conversation is missing.
		want   bool           // Unlinked.
	}{
		"own row removed":           {row: session.Session{ConversationID: own}, want: true},
		"matched row removed":       {row: session.Session{ConversationID: matched, Live: true}},
		"let go":                    {fields: map[string]any{sessionBinding: nil}, want: true},
		"let go, then deleted":      {fields: map[string]any{sessionBinding: nil, "deleted": true}},
		"taken by another":          {fields: map[string]any{sessionBinding: "next"}},
		"merged away":               {fields: map[string]any{sessionBinding: nil, "deleted": true, mergedInto: "survivor"}},
		"live, serves the next one": {row: session.Session{Live: true}, fields: map[string]any{sessionBinding: "next"}, want: true},
		"live, merged away": {row: session.Session{Live: true}, want: true,
			fields: map[string]any{sessionBinding: nil, "deleted": true, mergedInto: "survivor"}},
		"live, deleted":              {row: session.Session{Live: true}, fields: map[string]any{sessionBinding: nil, "deleted": true}},
		"live, published before":     {row: session.Session{Live: true, Flushed: 1}, fields: map[string]any{sessionBinding: nil}},
		"live, another kind of file": {row: session.Session{Live: true, Kind: session.WAL}, fields: map[string]any{sessionBinding: nil}},
	} {
		t.Run(name, func(t *testing.T) {
			tc.row.ID = own
			err := lostSession(tc.row, tc.fields != nil, tc.fields)
			if !errors.Is(err, session.ErrDeleted) || errors.Is(err, session.ErrUnlinked) != tc.want {
				t.Fatalf("%v, want unlinked %v", err, tc.want)
			}
		})
	}
}
