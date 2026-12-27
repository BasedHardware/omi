package main

import (
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func TestDesktopClientUnitsStayOff(t *testing.T) {
	t.Parallel()
	names := []string{"screen-admission", "voice-proxy"}
	reg := registeredUnits()
	units, err := reg.resolve(ModeFull, names)
	if err != nil || len(units) != len(names) {
		t.Fatalf("desktop selection: %v", err)
	}
	root := "../../deploy/apid/"
	files, err := filepath.Glob(root + "routes/*.txt")
	if err != nil || len(files) == 0 {
		t.Fatalf("route lists: %v", err)
	}
	files = append(files, root+"values-prod.yaml")
	for _, path := range files {
		data, err := os.ReadFile(path)
		if err != nil {
			t.Fatal(err)
		}
		for _, unit := range units {
			if strings.Contains(string(data), unit.Declaration.Name) {
				t.Errorf("%s selects %s", path, unit.Declaration.Name)
			}
			for _, route := range unit.Declaration.Routes {
				if strings.Contains(string(data), route.Method+" "+route.Pattern) {
					t.Errorf("%s selects %s", path, route.Pattern)
				}
			}
		}
	}
	want := []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID}
	for _, unit := range units {
		if _, err := reg.resolve(ModeReadOnly, []string{unit.Declaration.Name}); err == nil {
			t.Errorf("%s admitted in read-only mode", unit.Declaration.Name)
		}
		for _, r := range unit.Declaration.Routes {
			if !slices.Equal(r.Policy.Auth, want) || r.Policy.Deletion != apix.GateEnforced || r.Policy.AuthActivity != apix.AuthWithActivityHooks {
				t.Errorf("unexpected admission policy on %s %s", r.Method, r.Pattern)
			}
		}
	}
}
