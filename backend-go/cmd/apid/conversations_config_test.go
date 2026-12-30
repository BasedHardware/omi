package main

import (
	"go/parser"
	"go/token"
	"net/http"
	"net/http/httptest"
	"os"
	"strconv"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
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
		path, unquoteErr := strconv.Unquote(spec.Path.Value)
		if unquoteErr != nil {
			t.Fatal(unquoteErr)
		}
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
	type lever struct{ on, partial bool }
	for raw, want := range map[string]lever{
		"": {}, "not json": {}, "{}": {}, `{"deletion_marker_cache":100}`: {}, `{"conversation_list_cursor":0}`: {},
		`{"conversation_list_cursor":100}`: {on: true}, `{"conversation_list_cursor":50}`: {partial: true},
		`{"conversation_list_cursor":1}`: {partial: true}, `{"conversation_list_cursor":99}`: {partial: true},
		`{"conversation_list_cursor":true}`: {}, `{"conversation_list_cursor":101}`: {}, `{"conversation_list_cursor":-1}`: {},
		`{"conversation_list_cursor":100.0}`: {}, `{"conversation_list_cursor":1e2}`: {}, `{"conversation_list_cursor":50.0}`: {},
	} {
		if on, partial := cursorLever(raw); on != want.on || partial != want.partial {
			t.Errorf("cursor lever %q: on %v partial %v", raw, on, partial)
		}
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
	t.Setenv("CONVERSATIONS_V3_LIVE_RECAP_COHORT", "") // restored after the test
	if err := os.Unsetenv("CONVERSATIONS_V3_LIVE_RECAP_COHORT"); err != nil {
		t.Fatal(err)
	}
	cfg := conversationListConfig("synthetic-secret-0123456789abcdef")
	if !cfg.CursorEnabled || cfg.CursorPartial || cfg.Home["HOME_STEP_PROJECTION"] != "false" || cfg.Zones == nil {
		t.Fatalf("config %+v", cfg)
	}
	if cfg.LiveRecapSet {
		t.Error("an unset CONVERSATIONS_V3_LIVE_RECAP_COHORT must read as unset")
	}
	t.Setenv("CONVERSATIONS_V3_LIVE_RECAP_COHORT", "")
	if empty := conversationListConfig("synthetic-secret-0123456789abcdef"); !empty.LiveRecapSet || empty.LiveRecapCohort != "" {
		t.Errorf("an empty cohort is set: %+v", empty)
	}
	if _, set := cfg.Home["HOME_TRANSCRIPTION_SEAL_WAIT_ENABLED"]; set {
		t.Error("an unset variable must be absent from HomeConfig")
	}
}

// The cursor lever never stops apid: the conversations unit configures with the lever absent,
// empty, carrying other levers only, or partial, and a partial lever keeps the list on Python.
func TestConversationsConfigureNeverBlocksOnTheCursorLever(t *testing.T) {
	t.Setenv("ENCRYPTION_SECRET", "synthetic-secret-0123456789abcdef")
	for _, raw := range []string{"", "{}", `{"deletion_marker_cache":100}`, `{"conversation_list_cursor":50}`} {
		t.Setenv("FIRESTORE_READ_LEVERS", raw)
		b := &batch{}
		if err := b.configure(options{names: []string{"conversations"}}); err != nil {
			t.Fatalf("configure with FIRESTORE_READ_LEVERS=%q: %v", raw, err)
		}
		if b.conversationList.CursorPartial != (raw == `{"conversation_list_cursor":50}`) {
			t.Errorf("FIRESTORE_READ_LEVERS=%q: partial %v", raw, b.conversationList.CursorPartial)
		}
	}
	// The last configuration is the partial lever: the capture poll answers ErrUnsupported
	// (503, Python's route keeps it) before any read; this batch has no Firestore.
	unit, err := (&batch{conversationList: conversationListConfig("synthetic-secret-0123456789abcdef"), secret: "synthetic-secret-0123456789abcdef"}).conversations()
	if err != nil {
		t.Fatal(err)
	}
	kit, err := apitest.Mount(unit, apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}})
	if err != nil {
		t.Fatal(err)
	}
	req := httptest.NewRequestWithContext(t.Context(), http.MethodGet, "/v1/conversations?statuses=in_progress&limit=1&offset=0", nil)
	req.Header.Set("Authorization", apitest.Bearer("uid-synthetic"))
	res := httptest.NewRecorder()
	kit.Handler().ServeHTTP(res, req)
	if res.Code != http.StatusServiceUnavailable || res.Header().Get("Retry-After") != "" ||
		!strings.Contains(res.Body.String(), "Conversation projection unavailable") {
		t.Fatalf("partial cursor lever: %d %v %s", res.Code, res.Header(), res.Body)
	}
}

// The list's Python switches are read once, at Python's defaults: OMI_LIST_LEAN_SKIP_ENABLED is
// on unless 0/false/off/no; OMI_INDEXED_LIST_READS_ENABLED is off unless 1/true/on/yes; the
// Home negotiation sees its variables by presence.
func TestConversationListSwitches(t *testing.T) {
	for _, tc := range []struct {
		lean, indexed     string
		wantLean, wantIdx bool
	}{
		{"", "", true, false},
		{"on", "on", true, true},
		{" No ", "TRUE", false, true},
		{"0", "maybe", false, false},
	} {
		t.Setenv("OMI_LIST_LEAN_SKIP_ENABLED", tc.lean)
		t.Setenv("OMI_INDEXED_LIST_READS_ENABLED", tc.indexed)
		t.Setenv("CONVERSATIONS_V3_STAGE", "")
		cfg := conversationListConfig("synthetic-secret-0123456789abcdef")
		if cfg.LeanSkip != tc.wantLean || cfg.IndexedListReads != tc.wantIdx {
			t.Errorf("lean %q indexed %q: %v %v", tc.lean, tc.indexed, cfg.LeanSkip, cfg.IndexedListReads)
		}
		if value, set := cfg.Env("CONVERSATIONS_V3_STAGE"); !set || value != "" {
			t.Errorf("CONVERSATIONS_V3_STAGE set empty: %q %v", value, set)
		}
		if _, set := cfg.Env("CONVERSATIONS_V3_HOLDOUT"); set {
			t.Error("an unset variable must read as unset")
		}
	}
}

func TestCardOnlyRecordingSwitch(t *testing.T) {
	const reads = "GO_RECORDING_STATE_READS"
	t.Setenv(reads, "false")
	var b batch
	if got := b.listConfig().Home[reads]; got != "false" {
		t.Fatalf("card-only recording switch = %q", got)
	}
}
