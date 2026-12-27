package main

import (
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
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
	for _, name := range []string{"memory-history", "memory-list", "memory-search"} {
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

// The memory list reads its own switch: the conversations unit need not be selected.
func TestMemoryListReadsIndexSwitchAlone(t *testing.T) {
	t.Setenv("ENCRYPTION_SECRET", "synthetic-secret-0123456789abcdef")
	for value, want := range map[string]bool{"": false, "off": false, "true": true, "ON": true} {
		t.Setenv("OMI_INDEXED_LIST_READS_ENABLED", value)
		b := &batch{docs: new(docstore.Store)}
		if err := b.configure(options{mode: ModeFull, names: []string{"memory-list"}}); err != nil {
			t.Fatal(err)
		}
		product, err := b.memoryProduct()
		if err != nil || product.IndexedListReads != want {
			t.Errorf("%q: indexed reads %v, want %v (%v)", value, product.IndexedListReads, want, err)
		}
	}
}

// Python resolves all three routes with get_current_user_uid, which also takes an admin key.
func TestMemoryUnitsTakePythonsCallers(t *testing.T) {
	want := []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID}
	selected, err := registeredUnits().resolve(ModeFull, []string{"memory-history", "memory-list", "memory-search"})
	if err != nil {
		t.Fatal(err)
	}
	for _, u := range selected {
		for _, r := range u.Declaration.Routes {
			if !slices.Equal(r.Policy.Auth, want) {
				t.Errorf("%s %s takes %v, want %v", r.Method, r.Pattern, r.Policy.Auth, want)
			}
		}
	}
}
