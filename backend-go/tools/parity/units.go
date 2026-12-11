package main

import (
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"sort"
	"strings"
)

// goDir is the Go module's directory, relative to the repository root. Every path the
// harness compares is repository-relative, so a unit's go_paths get this prefix.
const goDir = "backend-go"

// defaultCaseFloor applies to a unit whose registry entry names no floor.
const defaultCaseFloor = 50

// unit is one entry of parity/units.json: what a port lane may write and what its corpus
// must cover.
type unit struct {
	Kind          string   `json:"kind"`
	PythonSources []string `json:"python_sources"`
	Routes        []route  `json:"routes"`
	Rules         []string `json:"rules"`
	GoPaths       []string `json:"go_paths"`
	OutsidePaths  []string `json:"repo_paths_outside_backend_go"`
	Recoverable   bool     `json:"recoverable"`
	CaseFloor     int      `json:"case_floor"`
}

type route struct {
	Method string `json:"method"`
	Path   string `json:"path"`
}

type registry struct {
	Version int             `json:"version"`
	Units   map[string]unit `json:"units"`
}

// tree locates the repository the harness works on. root is the repository root.
type tree struct{ root string }

func (t tree) path(rel string) string { return filepath.Join(t.root, filepath.FromSlash(rel)) }

func (t tree) goPath(rel string) string { return t.path(goDir + "/" + rel) }

// findTree walks up from dir to the directory that holds backend-go/go.mod.
func findTree(dir string) (tree, error) {
	abs, err := filepath.Abs(dir)
	if err != nil {
		return tree{}, err
	}
	for at := abs; ; at = filepath.Dir(at) {
		if _, err := os.Stat(filepath.Join(at, goDir, "go.mod")); err == nil {
			return tree{root: at}, nil
		}
		if at == filepath.Dir(at) {
			return tree{}, fmt.Errorf("no %s/go.mod above %s", goDir, abs)
		}
	}
}

func (t tree) registry() (registry, error) {
	var reg registry
	data, err := os.ReadFile(t.goPath("parity/units.json"))
	if err != nil {
		return reg, err
	}
	if err := json.Unmarshal(data, &reg); err != nil {
		return reg, fmt.Errorf("parity/units.json: %w", err)
	}
	return reg, nil
}

func (r registry) unit(id string) (unit, error) {
	u, ok := r.Units[id]
	if !ok {
		return unit{}, fmt.Errorf("unit %q is not in parity/units.json (known: %s)", id, strings.Join(r.ids(), ", "))
	}
	if u.CaseFloor == 0 {
		u.CaseFloor = defaultCaseFloor
	}
	return u, nil
}

func (r registry) ids() []string {
	ids := make([]string, 0, len(r.Units))
	for id := range r.Units {
		ids = append(ids, id)
	}
	sort.Strings(ids)
	return ids
}

// scope lists the unit's write scope as repository-relative globs.
func (u unit) scope() []string {
	globs := make([]string, 0, len(u.GoPaths)+len(u.OutsidePaths))
	for _, p := range u.GoPaths {
		globs = append(globs, goDir+"/"+p)
	}
	for _, p := range u.OutsidePaths {
		globs = append(globs, strings.TrimSuffix(p, "/")+"/**")
	}
	return globs
}

// frozen lists the harness paths no port lane may change, as repository-relative globs.
func frozen() []string {
	return []string{
		goDir + "/tools/parity/**", goDir + "/tools/mutate/**", goDir + "/tools/archcheck/**",
		goDir + "/parity/normalize.json", goDir + "/parity/mutations.json", goDir + "/parity/units.json",
		goDir + "/parity/record.py",
		goDir + "/scripts/**", goDir + "/Makefile", goDir + "/.golangci.yml", goDir + "/go.mod", goDir + "/go.sum",
		goDir + "/cmd/parityd/main.go", goDir + "/cmd/parityd/registry.go", "backend-go/parity/port_goldens/**", ".github/**",
	}
}

// matchGlob reports whether a slash-separated path matches a glob in which "**" stands for
// any number of path segments and "*" for any run of characters inside one segment.
func matchGlob(glob, path string) bool {
	return matchSegments(strings.Split(glob, "/"), strings.Split(path, "/"))
}

func matchSegments(glob, path []string) bool {
	if len(glob) == 0 {
		return len(path) == 0
	}
	if glob[0] == "**" {
		for skip := 0; skip <= len(path); skip++ {
			if matchSegments(glob[1:], path[skip:]) {
				return true
			}
		}
		return false
	}
	if len(path) == 0 {
		return false
	}
	if ok, err := filepath.Match(glob[0], path[0]); err != nil || !ok {
		return false
	}
	return matchSegments(glob[1:], path[1:])
}

func matchAny(globs []string, path string) bool {
	for _, g := range globs {
		if matchGlob(g, path) {
			return true
		}
	}
	return false
}
