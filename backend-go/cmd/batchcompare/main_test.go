package main

import (
	"bytes"
	"encoding/json"
	"io"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/batchcompare"
)

func testRecord(side string) batchcompare.Record {
	record := batchcompare.Record{
		Schema: batchcompare.Schema,
		Envelope: batchcompare.Envelope{
			Side: side, ImplSHA: strings.Repeat("a", 40), PolicyDigest: strings.Repeat("b", 64),
			Case: "hidden-case", EmittedAt: "2026-01-02T00:00:00Z",
		},
		Key:         batchcompare.Key{Owner: "hidden-owner", Subject: batchcompare.Subject{Kind: "upload", ID: "hidden-upload"}, Boundary: "intake", Seq: 1},
		Disposition: "accepted",
	}
	if side == "python" {
		record.Envelope.Route, record.Envelope.Emitter = "py-firestore", "py-store-tap"
	} else {
		record.Envelope.Route, record.Envelope.Emitter = "go-all", batchcompare.GoReplayEmitter
	}
	return record
}

func streamFile(t *testing.T, dir, name string, record batchcompare.Record) string {
	t.Helper()
	data, err := batchcompare.Encode(record)
	if err != nil {
		t.Fatal(err)
	}
	path := filepath.Join(dir, name)
	if err := os.WriteFile(path, append(data, '\n'), 0o600); err != nil {
		t.Fatal(err)
	}
	return path
}

func TestExitCodesAndValueFreeReport(t *testing.T) {
	t.Parallel()
	for _, test := range []struct {
		name, disposition, commit string
		want                      int
	}{
		{"parity", "accepted", strings.Repeat("a", 40), 0},
		{"difference", "busy", strings.Repeat("a", 40), 1},
		{"incompatible commit", "accepted", strings.Repeat("c", 40), 2},
		{"invalid flag", "accepted", "bad-commit", 2},
	} {
		t.Run(test.name, func(t *testing.T) {
			t.Parallel()
			dir := t.TempDir()
			python := streamFile(t, dir, "python.jsonl", testRecord("python"))
			goRecord := testRecord("go")
			goRecord.Disposition = test.disposition
			goInput := streamFile(t, dir, "go.jsonl", goRecord)
			output := filepath.Join(dir, "report.json")
			var stderr bytes.Buffer
			if code := run([]string{"-python", python, "-go", goInput, "-output", output, "-commit", test.commit}, &stderr); code != test.want {
				t.Fatalf("exit %d want %d, %s", code, test.want, &stderr)
			}
			if test.want == 2 {
				if _, err := os.Stat(output); !os.IsNotExist(err) || strings.Contains(stderr.String(), dir) {
					t.Fatal("input error created output or disclosed a path")
				}
				return
			}
			checkSecureReport(t, output, test.want)
		})
	}
}

func checkSecureReport(t *testing.T, path string, wantedGaps int) {
	t.Helper()
	info, err := os.Stat(path)
	if err != nil || info.Mode().Perm() != 0o600 {
		t.Fatalf("insecure output mode: %v; %v", info, err)
	}
	data, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	var report batchcompare.Report
	if err := json.Unmarshal(data, &report); err != nil || report.GateCount != wantedGaps {
		t.Fatalf("report: %+v; %v", report, err)
	}
	for _, private := range []string{"hidden-case", "hidden-owner", "hidden-upload", "accepted", "busy", strings.Repeat("a", 40)} {
		if bytes.Contains(data, []byte(private)) {
			t.Fatalf("report leaked a value: %q", private)
		}
	}
}

func TestRefusesExistingReport(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	python := streamFile(t, dir, "python.jsonl", testRecord("python"))
	goInput := streamFile(t, dir, "go.jsonl", testRecord("go"))
	out := filepath.Join(dir, "report.json")
	marker := []byte("original bytes")
	if err := os.WriteFile(out, marker, 0o600); err != nil {
		t.Fatal(err)
	}
	var stderr bytes.Buffer
	if got := run([]string{"-python", python, "-go", goInput, "-output", out, "-commit", strings.Repeat("a", 40)}, &stderr); got != 2 {
		t.Fatalf("expected refusal, got %d", got)
	}
	data, err := os.ReadFile(out)
	if err != nil || !bytes.Equal(data, marker) {
		t.Fatalf("existing report changed: %v", err)
	}
	matches, err := filepath.Glob(filepath.Join(dir, ".batchcompare-*"))
	if err != nil || len(matches) != 0 {
		t.Fatalf("temporary report leaked: %v", err)
	}
}

func TestRefusesGitWorktreeThroughSymlink(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	tree := filepath.Join(dir, "repo")
	sub := filepath.Join(tree, "subdir")
	if err := os.MkdirAll(sub, 0o700); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(tree, ".git"), []byte("gitdir: linked-worktree"), 0o600); err != nil {
		t.Fatal(err)
	}
	link := filepath.Join(dir, "looks-outside")
	if err := os.Symlink(sub, link); err != nil {
		t.Fatal(err)
	}
	for _, path := range []string{sub, link} {
		if err := writeReport(filepath.Join(path, "report.json"), batchcompare.Report{}); err == nil {
			t.Fatal("accepted Git worktree output")
		}
	}
}

func TestFinalRejectsAmbiguousCounters(t *testing.T) {
	t.Parallel()
	path := filepath.Join(t.TempDir(), "final.json")
	for _, counters := range []string{`"reads":22,"reads":20`, `"reads":22,"Reads":20`} {
		if err := os.WriteFile(path, []byte(`{"firestore":{`+counters+`,"writes":0}}`), 0o600); err != nil {
			t.Fatal(err)
		}
		if _, err := readFinal(path); err == nil {
			t.Errorf("accepted ambiguous Firestore evidence %s", counters)
		}
	}
	raw := []byte(`{"uploads":[{"owner":"o","id":"u","speech_ms":1,"paid":{"gpu":1},"text":[]}],"firestore":{"reads":20,"writes":0}}`)
	if err := os.WriteFile(path, raw, 0o600); err != nil {
		t.Fatal(err)
	}
	if state, err := readFinal(path); err != nil || len(state.Uploads) != 1 || state.Uploads[0].Paid["gpu"] != 1 {
		t.Fatalf("valid metrics failed to decode: %v", err)
	}
}

func TestRejectOversizedEvidence(t *testing.T) {
	t.Parallel()
	// Whitespace keeps the JSON valid even at the byte limit. A truncated
	// prefix must never be accepted as complete evidence.
	path := filepath.Join(t.TempDir(), "final.json")
	if err := os.WriteFile(path, []byte("{}"+strings.Repeat(" ", maxInputBytes-1)), 0o600); err != nil {
		t.Fatal(err)
	}
	if _, err := readFinal(path); err == nil {
		t.Fatal("accepted oversized final state")
	}
	data, err := batchcompare.Encode(testRecord("python"))
	if err != nil {
		t.Fatal(err)
	}
	line := string(data) + strings.Repeat(" ", (1<<20)-len(data)-1) + "\n"
	var lines []io.Reader
	for range maxInputBytes / len(line) {
		lines = append(lines, strings.NewReader(line))
	}
	lines = append(lines, bytes.NewReader(data))
	if _, err := scanStream(io.MultiReader(lines...), "python", ""); err == nil {
		t.Fatal("accepted oversized stream")
	}
}
