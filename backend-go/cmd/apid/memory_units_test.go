package main

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestMemoryUnitsOutsideProduction(t *testing.T) {
	const root = "../../deploy/apid/"
	values, err := os.ReadFile(root + "values-prod.yaml")
	if err != nil {
		t.Fatal(err)
	}
	files, err := filepath.Glob(root + "routes/*.txt")
	if err != nil || len(files) == 0 {
		t.Fatalf("production route lists: %v", err)
	}
	routes := map[string]bool{}
	for _, file := range files {
		data, e := os.ReadFile(file)
		if e != nil {
			t.Fatal(e)
		}
		for line := range strings.SplitSeq(string(data), "\n") {
			routes[strings.TrimSpace(line)] = true
		}
	}
	reg := registeredUnits()
	for _, name := range []string{"import-jobs", "memory-history", "memory-imports", "memory-list", "memory-queue", "memory-search"} {
		if strings.Contains(string(values), name) {
			t.Errorf("production values contain %s", name)
		}
		selected, e := reg.resolve(ModeFull, []string{name})
		if e != nil || len(selected) != 1 {
			t.Fatalf("%s: %v", name, e)
		}
		for _, r := range selected[0].Declaration.Routes {
			if routes[r.Method+" "+r.Pattern] {
				t.Errorf("%s %s already selected", r.Method, r.Pattern)
			}
		}
	}
}
