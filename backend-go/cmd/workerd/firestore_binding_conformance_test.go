package main

import (
	"encoding/json"
	"os"
	"strings"
	"testing"
)

// TestPL1002FirestoreBinding uses the same expected project/database pairs as
// the Python client factory test. Configuration is read without opening Firestore.
func TestPL1002FirestoreBinding(t *testing.T) {
	t.Parallel()
	data, err := os.ReadFile("../../../backend/tests/fixtures/firestore_database_binding.json")
	if err != nil {
		t.Fatal(err)
	}
	var cases []struct {
		Name     string  `json:"name"`
		Project  string  `json:"project"`
		Emulator string  `json:"emulator"`
		Input    *string `json:"input"`
		Expected *string `json:"expected"`
		Refused  bool    `json:"refused"`
	}
	if err := json.Unmarshal(data, &cases); err != nil {
		t.Fatal(err)
	}
	if len(cases) == 0 {
		t.Fatal("no Firestore binding cases")
	}
	for _, tc := range cases {
		t.Run(tc.Name, func(t *testing.T) {
			t.Parallel()
			env := fixtureEnv()
			env["FIRESTORE_PROJECT"] = tc.Project
			if tc.Input != nil {
				env["FIRESTORE_DATABASE_ID"] = *tc.Input
			}
			if tc.Emulator != "" {
				env["FIRESTORE_EMULATOR_HOST"] = tc.Emulator
			}

			cfg, err := readConfig(envLookup(env), false)
			if tc.Refused {
				if err == nil || !strings.Contains(err.Error(), "FIRESTORE_DATABASE_ID") {
					t.Fatalf("expected database binding refusal, got %v", err)
				}
				return
			}
			if err != nil {
				t.Fatal(err)
			}
			if tc.Expected == nil {
				t.Fatal("accepted case must declare its expected database")
			}
			if cfg.firestoreProject != tc.Project || cfg.firestoreDatabase != *tc.Expected {
				t.Fatalf("bound to %q/%q, want %q/%q",
					cfg.firestoreProject, cfg.firestoreDatabase, tc.Project, *tc.Expected)
			}
		})
	}
}
