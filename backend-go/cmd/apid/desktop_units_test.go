package main

import (
	"net/http"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func TestDesktopClientUnitsStayOff(t *testing.T) {
	t.Parallel()
	names := []string{"desktop-chat", "desktop-control", "desktop-realtime", "screen-admission", "voice-proxy"}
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
		reads, err := reg.resolve(ModeReadOnly, []string{unit.Declaration.Name})
		if unit.Declaration.Name == "voice-proxy" {
			if err != nil || len(reads) != 1 || len(reads[0].Declaration.Routes) != 2 {
				t.Fatalf("public releases: %v", err)
			}
			for _, r := range reads[0].Declaration.Routes {
				if r.Method != http.MethodGet || (r.Pattern != "/download" && r.Pattern != "/updates/latest") || !slices.Equal(r.Policy.Auth, []apix.AuthClass{apix.AuthNone}) || r.Policy.Effect != apix.EffectPureRead {
					t.Errorf("unexpected public route %s %s", r.Method, r.Pattern)
				}
			}
		} else if err == nil {
			t.Errorf("%s admitted in read-only mode", unit.Declaration.Name)
		}
		for _, r := range unit.Declaration.Routes {
			if unit.Declaration.Name == "desktop-control" {
				if r.Policy.Effect != apix.EffectMutation || slices.Contains(r.Policy.Auth, apix.AuthNone) {
					t.Errorf("unexpected operator policy on %s", r.Pattern)
				}
				continue
			}
			if r.Pattern == "/download" || r.Pattern == "/updates/latest" {
				continue
			}
			if !slices.Equal(r.Policy.Auth, want) || r.Policy.Deletion != apix.GateEnforced || r.Policy.AuthActivity != apix.AuthWithActivityHooks {
				t.Errorf("unexpected admission policy on %s %s", r.Method, r.Pattern)
			}
		}
	}
}
