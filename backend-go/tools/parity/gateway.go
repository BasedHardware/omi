package main

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"os"
	"os/exec"
	"sort"
	"strings"
)

// Gateway has a service-token front, typed claim seeds and a drained ledger.
// Reuse its HTTP oracle and account for each named replay in the shared report.
const gatewayOracle = "TestTheGoUnitAnswersTheCorpusAsThePythonGatewayDid"

func runGateway(ctx context.Context, t tree, u unit, opts runOptions, r *unitReport) error {
	if opts.heldOut != "" || opts.mutants != "" {
		return fmt.Errorf("gateway does not support held-out cases or mutation plans")
	}
	data, err := os.ReadFile(t.goPath("parity/go_port_vectors/gateway_http/recorded/python_recorded.json"))
	if err != nil {
		return err
	}
	var golden struct {
		Commit  string                     `json:"python_commit"`
		Cases   map[string]json.RawMessage `json:"cases"`
		Sources map[string]string          `json:"sources"`
	}
	if err = json.Unmarshal(data, &golden); err != nil {
		return err
	}
	r.Total, r.Python = len(golden.Cases), short(golden.Commit)
	if len(golden.Commit) != 40 {
		return fmt.Errorf("incomplete gateway recording")
	}
	for _, source := range append(u.PythonSources, "backend-go/parity/corpus/gateway") {
		digest, err := sourceDigest(t, source)
		if err != nil {
			return err
		}
		if digest != golden.Sources[source] {
			r.Stale = append(r.Stale, source)
		}
	}
	if len(r.Stale) > 0 {
		return nil
	}
	args := []string{"test", "-json", "-count=1", "-run", "^" + gatewayOracle + "$"}
	if opts.overlay != "" {
		args = append(args, "-overlay", opts.overlay)
	}
	cmd := exec.CommandContext(ctx, "go", append(args, "./cmd/gatewayd")...)
	cmd.Dir = t.goPath(".")
	cmd.Env = append(os.Environ(), "TEST_FIRESTORE_REQUIRED=1")
	raw, runErr := cmd.Output()
	return gatewayResults(raw, runErr, golden.Cases, r)
}

func gatewayResults(raw []byte, runErr error, expected map[string]json.RawMessage, r *unitReport) error {
	events := json.NewDecoder(bytes.NewReader(raw))
	observed := make(map[string]bool)
	var results []caseResult
	for events.More() {
		var e struct{ Test, Action, Output string }
		if err := events.Decode(&e); err != nil {
			return err
		}
		id, ok := strings.CutPrefix(e.Test, gatewayOracle+"/")
		if ok && e.Action == "output" && strings.HasSuffix(strings.TrimSpace(e.Output), ": gateway observation complete") {
			observed[id] = true
		}
		if !ok || (e.Action != "pass" && e.Action != "fail" && e.Action != "skip") {
			continue
		}
		if _, ok := expected[id]; !ok {
			return fmt.Errorf("unexpected or repeated gateway case %q", id)
		}
		delete(expected, id)
		one := caseResult{ID: id, Passed: e.Action == "pass"}
		if !observed[id] || e.Action == "skip" {
			one.Passed = false
			one.Error = "gateway replay did not complete"
		} else {
			one.Comparisons = 1
		}
		if e.Action == "fail" && observed[id] {
			one.Differences = []difference{{Pointer: "/", Kind: "gateway_replay"}}
		}
		results = append(results, one)
	}
	sort.Slice(results, func(i, j int) bool { return results[i].ID < results[j].ID })
	r.tally(results)
	if len(expected) != 0 || (runErr != nil && r.Unexplained == 0) {
		return fmt.Errorf("incomplete gateway replay (%d missing), run go test ./cmd/gatewayd -run %s for details", len(expected), gatewayOracle)
	}
	return nil
}
