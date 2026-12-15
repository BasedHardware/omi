package main

import (
	"go/parser"
	"go/token"
	"strconv"
	"testing"
	"time"
)

// int-tzdata-embed: apid embeds the zone database, so a non-UTC zone loads whatever the image
// ships, and dropping the import fails here rather than silently.
func TestTimeZoneDatabaseEmbedded(t *testing.T) {
	file, err := parser.ParseFile(token.NewFileSet(), "main.go", nil, parser.ImportsOnly)
	if err != nil {
		t.Fatal(err)
	}
	embedded := false
	for _, spec := range file.Imports {
		path, _ := strconv.Unquote(spec.Path.Value)
		embedded = embedded || path == "time/tzdata"
	}
	if !embedded {
		t.Fatal("cmd/apid no longer imports time/tzdata")
	}
	zone, err := time.LoadLocation("America/New_York")
	if err != nil {
		t.Fatal(err)
	}
	if _, offset := time.Date(2026, 12, 8, 12, 0, 0, 0, zone).Zone(); offset != -5*60*60 {
		t.Errorf("America/New_York offset %d", offset)
	}
}

func TestConversationListConfig(t *testing.T) {
	for raw, want := range map[string]bool{
		"": false, "not json": false, `{"conversation_list_cursor":100}`: true, `{"conversation_list_cursor":0}`: false,
		`{"other":100}`: false, `{"conversation_list_cursor":true}`: false, `{"conversation_list_cursor":101}`: false,
		`{"conversation_list_cursor":100.0}`: false, `{"conversation_list_cursor":1e2}`: false, `{"conversation_list_cursor":50.0}`: false,
	} {
		if got, err := cursorLever(raw); err != nil || got != want {
			t.Errorf("cursor lever %q: %v %v", raw, got, err)
		}
	}
	if _, err := cursorLever(`{"conversation_list_cursor":50}`); err == nil {
		t.Error("a partial cursor lever must refuse to start: Go does not port Python's uid cohort hash")
	}
	// int-cursor-ttl-config: unset gives 3600 s and 0 gives 1 s.
	for raw, want := range map[string]time.Duration{"": time.Hour, "0": time.Second, "-5": time.Second, "90": 90 * time.Second, "x": time.Hour} {
		if got := cursorTTL(raw); got != want {
			t.Errorf("cursor TTL %q: %v", raw, got)
		}
	}
	for raw, want := range map[string]int{"": 25_000, "0": 25_000, "-1": 25_000, "40": 40} {
		if got := listMaxDocuments(raw); got != want {
			t.Errorf("max documents %q: %d", raw, got)
		}
	}
	for _, tc := range []struct {
		override, httpGet string
		want              time.Duration
	}{
		{"", "", 24 * time.Second}, {"3.5", "60", 3500 * time.Millisecond}, {"", "20", 14 * time.Second},
		{"", "60", 24 * time.Second}, {"", "2", time.Second}, {"-1", "", 0}, {"30", "", 24 * time.Second},
	} {
		if got := listReadBudget(tc.override, tc.httpGet); got != tc.want {
			t.Errorf("read budget %q %q: %v", tc.override, tc.httpGet, got)
		}
	}
	t.Setenv("FIRESTORE_READ_LEVERS", `{"conversation_list_cursor":100}`)
	t.Setenv("HOME_STEP_PROJECTION", "false")
	cfg, err := conversationListConfig("synthetic-secret-0123456789abcdef")
	if err != nil || !cfg.CursorEnabled || cfg.Home["HOME_STEP_PROJECTION"] != "false" || cfg.Zones == nil {
		t.Fatalf("config %+v, %v", cfg, err)
	}
	if _, set := cfg.Home["HOME_TRANSCRIPTION_SEAL_WAIT_ENABLED"]; set {
		t.Error("an unset variable must be absent from HomeConfig")
	}
}
