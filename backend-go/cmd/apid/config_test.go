package main

import (
	"os"
	"strings"
	"testing"
	"time"
)

func TestPrimaryFirestoreConfig(t *testing.T) {
	for _, tc := range []struct {
		project, emulator, input, want string
		refused                        bool
	}{
		{"based-hardware", "", "", "", true},
		{"based-hardware", "", "  ", "", true},
		{"based-hardware", "", "(default)", "", true},
		{"based-hardware", "", "omi-uc2", "", true},
		{"based-hardware", "", " omi-uc1 ", "omi-uc1", false},
		{"based-hardware-dev", "", "omi-uc1", "", true},
		{"based-hardware-dev", "", "(default)", "", false},
		{"demo-apid", "127.0.0.1:8081", "", "", false},
	} {
		t.Setenv("FIRESTORE_DATABASE_ID", tc.input)
		cfg, err := primaryFirestoreConfig(tc.project, tc.emulator)
		if tc.refused {
			if err == nil || !strings.Contains(err.Error(), "FIRESTORE_DATABASE_ID") {
				t.Errorf("%s/%q: expected database refusal, got %v", tc.project, tc.input, err)
			}
			continue
		}
		if err != nil || cfg.Project != tc.project || cfg.Emulator != tc.emulator || cfg.Database != tc.want {
			t.Errorf("%s/%q: docstore config %+v, error %v", tc.project, tc.input, cfg, err)
		}
	}
}

func TestShutdownTimeout(t *testing.T) {
	t.Setenv("SHUTDOWN_SECONDS", "")
	if err := os.Unsetenv("SHUTDOWN_SECONDS"); err != nil {
		t.Fatal(err)
	}
	if got, err := shutdownTimeout(); err != nil || got != 8*time.Second {
		t.Fatalf("default grace = %v, %v", got, err)
	}
	for input, want := range map[string]time.Duration{
		"5": 5 * time.Second, "300": 300 * time.Second, "": 0, "4": 0, "301": 0, "5s": 0,
	} {
		t.Setenv("SHUTDOWN_SECONDS", input)
		if got, err := shutdownTimeout(); got != want || (err == nil) != (want != 0) {
			t.Errorf("SHUTDOWN_SECONDS=%q: got %v, %v", input, got, err)
		}
	}
}
