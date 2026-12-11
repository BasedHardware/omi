package main

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestGlobDoubleStarCrossesSegmentsAndSingleStarDoesNot(t *testing.T) {
	t.Parallel()
	cases := []struct {
		glob, path string
		want       bool
	}{
		{"backend-go/internal/api/pilot/**", "backend-go/internal/api/pilot/rules/rules.go", true},
		{"backend-go/internal/api/pilot/**", "backend-go/internal/api/pilot", true},
		{"backend-go/internal/api/pilot/**", "backend-go/internal/api/pilotage/x.go", false},
		{"backend-go/cmd/parityd/unit_pilot.go", "backend-go/cmd/parityd/unit_pilot.go", true},
		{"backend-go/cmd/parityd/unit_pilot.go", "backend-go/cmd/parityd/main.go", false},
		{"backend-go/cmd/batch*/**", "backend-go/cmd/batchshadowd/main.go", true},
		{"backend-go/cmd/*", "backend-go/cmd/parityd/main.go", false},
		{".github/**", ".github/workflows/x.yml", true},
	}
	for _, c := range cases {
		if got := matchGlob(c.glob, c.path); got != c.want {
			t.Errorf("matchGlob(%q, %q) = %v, want %v", c.glob, c.path, got, c.want)
		}
	}
}

func TestScopeLineNamesTheUnitOnlyWhenEveryChangedPathIsInsideIt(t *testing.T) {
	t.Parallel()
	reg := registry{Units: map[string]unit{
		"pilot": {GoPaths: []string{"internal/api/pilot/**", "parity/corpus/pilot/**"}},
		"edge":  {GoPaths: []string{"internal/api/edge/**"}},
	}}
	inside := scopeLine(reg, []string{"backend-go/internal/api/pilot/a.go", "backend-go/parity/corpus/pilot/x.json"}, "origin/main", "abc")
	if !strings.HasPrefix(inside, "ok: 2 changed path(s) all inside unit pilot") {
		t.Errorf("inside scope: %s", inside)
	}
	outside := scopeLine(reg, []string{"backend-go/internal/api/pilot/a.go", "backend-go/Makefile"}, "origin/main", "abc")
	if !strings.HasPrefix(outside, "OUTSIDE: 1 of 2") || !strings.Contains(outside, "backend-go/Makefile") {
		t.Errorf("outside scope: %s", outside)
	}
	if clean := scopeLine(reg, nil, "origin/main", "abc"); !strings.HasPrefix(clean, "clean") {
		t.Errorf("clean: %s", clean)
	}
}

func TestHarnessDigestChangesWhenAFrozenFileChangesAndIgnoresUnfrozenFiles(t *testing.T) {
	t.Parallel()
	root := t.TempDir()
	write := func(rel, body string) {
		t.Helper()
		path := filepath.Join(root, filepath.FromSlash(rel))
		if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(path, []byte(body), 0o644); err != nil {
			t.Fatal(err)
		}
	}
	write("backend-go/go.mod", "module x\n")
	write("backend-go/tools/parity/main.go", "package main\n")
	write("backend-go/internal/api/pilot/pilot.go", "package pilot\n")
	write("backend-go/parity/port_goldens/__pycache__/x.pyc", "cache")
	tr := tree{root: root}
	first, err := harnessDigest(tr)
	if err != nil {
		t.Fatal(err)
	}
	write("backend-go/internal/api/pilot/pilot.go", "package pilot // changed\n")
	write("backend-go/parity/port_goldens/__pycache__/y.pyc", "cache")
	if again, digestErr := harnessDigest(tr); digestErr != nil || again != first {
		t.Errorf("an unfrozen file or an interpreter cache changed the digest: %s != %s", again, first)
	}
	write("backend-go/tools/parity/main.go", "package main // changed\n")
	if changed, digestErr := harnessDigest(tr); digestErr != nil || changed == first {
		t.Error("a frozen file changed and the digest did not")
	}
}
