package main

import "testing"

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
