package review_test

import (
	"encoding/json"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

type draftChangesCase struct {
	Schema string   `json:"schema"`
	Unit   string   `json:"unit"`
	ID     string   `json:"id"`
	Rules  []string `json:"rules"`
	Given  struct {
		Clock  time.Time                         `json:"clock"`
		Fire   map[string]json.RawMessage        `json:"firestore"`
		SQL    map[string]map[string][]sqlRecord `json:"postgres"`
		Config map[string]string                 `json:"config"`
	} `json:"given"`
	When struct {
		Method  string      `json:"method"`
		Path    string      `json:"path"`
		Query   [][2]string `json:"query"`
		Headers [][2]string `json:"headers"`
	} `json:"when"`
	Normalize []string        `json:"normalize"`
	Then      json.RawMessage `json:"then"`
}

type sqlRecord map[string]json.RawMessage

func TestDraftChangesFixturesParse(t *testing.T) {
	t.Parallel()
	files, err := filepath.Glob("testdata/slice-a2/*.json")
	if err != nil || len(files) == 0 {
		t.Fatalf("draft fixtures: %v, %v", files, err)
	}
	routes := map[string]int{}
	for _, file := range files {
		draft := readDraftCase(t, file)
		switch {
		case draft.When.Path == "/v1/review/changes":
			routes["review"]++
		case strings.HasPrefix(draft.When.Path, "/v1/spaces/") && strings.HasSuffix(draft.When.Path, "/changes"):
			routes["spaces"]++
			if draft.Given.Config["SPACES_SYNC_API_ENABLED"] != "false" {
				requireDraftSQL(t, draft)
			}
		default:
			t.Fatalf("%s: unexpected draft route %q", file, draft.When.Path)
		}
	}
	if routes["review"] == 0 || routes["spaces"] == 0 {
		t.Fatalf("both staging routes need drafts: %v", routes)
	}
}

func readDraftCase(t *testing.T, file string) draftChangesCase {
	t.Helper()
	bytes, err := os.ReadFile(file)
	if err != nil {
		t.Fatal(err)
	}
	var draft draftChangesCase
	if err := json.Unmarshal(bytes, &draft); err != nil {
		t.Fatalf("%s: %v", file, err)
	}
	id := strings.TrimSuffix(filepath.Base(file), ".json")
	if draft.Schema != "parity-case/v1" || draft.Unit != "review" || draft.ID != id || len(draft.Rules) == 0 ||
		draft.Given.Clock.IsZero() || draft.Given.Fire == nil || draft.When.Method != http.MethodGet ||
		draft.When.Query == nil || draft.When.Headers == nil || draft.Normalize == nil || string(draft.Then) != "null" {
		t.Fatalf("%s: incomplete draft fixture", file)
	}
	return draft
}

func requireDraftSQL(t *testing.T, draft draftChangesCase) {
	t.Helper()
	directory, cell := draft.Given.SQL["directory"], draft.Given.SQL["cell"]
	if len(directory["spaces"]) == 0 || len(directory["memberships"]) == 0 || len(cell["space_heads"]) == 0 ||
		cell["change_log"] == nil || cell["cell_docs"] == nil || cell["sync_cursors"] == nil {
		t.Fatalf("%s: incomplete local SQL state", draft.ID)
	}
}
