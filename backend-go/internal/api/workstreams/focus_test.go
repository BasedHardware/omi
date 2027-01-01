package workstreams

import (
	"encoding/json"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func TestFocusStatsDurationDefaultsAndStableTies(t *testing.T) {
	t.Parallel()
	const minute = 60
	duration := minute
	stats := summarizeFocus(time.Date(2026, 12, 11, 0, 0, 0, 0, time.UTC), []FocusSession{
		{App: "Editor", Status: "focused", Duration: &duration},
		{App: "Editor", Status: "focused"},
		{App: "Browser", Status: "distracted"},
		{App: "Chat", Status: "distracted", Duration: &duration},
		{App: "Other", Status: "unknown"},
	})
	if stats.Count != 4 || stats.FocusedMinutes != 1 || stats.DistractedMinutes != 2 {
		t.Fatalf("stats: %+v", stats)
	}
	if len(stats.Top) != 2 || stats.Top[0].App != "Browser" || stats.Top[1].App != "Chat" {
		t.Fatalf("distractions: %+v", stats.Top)
	}
}

func TestFocusDayPresence(t *testing.T) {
	t.Parallel()
	var date []string
	in := apix.Input{Query: func(key string) []string {
		if key == "date" {
			return date
		}
		return nil
	}}
	page, err := decodeFocusPage(in)
	if err != nil || page.Day != nil {
		t.Fatalf("omitted date: %+v, %v", page, err)
	}
	date = []string{"0001-01-01"}
	page, err = decodeFocusPage(in)
	if err != nil || page.Day == nil || !page.Day.IsZero() {
		t.Fatalf("first calendar day: %+v, %v", page, err)
	}
}

func TestWorkflowTimestampsRetainMicrosecondPrecision(t *testing.T) {
	t.Parallel()
	stamp := time.Date(2026, 1, 1, 0, 0, 0, 123000000, time.UTC)
	for _, row := range []any{FocusSession{CreatedAt: stamp}, Event{CreatedAt: stamp}, Artifact{CreatedAt: stamp}, Checkpoint{UpdatedAt: stamp}, AttentionItem{StartedAt: &stamp}, Workstream{NextReview: &stamp}} {
		data, err := json.Marshal(row)
		if err != nil || !strings.Contains(string(data), "00:00:00.123000Z") {
			t.Fatalf("%T: %s %v", row, data, err)
		}
	}
}
