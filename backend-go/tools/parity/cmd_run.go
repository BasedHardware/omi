package main

import (
	"context"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"os"
	"sort"
	"strings"
)

type runOptions struct {
	unit        string
	heldOut     string
	overlay     string
	mutantsFile string
}

// cmdRun replays a unit's corpus (or every unit's) against the Go draft.
func cmdRun(ctx context.Context, t tree, args []string, stdout, stderr io.Writer) int {
	var opts runOptions
	flags := flag.NewFlagSet("run", flag.ContinueOnError)
	flags.SetOutput(stderr)
	flags.StringVar(&opts.unit, "unit", "", "unit id from parity/units.json; empty runs every unit")
	flags.StringVar(&opts.heldOut, "held-out", "", "directory of recorded cases from outside the repository")
	flags.StringVar(&opts.overlay, "overlay", "", "go build -overlay file: run a mutant without touching the tree")
	flags.StringVar(&opts.mutantsFile, "mutants-file", "", "mutation tally to append to the PARITY line (written by tools/mutate)")
	if err := flags.Parse(args); err != nil || flags.NArg() != 0 {
		return exitSetup
	}
	reg, err := t.registry()
	if err != nil {
		return setupError(stderr, err)
	}
	out := &printer{w: stdout}
	if opts.unit != "" {
		if _, err := reg.unit(opts.unit); err != nil {
			return setupError(stderr, err)
		}
		report := runUnit(ctx, t, reg, opts)
		report.print(out)
		return finish(stderr, out, report.exit())
	}
	total := &unitReport{Unit: "ALL", Python: "-"}
	status := exitOK
	for _, id := range reg.ids() {
		opts.unit = id
		report := runUnit(ctx, t, reg, opts)
		report.print(out)
		status = max(status, report.exit())
		total.Passed, total.Total, total.Failed = total.Passed+report.Passed, total.Total+report.Total, total.Failed+report.Failed
		total.Errors, total.Unexplained, total.CostOver = total.Errors+report.Errors, total.Unexplained+report.Unexplained, total.CostOver+report.CostOver
		total.Executed, total.Comparisons = total.Executed+report.Executed, total.Comparisons+report.Comparisons
		total.RulesUncovered = append(total.RulesUncovered, report.RulesUncovered...)
		total.Stale = append(total.Stale, report.Stale...)
		total.Harness = report.Harness
	}
	out.f("%s\n", total.line())
	return finish(stderr, out, status)
}

func finish(stderr io.Writer, out *printer, status int) int {
	if out.err != nil {
		return setupError(stderr, out.err)
	}
	return status
}

// runUnit produces one unit's report. Nothing here returns an error: every way a run can go
// wrong is a line in the report and exit 2, so the PARITY line is always printed.
func runUnit(ctx context.Context, t tree, reg registry, opts runOptions) *unitReport {
	u, _ := reg.unit(opts.unit)
	report := &unitReport{Unit: opts.unit, CaseFloor: u.CaseFloor, Python: "none", Harness: "unknown"}
	fail := func(err error) *unitReport {
		report.Setup = append(report.Setup, err.Error())
		return report
	}
	digest, err := harnessDigest(t)
	if err != nil {
		return fail(err)
	}
	report.Harness = short(digest)
	corp, err := loadCorpus(t.corpusDir(opts.unit))
	if err != nil {
		return fail(err)
	}
	if corp.manifest == nil {
		return fail(fmt.Errorf("no recorded corpus: parity/corpus/%s/MANIFEST.json is missing (make parity-record UNIT=%s)", opts.unit, opts.unit))
	}
	report.Total, report.Python = len(corp.manifest.Cases), short(corp.manifest.Python.Commit)
	report.RulesUncovered = uncoveredRules(u, corp.cases)
	if report.Stale, err = corp.staleSources(t); err != nil {
		return fail(err)
	}
	report.Setup = append(report.Setup, corp.manifestProblems(opts.unit)...)
	if waiting := corp.unrecorded(); len(waiting) > 0 {
		report.Setup = append(report.Setup, fmt.Sprintf("%d case(s) have no `then` yet: %s (make parity-record UNIT=%s)",
			len(waiting), strings.Join(waiting, ", "), opts.unit))
	}
	cases := corp.recorded()
	if len(report.Setup) > 0 || len(cases) == 0 {
		if len(cases) == 0 {
			report.Setup = append(report.Setup, "zero recorded cases: nothing was executed")
		}
		return report
	}
	held, err := heldOutCases(opts.heldOut)
	if err != nil {
		return fail(err)
	}
	sess, closeSession, err := openSession(ctx, t, opts.overlay, append(append([]*caseFile{}, cases...), held...))
	if err != nil {
		return fail(err)
	}
	if sess.schema, err = loadOpenAPI(corp.dir); err != nil {
		return fail(errors.Join(err, closeSession()))
	}
	results := make([]caseResult, 0, len(cases))
	for _, one := range cases {
		results = append(results, sess.run(ctx, one))
	}
	report.tally(results)
	if len(held) > 0 {
		report.HeldOut = runHeldOut(ctx, sess, held)
	}
	if err := closeSession(); err != nil {
		report.Setup = append(report.Setup, "stop parityd: "+err.Error())
	}
	if opts.mutantsFile != "" {
		if report.Mutants, err = readTally(opts.mutantsFile); err != nil {
			report.Setup = append(report.Setup, err.Error())
		}
	}
	if err := report.write(t); err != nil {
		report.Setup = append(report.Setup, "write report: "+err.Error())
	}
	return report
}

func readTally(path string) (*mutantTally, error) {
	data, err := os.ReadFile(path)
	if err != nil {
		return nil, err
	}
	var tally mutantTally
	if err := json.Unmarshal(data, &tally); err != nil {
		return nil, fmt.Errorf("%s: %w", path, err)
	}
	return &tally, nil
}

// heldOutCases loads recorded cases from a directory outside the repository.
func heldOutCases(dir string) ([]*caseFile, error) {
	if dir == "" {
		return nil, nil
	}
	corp, err := loadCorpus(dir)
	if err != nil {
		return nil, err
	}
	var cases []*caseFile
	for _, one := range corp.cases {
		if one.Then != nil {
			cases = append(cases, one)
		}
	}
	if len(cases) == 0 {
		return nil, fmt.Errorf("HELD_OUT=%s holds no recorded case", dir)
	}
	return cases, nil
}

// runHeldOut replays held-out cases and keeps only what a lane may see: the counts and the
// rule ids that failed, never a case id, a pointer or a value.
func runHeldOut(ctx context.Context, sess *session, cases []*caseFile) *heldOut {
	result := &heldOut{Total: len(cases), FailingRules: []string{}}
	failing := map[string]bool{}
	for _, one := range cases {
		if sess.run(ctx, one).Passed {
			result.Passed++
			continue
		}
		for _, rule := range one.Rules {
			failing[rule] = true
		}
	}
	for rule := range failing {
		result.FailingRules = append(result.FailingRules, rule)
	}
	sort.Strings(result.FailingRules)
	return result
}
