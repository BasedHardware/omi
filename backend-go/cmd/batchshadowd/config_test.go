package main

import (
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

const localDB = "postgres://shadow@127.0.0.1/batch_shadow?sslmode=disable"

func serveEnv(t *testing.T) map[string]string {
	t.Helper()
	path := filepath.Join(t.TempDir(), "cohort")
	if err := os.WriteFile(path, nil, 0o600); err != nil {
		t.Fatal(err)
	}
	return map[string]string{
		"DATABASE_URL": localDB, "FIRESTORE_PROJECT": "based-hardware-dev",
		"BATCH_SHADOW_NAMESPACE": "batch_pipeline_dev", "BATCH_SHADOW_COHORT_FILE": path,
	}
}

func mapLookup(values map[string]string) lookupEnv {
	return func(key string) (string, bool) {
		value, ok := values[key]
		return value, ok
	}
}

func TestShadowConfigDefaultsAndDisabledIngest(t *testing.T) {
	t.Parallel()
	env := serveEnv(t)
	cfg, err := readConfig(mapLookup(env), nil, true)
	if err != nil {
		t.Fatal(err)
	}
	if !cfg.ingest || len(cfg.cohort) != 0 || cfg.poll != 10*time.Minute || cfg.maxUnits != 200 ||
		cfg.retention != 14*24*time.Hour || cfg.readsPerHour != 2000 || cfg.readsPerDay != 36000 {
		t.Fatalf("unexpected shadow defaults")
	}
	env["BATCH_SHADOW_INGEST"] = "false"
	cfg, err = readConfig(mapLookup(env), nil, true)
	if err != nil || cfg.ingest {
		t.Fatalf("could not disable ingest: %v", err)
	}
}

func TestForbiddenEnvironmentRefusesEveryCommand(t *testing.T) {
	t.Parallel()
	for _, key := range []string{
		"ENCRYPTION_SECRET", "OMI_LLM_GATEWAY_URL", "OMI_LLM_GATEWAY_SERVICE_TOKEN",
		"LLM_GATEWAY_SERVICE_TOKEN", "SONIOX_API_KEY", "BUCKET_PRIVATE_CLOUD_SYNC",
		"OBJECT_LAKE_KMS_KEY", "WORKER_FINALIZATION_ARCHIVE_ENABLED", "WORKER_MERGE_RETRACTION_ORIGIN", "STUB_URL",
	} {
		for _, serve := range []bool{true, false} {
			if _, err := readConfig(mapLookup(serveEnv(t)), []string{key + "="}, serve); err == nil {
				t.Errorf("accepted an explicitly empty %s", key)
			}
		}
	}
}

func TestCohortRefusesInvalidDuplicateAndOversizedFiles(t *testing.T) {
	t.Parallel()
	lines := make([]string, 0, 26)
	for i := range 26 {
		lines = append(lines, fmt.Sprintf("uid%d", i))
	}
	cases := []struct {
		name, input string
		want        int
	}{
		{"empty", "", 0},
		{"newline and CRLF", "uid-a\r\nuid_B\n", 2},
		{"at limit", strings.Join(lines[:25], "\n"), 25},
		{"oversized", strings.Join(lines, "\n"), -1},
		{"duplicate", "uid\nuid", -1},
		{"blank line", "uid\n\n", -1},
		{"path", "uid/path", -1},
		{"reserved", "__uid__", -1},
		{"too long", strings.Repeat("a", 129), -1},
		{"whitespace", "uid ", -1},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			got, err := readCohort(strings.NewReader(tc.input))
			if (err != nil) != (tc.want < 0) || (err == nil && len(got) != tc.want) {
				t.Fatalf("read %d cohort entries, error=%v", len(got), err)
			}
		})
	}
}

func TestShadowFirestoreScopeMustMatchTheStage(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		project, database, namespace, emulator string
		want                                   bool
	}{
		{"based-hardware", "omi-uc1", "batch_pipeline_prod", "", true},
		{"based-hardware", " (default) ", "batch_pipeline_prod", "", false},
		{"based-hardware", "", "batch_pipeline_prod", "", false},
		{"based-hardware", "unknown", "batch_pipeline_prod", "", false},
		{"based-hardware", "omi-uc1", "batch_pipeline_dev", "", false},
		{"based-hardware-dev", "omi-uc1", "batch_pipeline_dev", "", false},
		{"based-hardware-dev", "", "batch_pipeline_prod", "", false},
		{"emulator-123", "", "batch_pipeline_dev", "127.0.0.1:8081", true},
		{"based-hardware", "", "batch_pipeline_prod", "127.0.0.1:8081", false},
		{"emulator-123", "", "batch_pipeline_dev_backup", "", false},
		{"invalid_project", "", "batch_pipeline_dev", "", false},
	} {
		env := serveEnv(t)
		env["FIRESTORE_PROJECT"], env["FIRESTORE_DATABASE_ID"], env["BATCH_SHADOW_NAMESPACE"] = tc.project, tc.database, tc.namespace
		if tc.emulator != "" {
			env["FIRESTORE_EMULATOR_HOST"] = tc.emulator
		}
		if _, err := readConfig(mapLookup(env), nil, true); (err == nil) != tc.want {
			t.Errorf("project %q, database %q, namespace %q: %v", tc.project, tc.database, tc.namespace, err)
		}
	}
}

func TestDatabaseURLAlwaysRequiresTheDedicatedDatabase(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		url  string
		want bool
	}{
		{localDB, true},
		{"postgres://shadow@[::1]/batch_shadow?sslmode=disable", true},
		{"postgres://workerd@127.0.0.1:5432/workerd", false},
		{"postgres://shadow@[::1]/test?sslmode=disable", false},
		{"postgres://shadow@127.0.0.1/batch_shadow?dbname=workerd", false},
		{"postgres://shadow@postgres.example/batch_shadow?sslmode=require", true},
		{"postgres://shadow@postgres.example/batch_shadow?sslmode=prefer", false},
		{"postgres://shadow@postgres.example/batch_shadow?sslmode=disable", false},
		{"postgres://shadow@127.0.0.1,postgres.example/batch_shadow?sslmode=disable", false},
		{"postgres://shadow@postgres.example/workerd?sslmode=require", false},
		{"postgres://shadow@postgres.example/batch_shadow?dbname=workerd&sslmode=require", false},
		{"postgres://127.0.0.1/test", false},
		{"user=shadow dbname=test host=localhost", false},
	} {
		if got := validDatabaseURL(tc.url); got != tc.want {
			t.Errorf("validDatabaseURL(%q) = %t, want %t", tc.url, got, tc.want)
		}
	}
}

func TestShadowLimitsFailClosed(t *testing.T) {
	t.Parallel()
	for name, value := range map[string]string{
		"BATCH_SHADOW_INGEST":                   "maybe",
		"BATCH_SHADOW_POLL_SECONDS":             "9",
		"BATCH_SHADOW_MAX_UNITS_PER_PASS":       "501",
		"BATCH_SHADOW_FIRESTORE_READS_PER_HOUR": "0",
		"BATCH_SHADOW_FIRESTORE_READS_PER_DAY":  "0",
		"BATCH_SHADOW_RETENTION_DAYS":           "-1",
	} {
		env := serveEnv(t)
		env[name] = value
		if _, err := readConfig(mapLookup(env), nil, true); err == nil {
			t.Errorf("accepted %s=%s", name, value)
		}
	}
}

func TestPollIntervalLeavesHalfTheDailyReadBudget(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		poll, perDay string
		ok           bool
	}{
		{"60", "36000", false},  // 25 owners x 1441 passes = 36025 marker reads
		{"121", "35700", false}, // 715 polls including the immediate startup pass
		{"120", "36000", false}, // startup adds 25 reads to 720 polls
		{"120", "36050", true},  // 18025 = exactly half
		{"600", "36000", true},
		{"600", "7000", false}, // 3625 > 3500
	} {
		env := serveEnv(t)
		env["BATCH_SHADOW_POLL_SECONDS"], env["BATCH_SHADOW_FIRESTORE_READS_PER_DAY"] = tc.poll, tc.perDay
		_, err := readConfig(mapLookup(env), nil, true)
		if (err == nil) != tc.ok {
			t.Errorf("poll=%s perDay=%s: err=%v, want ok=%t", tc.poll, tc.perDay, err, tc.ok)
		}
	}
}
