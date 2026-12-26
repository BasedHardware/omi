package main

import (
	"encoding/json"
	"io/fs"
	"os"
	"path"
	"path/filepath"
	"regexp"
	"strings"
	"testing"
)

// recordingRoutes names every route, in either language, that takes the id of a recording, and
// for each language the test that proves a recording with the pre-pairing mark is answered as one
// that is not there, or why none is needed. The Python half is checked by
// backend/testing/e2e/test_every_route_by_recording.py ("call" means that test calls it).
const recordingRoutes = "../../../contracts/recording_routes.json"

func TestEveryRouteByRecordingIsListed(t *testing.T) {
	raw, err := os.ReadFile(recordingRoutes)
	if err != nil {
		t.Fatal(err)
	}
	var listed map[string]struct {
		Python string `json:"python"`
		Go     string `json:"go"`
	}
	if err := json.Unmarshal(raw, &listed); err != nil {
		t.Fatal(err)
	}
	tests := goTests(t)
	named := regexp.MustCompile(`^[a-z]+\.Test\w+$`)
	for route, by := range listed {
		if by.Python == "" || by.Go == "" {
			t.Errorf("%s: say how each language answers", route)
		}
		if named.MatchString(by.Go) && !tests[by.Go] {
			t.Errorf("%s: there is no test %s", route, by.Go)
		}
	}
	for _, unit := range registeredUnits() {
		for _, r := range unit.Declaration.Routes {
			route := r.Method + " " + r.Pattern
			by, known := listed[route]
			switch {
			case !known && strings.Contains(r.Pattern, "{conversation_id}"):
				t.Errorf("%s takes the id of a recording: add it to %s with its test", route, recordingRoutes)
			case known && by.Go == "not served":
				t.Errorf("%s is served in Go now: name its test in %s", route, recordingRoutes)
			}
		}
	}
}

// goTests is every test function of the module as "directory.TestName".
func goTests(t *testing.T) map[string]bool {
	t.Helper()
	found := map[string]bool{}
	declared := regexp.MustCompile(`(?m)^func (Test\w+)\(`)
	for _, root := range []string{".", "../../internal/adapters"} {
		err := fs.WalkDir(os.DirFS(root), ".", func(name string, entry fs.DirEntry, err error) error {
			if err != nil || entry.IsDir() || !strings.HasSuffix(name, "_test.go") {
				return err
			}
			source, err := fs.ReadFile(os.DirFS(root), name)
			if err != nil {
				return err
			}
			dir := path.Base(path.Dir(filepath.ToSlash(name)))
			if dir == "." {
				dir = "apid"
			}
			for _, match := range declared.FindAllSubmatch(source, -1) {
				found[dir+"."+string(match[1])] = true
			}
			return nil
		})
		if err != nil {
			t.Fatal(err)
		}
	}
	return found
}
