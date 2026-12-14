package main

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestRolloutReportsMissingEvidenceWithoutPublishingKeys(t *testing.T) {
	dir := t.TempDir()
	sha := strings.Repeat("a", 40)
	input := filepath.Join(dir, "receipts.json")
	report := filepath.Join(dir, "report.json")
	data := `{"impl_sha":"` + sha + `", "units":{"private-unit-key":[]}, "operations":[], "summaries":{}}`
	if err := os.WriteFile(input, []byte(data), 0o600); err != nil {
		t.Fatal(err)
	}
	status := run([]string{"-rollout", "-python", input, "-go", input, "-output", report, "-commit", sha}, t.Output())
	payload, err := os.ReadFile(report)
	if status != 1 || err != nil || strings.Contains(string(payload), "private-unit-key") ||
		!strings.Contains(string(payload), `"cost_evidence_complete": false`) {
		t.Fatalf("incomplete replay = exit %d, read error %v", status, err)
	}
}
