package workstreams

import (
	"testing"
	"time"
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
