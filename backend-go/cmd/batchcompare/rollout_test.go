package main

import (
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batchcompare"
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
	status := run([]string{"-rollout", "-python", input, "-go", input, "-output", report, "-commit", sha,
		"-python-commit", sha}, t.Output())
	payload, err := os.ReadFile(report)
	if status != 1 || err != nil || strings.Contains(string(payload), "private-unit-key") ||
		!strings.Contains(string(payload), `"cost_evidence_complete": false`) {
		t.Fatalf("incomplete replay = exit %d, read error %v", status, err)
	}
}

func TestRolloutRequiresBothImplementationCommits(t *testing.T) {
	dir := t.TempDir()
	goSHA, pythonSHA := strings.Repeat("a", 40), strings.Repeat("b", 40)
	at := time.Date(2026, 12, 14, 8, 0, 0, 0, time.UTC)
	evidence := batchcompare.RolloutEvidence{
		Units:             map[string][]batchcompare.RolloutSettlement{"unit": {{Outcome: "settled", At: at}}},
		CostObservedUnits: []string{"unit"},
		Billed:            &batchcompare.FirestoreOperations{Reads: new(uint64), Writes: new(uint64)},
		Summaries: map[string][]batchcompare.RolloutSummary{
			"close": {{CaptureEnd: at, Finished: at, Durable: at.Add(time.Second)}},
		},
	}
	writeEvidence := func(path, sha string) {
		t.Helper()
		evidence.ImplSHA = sha
		data, err := json.Marshal(evidence)
		if err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(path, data, 0o600); err != nil {
			t.Fatal(err)
		}
	}
	goInput, pythonInput := filepath.Join(dir, "go.json"), filepath.Join(dir, "python.json")
	writeEvidence(goInput, goSHA)
	for _, tc := range []struct {
		name, evidenceSHA, expectedSHA string
		want                           int
	}{
		{"matched", pythonSHA, pythonSHA, 0},
		{"missing expected Python commit", pythonSHA, "", 2},
		{"invalid expected Python commit", pythonSHA, "invalid", 2},
		{"missing Python evidence commit", "", pythonSHA, 2},
		{"stale Python evidence commit", strings.Repeat("c", 40), pythonSHA, 2},
	} {
		t.Run(tc.name, func(t *testing.T) {
			writeEvidence(pythonInput, tc.evidenceSHA)
			report := filepath.Join(t.TempDir(), "report.json")
			args := []string{"-rollout", "-python", pythonInput, "-go", goInput, "-output", report, "-commit", goSHA}
			if tc.expectedSHA != "" {
				args = append(args, "-python-commit", tc.expectedSHA)
			}
			if got := run(args, t.Output()); got != tc.want {
				t.Fatalf("rollout = exit %d, want %d", got, tc.want)
			}
			data, err := os.ReadFile(report)
			if tc.want != 0 {
				if !os.IsNotExist(err) {
					t.Fatalf("invalid evidence left a report: read error %v", err)
				}
				return
			}
			var got struct {
				PythonImplSHA string `json:"python_impl_sha"`
				GoImplSHA     string `json:"go_impl_sha"`
			}
			if err != nil || json.Unmarshal(data, &got) != nil || got.PythonImplSHA != pythonSHA || got.GoImplSHA != goSHA {
				t.Fatalf("report did not contain the expected revisions: %+v, read error %v", got, err)
			}
		})
	}
}
