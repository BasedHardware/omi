package main

import (
	"context"
	"errors"
	"flag"
	"fmt"
	"io"
	"sort"
	"strings"
)

type runOptions struct {
	unit    string
	heldOut string
	overlay string
	mutants string
}

// cmdRun replays a unit's corpus (or every unit's) against the Go draft.
func cmdRun(ctx context.Context, t tree, args []string, stdout, stderr io.Writer) int {
	var opts runOptions
	flags := flag.NewFlagSet("run", flag.ContinueOnError)
	flags.SetOutput(stderr)
	flags.StringVar(&opts.unit, "unit", "", "unit id from parity/units.json; empty runs every unit")
	flags.StringVar(&opts.heldOut, "held-out", "", "directory of recorded cases from outside the repository")
	flags.StringVar(&opts.overlay, "overlay", "", "go build -overlay file: run a mutant without touching the tree")
	flags.StringVar(&opts.mutants, "mutants", "", "plan.json written by tools/mutate: run each mutant after the draft and append mutants_killed")
	if err := flags.Parse(args); err != nil || flags.NArg() != 0 {
		return exitSetup
	}
	reg, err := t.registry()
	if err != nil {
		return setupError(stderr, err)
	}
	if err = checkRules(t); err != nil {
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
	report := &unitReport{Unit: opts.unit, Python: "none", Harness: "unknown"}
	fail := func(err error) *unitReport {
		report.Setup = append(report.Setup, err.Error())
		return report
	}
	u, err := reg.unit(opts.unit)
	if err != nil {
		return fail(err)
	}
	report.CaseFloor = u.CaseFloor
	digest, err := harnessDigest(t)
	if err != nil {
		return fail(err)
	}
	report.Harness = short(digest)
	if opts.unit == "gateway" {
		if err := runGateway(ctx, t, u, opts, report); err != nil {
			report.Setup = append(report.Setup, err.Error())
		}
		if err := report.write(t); err != nil {
			return fail(err)
		}
		return report
	}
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
	schema, err := loadOpenAPI(corp.dir)
	if err != nil {
		return fail(err)
	}
	shared, closeBench, err := openBench(ctx, append(append([]*caseFile{}, cases...), held...))
	if err != nil {
		return fail(err)
	}
	sess, stopDraft, err := shared.start(ctx, t, opts.overlay, "draft")
	if err != nil {
		return fail(errors.Join(err, closeBench()))
	}
	sess.schema = schema
	results := make([]caseResult, 0, len(cases))
	for _, one := range cases {
		results = append(results, sess.run(ctx, one))
	}
	report.tally(results)
	if len(held) > 0 {
		report.HeldOut = runHeldOut(ctx, sess, held)
	}
	if err = stopDraft(); err != nil {
		report.Setup = append(report.Setup, "stop parityd: "+err.Error())
	}
	if opts.mutants != "" {
		if report.Mutants, err = runMutants(ctx, t, shared, schema, cases, opts, report); err != nil {
			report.Setup = append(report.Setup, err.Error())
		}
	}
	if err = closeBench(); err != nil {
		report.Setup = append(report.Setup, "close the run: "+err.Error())
	}
	if err = report.write(t); err != nil {
		report.Setup = append(report.Setup, "write report: "+err.Error())
	}
	return report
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
