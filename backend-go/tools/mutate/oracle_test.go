package main

import (
	"os"
	"path/filepath"
	"slices"
	"testing"
)

func TestMutationPathsLimitSamplingToOwnedMountedSource(t *testing.T) {
	t.Parallel()
	root := t.TempDir()
	const mounted = "internal/api/demo/unit.go"
	const staged = "internal/api/demo/slice_next.go"
	const foreign = "cmd/other/mount.go"
	for _, rel := range []string{mounted, staged, foreign} {
		path := filepath.Join(root, goDir, rel)
		if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(path, []byte("package demo\n"), 0o600); err != nil {
			t.Fatal(err)
		}
	}
	registry := filepath.Join(root, goDir, "parity", "units.json")
	if err := os.MkdirAll(filepath.Dir(registry), 0o755); err != nil {
		t.Fatal(err)
	}
	for _, tc := range []struct {
		name, paths string
		want        []string
	}{
		{"default", `[]`, []string{goDir + "/" + staged, goDir + "/" + mounted}},
		{"mounted slice", `["` + mounted + `"]`, []string{goDir + "/" + mounted}},
		{"foreign source", `["` + mounted + `","` + foreign + `"]`, nil},
	} {
		contents := `{"units":{"demo":{"go_paths":["internal/api/demo/**"],"mutation_paths":` + tc.paths + `}}}`
		if err := os.WriteFile(registry, []byte(contents), 0o600); err != nil {
			t.Fatal(err)
		}
		got, err := unitFiles(root, "demo")
		if (err != nil) != (tc.want == nil) || !slices.Equal(got, tc.want) {
			t.Fatalf("%s: sources = %v, error = %v, want %v", tc.name, got, err, tc.want)
		}
	}
}

func TestSecondaryOracleKeepsHTTPAndMustKillMutantsOnReplay(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		file, class, want string
	}{
		{"backend-go/cmd/apid/mount_edge.go", "", "./cmd/apid"},
		{"backend-go/cmd/apid/main.go", "", ""},
		{"backend-go/cmd/parityd/unit_edge.go", "", ""},
		{"backend-go/internal/adapters/edgestore/maps.go", "", "./internal/adapters/edgestore"},
		{"backend-go/internal/adapters/entitlementstore/plans.go", "", "./internal/adapters/entitlementstore"},
		{"backend-go/internal/adapters/entitlementstore/plans.go", "fenced-write", ""},
		{"backend-go/cmd/apid/mount_edge.go", "paid-call", ""},
		{"backend-go/internal/api/edge/handlers.go", "", ""},
		{"backend-go/internal/api/entitlements/unit.go", "", ""},
		{"backend-go/internal/api/entitlements/rules/plan.go", "", "./internal/api/entitlements/rules ./internal/adapters/entitlementstore"},
		{"backend-go/internal/api/entitlements/rules/plan.go", "fenced-write", ""},
		{"backend-go/internal/api/edge/staticmap.go", "", "./internal/api/edge"},
		{"backend-go/internal/api/edge/staticmap.go", "paid-call", ""},
	} {
		t.Run(tc.file+"/"+tc.class, func(t *testing.T) {
			t.Parallel()
			got := secondaryOracle(tc.file, tc.class)
			if got != tc.want {
				t.Fatalf("secondary oracle = %q, want %q", got, tc.want)
			}
		})
	}
}
