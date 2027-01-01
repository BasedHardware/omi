package main

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestAppManagementOutsideProduction(t *testing.T) {
	names := []string{"app-installs", "app-keys", "app-oauth", "app-personas", "app-reauthorize", "app-removal"}
	units, err := registeredUnits().resolve(ModeFull, names)
	if err != nil || len(units) != len(names) {
		t.Fatalf("full app units: %v", err)
	}
	files, err := filepath.Glob("../../deploy/apid/routes/*.txt")
	if err != nil || len(files) == 0 {
		t.Fatalf("route lists: %v", err)
	}
	for _, file := range append(files, "../../deploy/apid/values-prod.yaml", "../../deploy/apid/values.yaml", "../../deploy/apid/waves.json", "../../deploy/apid/canary.json") {
		data, err := os.ReadFile(file)
		if err != nil {
			t.Fatal(err)
		}
		for _, unit := range units {
			if strings.Contains(string(data), unit.Declaration.Name) {
				t.Errorf("%s selects %s", file, unit.Declaration.Name)
			}
			for _, r := range unit.Declaration.Routes {
				if strings.Contains(string(data), r.Method+" "+r.Pattern+"\n") {
					t.Errorf("%s selects %s %s", file, r.Method, r.Pattern)
				}
			}
		}
	}
}
