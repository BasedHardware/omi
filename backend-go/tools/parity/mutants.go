package main

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"
	"os/exec"
	"strings"
)

// mutantKillThreshold is the share of mutants the corpus must notice. parity/mutations.json
// states the same number for readers; TestCommittedMutationListMatchesTheCode keeps them equal.
const mutantKillThreshold = 0.8

// plannedMutant is one entry of the plan.json tools/mutate writes.
type plannedMutant struct {
	ID          string `json:"id"`
	Operator    string `json:"operator"`
	File        string `json:"file"`
	Line        int    `json:"line"`
	Class       string `json:"class,omitempty"`
	MustKill    bool   `json:"must_kill"`
	Detail      string `json:"detail"`
	Overlay     string `json:"overlay"`
	TestPackage string `json:"test_package,omitempty"`
}

type mutantPlan struct {
	Unit    string          `json:"unit"`
	Seed    uint64          `json:"seed"`
	Mutants []plannedMutant `json:"mutants"`
}

// mutantResult is what the corpus did with one mutant.
type mutantResult struct {
	plannedMutant
	// Outcome is killed, survived or unbuilt.
	Outcome string `json:"outcome"`
	// KilledBy names the first failing replay case or the failing Go test.
	KilledBy string `json:"killed_by,omitempty"`
	Kind     string `json:"kind,omitempty"`
}

func (m plannedMutant) label() string {
	label := fmt.Sprintf("%s:%d %s", m.File, m.Line, m.Operator)
	if m.MustKill {
		label += " must-kill:" + m.Class
	}
	return label
}

func readPlan(path, unit string) (*mutantPlan, error) {
	data, err := os.ReadFile(path)
	if err != nil {
		return nil, err
	}
	var plan mutantPlan
	if err := json.Unmarshal(data, &plan); err != nil {
		return nil, fmt.Errorf("%s: %w", path, err)
	}
	if plan.Unit != unit {
		return nil, fmt.Errorf("%s is a plan for unit %q, not %q", path, plan.Unit, unit)
	}
	if len(plan.Mutants) == 0 {
		return nil, fmt.Errorf("%s holds no mutant", path)
	}
	return &plan, nil
}

// runMutants replays every planned mutant. An eligible survivor can also be
// killed by a package test that passes on the unmutated draft.
func runMutants(ctx context.Context, t tree, shared *bench, schema *openAPI, cases []*caseFile, opts runOptions, baseline *unitReport) (*mutantTally, error) {
	if opts.overlay != "" {
		return nil, fmt.Errorf("-mutants and -overlay cannot be combined: the baseline must be the working tree")
	}
	if baseline.Passed != baseline.Total || baseline.Errors > 0 || baseline.Executed != baseline.Total {
		return nil, fmt.Errorf("mutation run skipped: the unmutated draft does not pass every case, so a failing case would not show that a mutant was noticed")
	}
	plan, err := readPlan(opts.mutants, opts.unit)
	if err != nil {
		return nil, err
	}
	tally := &mutantTally{Results: make([]mutantResult, 0, len(plan.Mutants))}
	testedPackages := map[string]bool{}
	for _, m := range plan.Mutants {
		if err := ctx.Err(); err != nil {
			return nil, err
		}
		result := mutantResult{plannedMutant: m, Outcome: "survived"}
		sess, stop, err := shared.start(ctx, t, m.Overlay, "mutant-"+m.ID)
		if err != nil {
			result.Outcome, result.Kind = "unbuilt", firstLine(err.Error())
			tally.Unbuilt++
			tally.Results = append(tally.Results, result)
			if m.MustKill {
				tally.MustKill = append(tally.MustKill, result.label())
			}
			continue
		}
		sess.schema = schema
		for i, one := range cases {
			if kind := mutationDifference(baseline.Cases[i], sess.run(ctx, one)); kind != "" {
				result.Outcome, result.KilledBy, result.Kind = "killed", one.ID, kind
				break
			}
		}
		if err := stop(); err != nil {
			return nil, fmt.Errorf("stop mutant %s: %w", m.ID, err)
		}
		if result.Outcome == "survived" && !m.MustKill && m.TestPackage != "" {
			if !testedPackages[m.TestPackage] {
				failed, err := runPackageTests(ctx, t, m.TestPackage, "")
				if err != nil {
					return nil, fmt.Errorf("baseline package %s: %w", m.TestPackage, err)
				}
				if failed != "" {
					return nil, fmt.Errorf("baseline package %s: %s fails without a mutant", m.TestPackage, failed)
				}
				testedPackages[m.TestPackage] = true
			}
			failed, err := runPackageTests(ctx, t, m.TestPackage, m.Overlay)
			if err != nil {
				return nil, fmt.Errorf("mutant %s package %s: %w", m.ID, m.TestPackage, err)
			}
			if failed != "" {
				result.Outcome, result.KilledBy, result.Kind = "killed", failed, "package_test"
			}
		}
		tally.record(result)
	}
	return tally, nil
}

func runPackageTests(ctx context.Context, t tree, packages, overlay string) (string, error) {
	args := []string{"test", "-json", "-count=1"}
	if overlay != "" {
		args = append(args, "-overlay", overlay)
	}
	cmd := exec.CommandContext(ctx, "go", append(args, strings.Fields(packages)...)...)
	cmd.Dir = t.goPath("")
	output, err := cmd.Output()
	if err == nil {
		return "", nil
	}
	if ctx.Err() != nil {
		return "", ctx.Err()
	}
	var exit *exec.ExitError
	if errors.As(err, &exit) && exit.ExitCode() == 1 {
		failed, parseErr := failedGoTest(bytes.NewReader(output))
		if parseErr != nil {
			return "", parseErr
		}
		if failed != "" {
			return failed, nil
		}
	}
	return "", fmt.Errorf("go test did not report a failed test: %w\n%s", err, output)
}

func failedGoTest(out io.Reader) (string, error) {
	events := json.NewDecoder(out)
	for {
		var event struct {
			Action string `json:"Action"`
			Test   string `json:"Test"`
		}
		err := events.Decode(&event)
		if errors.Is(err, io.EOF) {
			return "", nil
		}
		if err != nil {
			return "", fmt.Errorf("read go test events: %w", err)
		}
		if event.Action == "fail" && event.Test != "" {
			return event.Test, nil
		}
	}
}

func mutationDifference(baseline, mutant caseResult) string {
	if mutant.Error != "" {
		return "error"
	}
	if len(mutant.Differences) > 0 {
		return mutant.Differences[0].Kind
	}
	// Python's budget can hide extra operations relative to the Go draft.
	var compared comparison
	compared.costs(baseline.observedCost, mutant.observedCost)
	if len(compared.differences) > 0 {
		return compared.differences[0].Kind
	}
	return ""
}

func (m *mutantTally) record(result mutantResult) {
	m.Total++
	m.Results = append(m.Results, result)
	if result.Outcome == "killed" {
		m.Killed++
		return
	}
	m.Survivors = append(m.Survivors, result.label())
	if result.MustKill {
		m.MustKill = append(m.MustKill, result.label())
	}
}
