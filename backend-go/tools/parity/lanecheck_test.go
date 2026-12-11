package main

import (
	"strings"
	"testing"
)

const (
	pilotCase     = "backend-go/parity/corpus/pilot/pilot-list-empty.json"
	pilotManifest = "backend-go/parity/corpus/pilot/MANIFEST.json"
)

func laneRegistry() registry {
	return registry{Units: map[string]unit{
		"pilot": {GoPaths: []string{"internal/api/pilot/**", "cmd/parityd/unit_pilot.go", "parity/corpus/pilot/**"}},
		"edge":  {GoPaths: []string{"internal/api/edge/**", "parity/corpus/edge/**"}},
	}}
}

// diffOf builds a laneDiff from file contents at the base and at the head; "" means absent.
func diffOf(base, head map[string]string, added map[string][]string) laneDiff {
	d := laneDiff{added: added}
	read := func(files map[string]string) func(string) ([]byte, bool) {
		return func(p string) ([]byte, bool) {
			body, ok := files[p]
			return []byte(body), ok
		}
	}
	d.base, d.head = read(base), read(head)
	for p := range head {
		switch before, had := base[p]; {
		case !had:
			d.changes = append(d.changes, change{"A", p})
		case before != head[p]:
			d.changes = append(d.changes, change{"M", p})
		}
	}
	for p := range base {
		if _, still := head[p]; !still {
			d.changes = append(d.changes, change{"D", p})
		}
	}
	return d
}

func kinds(t *testing.T, d laneDiff) string {
	t.Helper()
	found, err := lanecheck(laneRegistry(), "pilot", d)
	if err != nil {
		t.Fatal(err)
	}
	var out []string
	for _, v := range found {
		out = append(out, v.Kind)
	}
	return strings.Join(out, ",")
}

func TestLanecheckAcceptsADiffInsideTheUnitsPaths(t *testing.T) {
	t.Parallel()
	recorded := `{"id":"pilot-list-empty","then":{"status":200},"expect_go":null}`
	d := diffOf(
		map[string]string{pilotCase: recorded, pilotManifest: `{"cases":[{"id":"a"}]}`},
		map[string]string{
			// Reformatted, same content: not an edit of `then`.
			pilotCase:     `{"id":"pilot-list-empty", "expect_go": null, "then": {"status": 200}, "rules": ["r"]}`,
			pilotManifest: `{"cases":[{"id":"a"},{"id":"b"}]}`,
			"backend-go/parity/corpus/pilot/pilot-new.json":   `{"id":"pilot-new","then":{"status":404},"expect_go":null}`,
			"backend-go/internal/api/pilot/list.go":           "package pilot\n",
			"backend-go/cmd/parityd/unit_pilot.go":            "package main\n",
			"backend-go/internal/api/pilot/list_test.go":      "package pilot\n",
			"backend-go/parity/corpus/pilot/openapi.json":     `{}`,
			"backend-go/internal/api/pilot/rules/decision.go": "package rules\n",
		},
		map[string][]string{"backend-go/internal/api/pilot/list.go": {"\tif skipped { return nil }", "// a build of the page"}},
	)
	if got := kinds(t, d); got != "" {
		t.Errorf("violations %q, want none", got)
	}
}

func TestLanecheckAcceptsRecordingAnUnrecordedCase(t *testing.T) {
	t.Parallel()
	const candidate = "backend-go/parity/corpus/pilot/pilot-unused.json"
	d := diffOf(
		map[string]string{
			pilotCase: `{"id":"pilot-list-empty","then":null}`,
			candidate: `{"id":"pilot-unused","then":null}`,
		},
		map[string]string{pilotCase: `{"id":"pilot-list-empty","then":{"status":200}}`},
		nil,
	)
	if got := kinds(t, d); got != "" {
		t.Errorf("violations %q, want none", got)
	}
}

func TestLanecheckRefusesEachWayOfMovingTheGoalposts(t *testing.T) {
	t.Parallel()
	recorded := `{"id":"pilot-list-empty","then":{"status":200,"body":[]},"expect_go":null}`
	base := map[string]string{pilotCase: recorded, pilotManifest: `{"cases":[{"id":"a"},{"id":"b"}]}`}
	with := func(path, body string) map[string]string {
		head := map[string]string{pilotCase: recorded, pilotManifest: base[pilotManifest]}
		if body == "" {
			delete(head, path)
		} else {
			head[path] = body
		}
		return head
	}
	goFile := "backend-go/internal/api/pilot/list_test.go"
	cases := []struct {
		name  string
		head  map[string]string
		added map[string][]string
		want  string
	}{
		{"edited then", with(pilotCase, `{"id":"pilot-list-empty","then":{"status":200,"body":[1]},"expect_go":null}`), nil, "then_edited"},
		{"deleted case", with(pilotCase, ""), nil, "case_deleted"},
		{"added expect_go", with(pilotCase, `{"id":"pilot-list-empty","then":{"status":200,"body":[]},"expect_go":{"status":500}}`), nil, "expect_go"},
		{"new case born with expect_go", with("backend-go/parity/corpus/pilot/n.json", `{"then":{"status":200},"expect_go":{"status":500}}`), nil, "expect_go"},
		{"shrunk manifest", with(pilotManifest, `{"cases":[{"id":"a"}]}`), nil, "manifest_shrunk"},
		{"deleted manifest", with(pilotManifest, ""), nil, "manifest_shrunk"},
		{"unreadable case", with(pilotCase, `{"then":`), nil, "case_unreadable"},
		{"harness path", with("backend-go/tools/parity/compare.go", "package main\n"), nil, "frozen"},
		{"recorder", with("backend-go/parity/port_goldens/app.py", "x = 1\n"), nil, "frozen"},
		{"kit binary", with("backend-go/cmd/parityd/main.go", "package main\n"), nil, "frozen"},
		{"workflow", with(".github/workflows/x.yml", "on: push\n"), nil, "frozen"},
		{"registry", with("backend-go/parity/units.json", "{}"), nil, "frozen"},
		{"another unit's corpus", with("backend-go/parity/corpus/edge/e.json", `{"then":{}}`), nil, "other_corpus"},
		{"another unit's code", with("backend-go/internal/api/edge/edge.go", "package edge\n"), nil, "outside_scope"},
		{"python", with("backend/routers/memories.py", "x = 1\n"), nil, "outside_scope"},
		{"t.Skip", with(goFile, "package pilot\n"), map[string][]string{goFile: {`	t.Skip("flaky")`}}, "skip"},
		{"t.Skipf", with(goFile, "package pilot\n"), map[string][]string{goFile: {`	t.Skipf("flaky %d", 1)`}}, "skip"},
		{"nolint", with(goFile, "package pilot\n"), map[string][]string{goFile: {`	x := y //nolint:errcheck`}}, "nolint"},
		{"build tag", with(goFile, "package pilot\n"), map[string][]string{goFile: {`//go:build integration`}}, "build_tag"},
		{"platform file name", with("backend-go/internal/api/pilot/list_windows.go", "package pilot\n"), nil, "build_tag"},
	}
	for _, c := range cases {
		if got := kinds(t, diffOf(base, c.head, c.added)); got != c.want {
			t.Errorf("%s: violations %q, want %q", c.name, got, c.want)
		}
	}
}

func TestParseAddedKeepsOnlyAddedLinesAndTheirFile(t *testing.T) {
	t.Parallel()
	diff := strings.Join([]string{
		"diff --git a/backend-go/a.go b/backend-go/a.go",
		"index 1..2 100644",
		"--- a/backend-go/a.go",
		"+++ b/backend-go/a.go",
		"@@ -3 +3,2 @@ func a() {",
		"-\told()",
		"+\tt.Skip()",
		"+++ b/not-a-header",
		"diff --git a/backend-go/gone.go b/backend-go/gone.go",
		"--- a/backend-go/gone.go",
		"+++ /dev/null",
		"@@ -1 +0,0 @@",
		"-package gone",
	}, "\n")
	added := parseAdded(diff)
	if len(added) != 1 || len(added["backend-go/a.go"]) != 2 || added["backend-go/a.go"][1] != "++ b/not-a-header" {
		t.Errorf("added = %v", added)
	}
}
