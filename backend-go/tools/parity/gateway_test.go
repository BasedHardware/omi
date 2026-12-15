package main

import (
	"encoding/json"
	"fmt"
	"testing"
)

func TestGatewayRequiresExactlyOneTerminalResultPerCase(t *testing.T) {
	for _, tc := range []struct {
		name    string
		actions []string
		want    int
	}{
		{"pass", []string{"run", "output", "pass"}, exitOK},
		{"difference", []string{"output", "fail"}, exitDiff},
		{"emulator failure", []string{"fail"}, exitSetup},
		{"no observation", []string{"pass"}, exitSetup},
		{"missing", nil, exitSetup},
		{"skipped", []string{"skip"}, exitSetup},
		{"duplicate", []string{"pass", "pass"}, exitSetup},
	} {
		t.Run(tc.name, func(t *testing.T) {
			var raw string
			for _, action := range tc.actions {
				raw += fmt.Sprintf(`{"Test":"%s/example","Action":"%s","Output":"oracle_test.go:10: gateway observation complete"}`, gatewayOracle, action)
			}
			r := &unitReport{Total: 1}
			if err := gatewayResults([]byte(raw), nil, map[string]json.RawMessage{"example": nil}, r); err != nil {
				r.Setup = append(r.Setup, err.Error())
			}
			if r.exit() != tc.want {
				t.Fatalf("exit %d, want %d", r.exit(), tc.want)
			}
		})
	}
}
