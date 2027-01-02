package apidreplay

import (
	"bufio"
	"encoding/json"
	"net/http"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"
)

// TestOracleCoverage checks the inventory pinned by cmd/apid's dump-routes test.
// A successful mutation needs a nonempty delta. This is a fixture inventory,
// not a claim that every registered route is selected or has passed a replay.
func TestOracleCoverage(t *testing.T) {
	t.Parallel()
	f, err := os.Open("../apid/testdata/routes.jsonl")
	if err != nil {
		t.Fatal(err)
	}
	defer func() {
		if err := f.Close(); err != nil {
			t.Error(err)
		}
	}()
	mux := http.NewServeMux()
	type route struct {
		Unit   string `json:"unit"`
		Method string `json:"method"`
		Path   string `json:"path"`
		Effect string `json:"effect"`
	}
	routes := map[string]route{}
	missing := map[string]bool{}
	lines := bufio.NewScanner(f)
	for lines.Scan() {
		var r route
		if err := json.Unmarshal(lines.Bytes(), &r); err != nil {
			t.Fatal(err)
		}
		pattern := r.Method + " " + r.Path
		mux.Handle(pattern, http.NotFoundHandler())
		routes[pattern] = r
		missing[r.Unit] = true
	}
	if err := lines.Err(); err != nil {
		t.Fatal(err)
	}
	scan := func(dir string, coverage bool) {
		t.Helper()
		files, err := filepath.Glob(filepath.Join(dir, "*-*.json"))
		if err != nil {
			t.Fatal(err)
		}
		for _, file := range files {
			data, err := os.ReadFile(file)
			if err != nil {
				t.Fatal(err)
			}
			var c parityCase
			if err = json.Unmarshal(data, &c); err != nil {
				t.Fatalf("%s: %v", file, err)
			}
			if c.ExpectGo != nil {
				t.Errorf("%s: expect_go overrides are forbidden", file)
			}
			unit := filepath.Base(dir)
			writeWave := unit == "wave-preferences" || unit == "wave-notifications" || unit == "wave-profile" || unit == "wave-dismiss"
			if unit == "wave-preferences" && c.When.Method == http.MethodDelete && c.When.Path == "/v1/users/preferences/app" {
				// Clearing the preferred app only deletes a Redis key.
				const key = "user:" + caseUID + ":preferred_app"
				if c.Then == nil || c.Then.Status != http.StatusOK || len(c.Given.Firestore) < 3 || c.Given.Redis[key] == "" {
					t.Errorf("%s: want seeded users and a successful Redis mutation", file)
				} else if value, changed := c.Then.RedisChanged[key]; !changed || value != nil {
					t.Errorf("%s: expected deletion of the preferred app key", file)
				}
			} else if strings.HasPrefix(unit, "mutation-") || (writeWave && c.When.Method != http.MethodGet) {
				checkMutationSiblings(t, file, c)
			}
			if !coverage || c.Then == nil || c.Then.Status < 200 || c.Then.Status >= 300 {
				continue
			}
			req, err := http.NewRequestWithContext(t.Context(), c.When.Method, c.When.Path, nil)
			if err != nil {
				t.Fatal(err)
			}
			_, pattern := mux.Handler(req)
			r, ok := routes[pattern]
			if ok && r.Method == c.When.Method && (r.Effect != "mutation" || len(c.Then.FirestoreAfter) > 0) {
				delete(missing, r.Unit)
			}
		}
	}
	for _, root := range []string{"testdata", "../../parity/corpus"} {
		entries, err := os.ReadDir(root)
		if err != nil {
			t.Fatal(err)
		}
		for _, entry := range entries {
			if entry.IsDir() {
				scan(filepath.Join(root, entry.Name()), root == "testdata" && entry.Name() != "divergences")
			} else if unit, ok := strings.CutSuffix(entry.Name(), ".tar.gz"); ok {
				scan(unpackCases(t, unit), true)
			}
		}
	}
	var gaps []string
	for name := range missing {
		gaps = append(gaps, name)
	}
	slices.Sort(gaps)
	t.Logf("units without successful fixtures: %v", gaps)
	// Existing gaps are not parity evidence. Refuse new gaps, including a
	// previously covered unit losing its last successful recording.
	known := strings.Fields(`app-installs appscatalog authsession conversations desktop desktop-chat
 desktop-prompts desktop-realtime developer-cards device-diagnostics entitlements insights
 integrations mcp-metadata memories phone-calls speech-stt-availability synchttp-capture-upload
 synchttp-held-manifest synchttp-receipts-wait synchttp-status-poll synchttp-upload task-integrations-reads
 task-presence updates usage-quota user-migration userstail workstreams`)
	for _, unit := range gaps {
		if !slices.Contains(known, unit) {
			t.Errorf("%s has no successful Python fixture", unit)
		}
	}
}

// The replay compares the entire emulator delta, so a write to an untouched
// sibling is an unexpected document even if the target and response match.
func checkMutationSiblings(t *testing.T, file string, c parityCase) {
	t.Helper()
	if c.Then == nil || c.Then.Status < 200 || c.Then.Status >= 300 || len(c.Then.FirestoreAfter) == 0 {
		t.Errorf("%s: want a successful mutation with a Firestore delta", file)
		return
	}
	for doc := range c.Then.FirestoreAfter {
		siblings, untouched := 0, 0
		for seed := range c.Given.Firestore {
			if filepath.Dir(seed) == filepath.Dir(doc) {
				siblings++
				if _, changed := c.Then.FirestoreAfter[seed]; !changed {
					untouched++
				}
			}
		}
		if siblings >= 3 && untouched > 0 {
			return
		}
	}
	t.Errorf("%s: expected three seeded documents and an untouched sibling in a changed collection", file)
}
