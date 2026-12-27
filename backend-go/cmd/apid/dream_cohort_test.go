package main

import (
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func TestDreamCohortSelection(t *testing.T) {
	const name = "dream-cohort"
	reg := registeredUnits()
	if _, err := reg.resolve(ModeReadOnly, []string{name}); err == nil {
		t.Fatal("mutation selected in read-only mode")
	}
	selected, err := reg.resolve(ModeFull, []string{name})
	if err != nil || len(selected) != 1 || len(selected[0].Declaration.Routes) != 1 {
		t.Fatalf("full selection: %v", err)
	}
	r := selected[0].Declaration.Routes[0]
	if !slices.Equal(r.Policy.Auth, []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID}) || r.Policy.Deletion != apix.GateEnforced || r.Policy.AuthActivity != apix.AuthWithActivityHooks {
		t.Fatal("release channel admission changed")
	}
	const root = "../../deploy/apid/"
	for _, pattern := range []string{"values*.yaml", "routes/*.txt"} {
		files, err := filepath.Glob(root + pattern)
		if err != nil || len(files) == 0 {
			t.Fatalf("%s: %v", pattern, err)
		}
		for _, file := range files {
			data, err := os.ReadFile(file)
			if err != nil {
				t.Fatal(err)
			}
			if strings.Contains(string(data), name) || strings.Contains(string(data), r.Pattern) {
				t.Errorf("release channel selected in %s", file)
			}
		}
	}
}
