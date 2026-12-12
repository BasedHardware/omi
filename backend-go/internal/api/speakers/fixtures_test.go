package speakers

import (
	"encoding/json"
	"io/fs"
	"os"
	"path"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

type draftCase struct {
	Schema string          `json:"schema"`
	Unit   string          `json:"unit"`
	ID     string          `json:"id"`
	Rules  []string        `json:"rules"`
	Then   json.RawMessage `json:"then"`
	Python json.RawMessage `json:"python"`
	Given  struct {
		Clock     time.Time                  `json:"clock"`
		Firestore map[string]json.RawMessage `json:"firestore"`
	} `json:"given"`
	When struct {
		Method  string          `json:"method"`
		Path    string          `json:"path"`
		Headers [][2]string     `json:"headers"`
		Query   [][2]string     `json:"query"`
		JSON    json.RawMessage `json:"json"`
	} `json:"when"`
}

func TestSlice1DraftFixtures(t *testing.T) {
	const directory = "testdata/slice-1"
	source := os.DirFS(directory)
	names, err := fs.Glob(source, "*.json")
	if err != nil || len(names) != 29 {
		t.Fatalf("draft fixtures = %d, err = %v, want 29", len(names), err)
	}
	f := &fixturePort{}
	unit := Unit(f, f, discardEvent, clock.Fixed{})
	covered := make(map[string]int, len(unit.Routes))
	for _, name := range names {
		t.Run(name, func(t *testing.T) {
			c := readDraft(t, source, name)
			if c.Schema != "parity-case/v1" || c.Unit != "speech-speakers" ||
				c.ID != strings.TrimSuffix(name, ".json") || string(c.Then) != "null" || len(c.Python) != 0 ||
				c.Given.Clock.IsZero() || len(c.Rules) == 0 {
				t.Fatalf("invalid draft metadata: %+v", c)
			}
			if !slices.Contains(c.When.Headers, [2]string{"Authorization", apitest.Bearer("uid-test-speakers")}) {
				t.Fatal("draft has no parity test authorization")
			}
			for key := range c.Given.Firestore {
				if !strings.HasPrefix(key, "users/uid-test-speakers") && key != "account_deletions/uid-test-speakers" {
					t.Fatalf("draft uses an unexpected owner path %q", key)
				}
			}
			matched := slices.IndexFunc(unit.Routes, func(route apix.Route) bool {
				pattern := strings.ReplaceAll(route.Pattern, "{person_id}", "*")
				match, matchErr := path.Match(pattern, c.When.Path)
				return matchErr == nil && route.Method == c.When.Method && match
			})
			if matched < 0 {
				t.Fatalf("draft route %s %s is outside Slice 1", c.When.Method, c.When.Path)
			}
			covered[unit.Routes[matched].Pattern]++
		})
	}
	if len(covered) != 6 {
		t.Errorf("draft route coverage = %v, want six routes", covered)
	}
}

func readDraft(t *testing.T, source fs.FS, name string) draftCase {
	t.Helper()
	data, err := fs.ReadFile(source, name)
	if err != nil {
		t.Fatal(err)
	}
	var c draftCase
	if err := json.Unmarshal(data, &c); err != nil {
		t.Fatal(err)
	}
	return c
}
