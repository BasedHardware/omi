package main

import (
	"bytes"
	"encoding/json"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"
)

func TestImportedObservationsRequireExactCorpus(t *testing.T) {
	t.Parallel()
	corpusPath := filepath.Join("corpus", "conformance-gaps.json")
	corpus, err := os.ReadFile(corpusPath)
	if err != nil {
		t.Fatal(err)
	}
	var fixture struct {
		Cases []replayCase `json:"cases"`
	}
	if err := json.Unmarshal(corpus, &fixture); err != nil {
		t.Fatal(err)
	}
	if len(fixture.Cases) != 41 {
		t.Fatalf("want 41 fixture cases, got %d", len(fixture.Cases))
	}
	for i := range fixture.Cases {
		side := &observation{Status: "completed", Derived: map[string]any{}, Effects: map[string]any{}}
		fixture.Cases[i].Python, fixture.Cases[i].Go = side, side
	}
	renamed := slices.Clone(fixture.Cases)
	renamed[0].Name = "wrong-corpus-case"
	duplicate := slices.Clone(fixture.Cases)
	duplicate[1] = duplicate[0]
	reordered := slices.Clone(fixture.Cases)
	slices.Reverse(reordered)
	digest := corpusSHA256(corpus)
	tests := []struct {
		name   string
		cases  []replayCase
		digest string
		reject string
	}{
		{"one case against 41", fixture.Cases[:1], digest, "missing observation"},
		{"extra case", append(slices.Clone(fixture.Cases), renamed[0]), digest, "unexpected observation case name"},
		{"duplicate at full count", duplicate, digest, "duplicate observation case name"},
		{"renamed case", renamed, digest, "unexpected observation case name"},
		{"different hash with identical names", fixture.Cases, corpusSHA256(append(slices.Clone(corpus), '\n')), "SHA-256"},
		{"missing hash", fixture.Cases, "", "SHA-256"},
		{"complete reordered capture", reordered, digest, ""},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			t.Parallel()
			dir := t.TempDir()
			source := filepath.Join(dir, "observations.json")
			output := filepath.Join(dir, "report.json")
			raw, err := json.Marshal(map[string]any{"corpus_sha256": tt.digest, "cases": tt.cases})
			if err != nil {
				t.Fatal(err)
			}
			if writeErr := os.WriteFile(source, raw, 0o600); writeErr != nil {
				t.Fatal(writeErr)
			}
			var stdout, stderr bytes.Buffer
			status := run(t.Context(), []string{
				"-corpus", corpusPath, "-observations", source, "-output", output, "-commit", strings.Repeat("a", 40),
			}, &stdout, &stderr)
			payload, err := os.ReadFile(output)
			if err != nil {
				t.Fatalf("exit %d, stderr %s: %v", status, &stderr, err)
			}
			var got report
			if err := json.Unmarshal(payload, &got); err != nil {
				t.Fatal(err)
			}
			if got.CorpusSHA256 != digest {
				t.Fatalf("report did not identify the selected corpus: %q", got.CorpusSHA256)
			}
			if tt.reject == "" {
				if status != 0 || got.Matched != 41 || len(got.OperationTable) != 41 || got.InputError != "" {
					t.Fatalf("complete capture rejected: exit %d, %d matched, stderr %s", status, got.Matched, &stderr)
				}
				return
			}
			if status != 2 || !strings.Contains(got.InputError, tt.reject) || stdout.Len() != 0 {
				t.Fatalf("wrong failure: exit %d, input error %q, stdout %q", status, got.InputError, &stdout)
			}
			if got.Diagnostic == nil || got.Diagnostic.CohortGate != "closed" || got.Diagnostic.R7OperationBudget["status"] != "invalid" {
				t.Fatalf("invalid input did not close the gate and invalidate R7: %+v", got.Diagnostic)
			}
			if len(got.Cases) != 0 || len(got.OperationTable) != 0 || len(got.CostRows) != 0 {
				t.Fatal("invalid file was compared or reported as case evidence")
			}
		})
	}
}

func TestPrivateImportComparesAndRedacts(t *testing.T) {
	t.Parallel()
	corpus := []byte(`{"cases":[{"name":"private-first"},{"name":"private-second"}]}`)
	digest := corpusSHA256(corpus)
	python := &observation{
		Status: "private-status", Derived: map[string]any{}, Effects: map[string]any{},
		Document: map[string]any{"private-field": "private-text"},
	}
	candidate := *python
	candidate.Document = map[string]any{"private-field": "different-private-text"}
	candidate.Cost.TokenBasis = "private-basis"
	candidate.Cost.Firestore.DocumentReads = 5
	candidate.FirestoreOperationSources = map[string]operationSource{"users/private-owner": {Reads: 5}}
	cases := []replayCase{
		{Name: "private-second", Errors: map[string]string{"go": "private-error"}},
		{Name: "private-first", Python: python, Go: &candidate},
	}
	raw, err := json.Marshal(map[string]any{"commit_sha": strings.Repeat("a", 40), "corpus_sha256": digest, "cases": cases})
	if err != nil {
		t.Fatal(err)
	}
	result, err := compareImportedObservations(raw, corpus, strings.Repeat("a", 40), digest, true)
	if err != nil {
		t.Fatal(err)
	}
	if result.Failed != 1 || result.Unexplained == 0 || len(result.Cases) != 2 ||
		result.Cases[0].Name != "case-001" || result.OperationTable[0].GoReads != 5 ||
		result.CostRows[0].Case != "case-001" || result.Cases[1].Errors["comparison"] != "execution_error" {
		t.Fatalf("private import lost case results: %+v", result)
	}
	payload, err := json.Marshal(result)
	if err != nil {
		t.Fatal(err)
	}
	if bytes.Contains(payload, []byte("private-")) {
		t.Fatalf("private value in report: %s", payload)
	}

	for _, invalid := range [][]byte{
		bytes.ReplaceAll(raw, []byte(strings.Repeat("a", 40)), []byte(strings.Repeat("b", 40))),
		bytes.ReplaceAll(raw, []byte(digest), []byte(strings.Repeat("0", 64))),
		bytes.ReplaceAll(raw, []byte("private-first"), []byte("private-second")),
		bytes.ReplaceAll(raw, []byte("private-first"), []byte("private-unknown")),
		[]byte(`{"corpus_sha256":"` + digest + `","cases":[]}`),
	} {
		if _, err := compareImportedObservations(invalid, corpus, strings.Repeat("a", 40), digest, true); err == nil ||
			strings.Contains(err.Error(), "private-first") || strings.Contains(err.Error(), "private-unknown") {
			t.Fatalf("invalid capture must fail without disclosing case names: %v", err)
		}
	}
}

func TestKeyedObservationImportStillRejectsCI(t *testing.T) {
	t.Setenv("CI", "true")
	dir := t.TempDir()
	corpus := filepath.Join(dir, "corpus.json")
	if err := os.WriteFile(corpus, []byte(`{"cases":[]}`), 0o600); err != nil {
		t.Fatal(err)
	}
	output := filepath.Join(dir, "report.json")
	args := []string{
		"-corpus", corpus, "-observations", filepath.Join(dir, "unopened-observations.json"),
		"-output", output, "-commit", strings.Repeat("a", 40),
		"-test-key-file", filepath.Join(dir, "unopened-key"),
	}
	var stdout, stderr bytes.Buffer
	if status := run(t.Context(), args, &stdout, &stderr); status != 2 ||
		!strings.Contains(stderr.String(), "CI may only read reviewed synthetic replay corpora") {
		t.Fatalf("keyed import did not reach the corpus guard: exit %d, stderr %s", status, &stderr)
	}
	if _, err := os.Stat(output); !os.IsNotExist(err) {
		t.Fatalf("guard rejection produced an output: %v", err)
	}
}

func TestPrivateObservationFileRequires0600(t *testing.T) {
	t.Parallel()
	path := filepath.Join(t.TempDir(), "capture.json")
	if err := os.WriteFile(path, []byte("{}"), 0o600); err != nil {
		t.Fatal(err)
	}
	if err := os.Chmod(path, 0o640); err != nil {
		t.Fatal(err)
	}
	if _, err := loadObservationFile(path, true); err == nil {
		t.Fatal("group-readable capture passed the private input guard")
	}
	if err := os.Chmod(path, 0o600); err != nil {
		t.Fatal(err)
	}
	if raw, err := loadObservationFile(path, true); err != nil || string(raw) != "{}" {
		t.Fatalf("private capture could not be read: %v", err)
	}
}
