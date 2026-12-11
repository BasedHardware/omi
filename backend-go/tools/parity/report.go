package main

import (
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"sort"
	"strings"
)

// maxFailureLines caps the console: a failing unit must not flood an agent's context. The
// full detail is one file read away, in .parity/<unit>/.
const maxFailureLines = 20

// unitReport is one unit's run: the PARITY line's fields and the per-case detail.
type unitReport struct {
	Unit           string       `json:"unit"`
	Passed         int          `json:"passed"`
	Total          int          `json:"total"`
	Failed         int          `json:"failed"`
	Errors         int          `json:"errors"`
	Unexplained    int          `json:"unexplained"`
	CostOver       int          `json:"cost_over"`
	RulesUncovered []string     `json:"rules_uncovered"`
	Stale          []string     `json:"stale_sources"`
	Executed       int          `json:"executed"`
	Comparisons    int          `json:"comparisons"`
	Python         string       `json:"python"`
	Harness        string       `json:"harness"`
	CaseFloor      int          `json:"case_floor"`
	Setup          []string     `json:"setup_errors,omitempty"`
	Cases          []caseResult `json:"cases"`
	Mutants        *mutantTally `json:"mutants,omitempty"`
	HeldOut        *heldOut     `json:"held_out,omitempty"`
}

type heldOut struct {
	Passed       int      `json:"passed"`
	Total        int      `json:"total"`
	FailingRules []string `json:"failing_rules"`
}

// mutantTally is what a mutation run found: how many broken drafts the corpus noticed.
type mutantTally struct {
	Killed int `json:"killed"`
	// Total counts the mutants that built; one that did not build proves nothing either way.
	Total     int            `json:"total"`
	Unbuilt   int            `json:"unbuilt"`
	Survivors []string       `json:"survivors,omitempty"`
	MustKill  []string       `json:"must_kill_survivors,omitempty"`
	Results   []mutantResult `json:"results"`
}

func (r *unitReport) tally(results []caseResult) {
	r.Cases = results
	for _, one := range results {
		r.Executed++
		r.Comparisons += one.Comparisons
		switch {
		case one.Error != "":
			r.Errors++
			r.Failed++
		case one.Passed:
			r.Passed++
		default:
			r.Failed++
			for _, d := range one.Differences {
				if !d.cost() {
					r.Unexplained++
				}
			}
			if one.costOver() {
				r.CostOver++
			}
		}
	}
	// A manifest case that never executed is a failure, not a smaller denominator.
	if missing := r.Total - r.Executed; missing > 0 {
		r.Failed += missing
	}
}

func (r *unitReport) score() float64 {
	if r.Total == 0 {
		return 0
	}
	return float64(r.Passed) / float64(r.Total)
}

// exit maps the report to the command's status: 2 when the run could not be trusted, 1 for
// parity failures, 0 only when every gate holds.
func (r *unitReport) exit() int {
	switch {
	case len(r.Setup) > 0, r.Errors > 0, len(r.Stale) > 0, r.Executed == 0, r.Executed != r.Total:
		return exitSetup
	case r.Passed != r.Total, r.Unexplained > 0, r.CostOver > 0, len(r.RulesUncovered) > 0, r.Total < r.CaseFloor:
		return exitDiff
	case r.HeldOut != nil && r.HeldOut.Passed != r.HeldOut.Total:
		return exitDiff
	case r.Mutants != nil && !r.Mutants.passes():
		return exitDiff
	}
	return exitOK
}

// passes requires every must-kill mutant killed and the overall rate at the threshold. A run
// in which no mutant built did not measure anything, so it does not pass.
func (m *mutantTally) passes() bool {
	return len(m.MustKill) == 0 && m.Total > 0 && float64(m.Killed) >= mutantKillThreshold*float64(m.Total)
}

func boolDigit(b bool) int {
	if b {
		return 1
	}
	return 0
}

// line is the one PARITY line a run ends with.
func (r *unitReport) line() string {
	line := fmt.Sprintf("PARITY unit=%s score=%.2f passed=%d total=%d failed=%d errors=%d unexplained=%d cost_over=%d "+
		"rules_uncovered=%d stale=%d executed=%d comparisons=%d python=%s harness=%s",
		r.Unit, r.score(), r.Passed, r.Total, r.Failed, r.Errors, r.Unexplained, r.CostOver,
		len(r.RulesUncovered), boolDigit(len(r.Stale) > 0), r.Executed, r.Comparisons, r.Python, r.Harness)
	if r.Mutants != nil {
		line += fmt.Sprintf(" mutants_killed=%d/%d", r.Mutants.Killed, r.Mutants.Total)
	}
	return line
}

// print writes the capped failure lines, any notes, and the PARITY line last.
func (r *unitReport) print(out *printer) {
	shown := 0
	for _, one := range r.Cases {
		if one.Passed || shown >= maxFailureLines {
			continue
		}
		shown++
		if one.Error != "" {
			out.f("FAIL %s rules=%s error: %s\n", one.ID, strings.Join(one.Rules, ","), firstLine(one.Error))
			continue
		}
		first := one.Differences[0]
		out.f("FAIL %s rules=%s %s %s\n", one.ID, strings.Join(one.Rules, ","), first.Pointer, first.Kind)
	}
	if hidden := r.Failed - shown; hidden > 0 && r.Executed > 0 {
		out.f("... %d more failing case(s): .parity/%s/failures.md\n", hidden, r.Unit)
	}
	for _, problem := range r.Setup {
		out.f("SETUP %s\n", firstLine(problem))
	}
	if len(r.Stale) > 0 {
		out.f("STALE python sources changed since recording: %s (make parity-record UNIT=%s)\n", strings.Join(r.Stale, ", "), r.Unit)
	}
	if len(r.RulesUncovered) > 0 {
		out.f("UNCOVERED rules with no case: %s\n", strings.Join(r.RulesUncovered, ", "))
	}
	if r.Total < r.CaseFloor {
		out.f("FLOOR %d recorded case(s), the unit's floor is %d\n", r.Total, r.CaseFloor)
	}
	if r.Mutants != nil {
		for _, result := range r.Mutants.Results {
			if result.Kind == "package_test" {
				out.f("PACKAGE-TEST-KILL %s %s %s\n", result.label(), result.TestPackage, result.KilledBy)
			}
		}
		for _, survivor := range r.Mutants.Survivors {
			out.f("SURVIVED %s\n", survivor)
		}
		if r.Mutants.Unbuilt > 0 {
			out.f("UNBUILT %d mutant(s) did not build and are not counted\n", r.Mutants.Unbuilt)
		}
	}
	if r.HeldOut != nil {
		out.f("HELD_OUT passed=%d total=%d failing_rules=%s\n", r.HeldOut.Passed, r.HeldOut.Total, strings.Join(r.HeldOut.FailingRules, ","))
	}
	out.f("%s\n", r.line())
}

func firstLine(text string) string {
	line, _, _ := strings.Cut(text, "\n")
	return line
}

// write stores the full report and a readable failure list under .parity/<unit>/.
func (r *unitReport) write(t tree) error {
	dir := t.goPath(".parity/" + r.Unit)
	if err := os.MkdirAll(dir, 0o755); err != nil {
		return err
	}
	data, err := json.MarshalIndent(r, "", "  ")
	if err != nil {
		return err
	}
	var md strings.Builder
	fmt.Fprintf(&md, "# Parity failures: %s\n\n`%s`\n", r.Unit, r.line())
	for _, one := range r.Cases {
		if one.Passed {
			continue
		}
		fmt.Fprintf(&md, "\n## %s\n\nRules: %s\n\n", one.ID, strings.Join(one.Rules, ", "))
		if one.Error != "" {
			fmt.Fprintf(&md, "Could not run: %s\n", one.Error)
			continue
		}
		md.WriteString("| Pointer | Kind | Python | Go |\n| --- | --- | --- | --- |\n")
		for _, d := range one.Differences {
			fmt.Fprintf(&md, "| `%s` | %s | `%s` | `%s` |\n", d.Pointer, d.Kind, cell(d.Want), cell(d.Got))
		}
	}
	return errors.Join(
		os.WriteFile(filepath.Join(dir, "report.json"), append(data, '\n'), 0o644),
		os.WriteFile(filepath.Join(dir, "failures.md"), []byte(md.String()), 0o644),
	)
}

func cell(text string) string { return strings.ReplaceAll(text, "|", "\\|") }

// uncoveredRules lists the unit's contract rule ids that no case names.
func uncoveredRules(u unit, cases []*caseFile) []string {
	covered := map[string]bool{}
	for _, one := range cases {
		for _, rule := range one.Rules {
			covered[rule] = true
		}
	}
	var missing []string
	for _, rule := range u.Rules {
		if !covered[rule] {
			missing = append(missing, rule)
		}
	}
	sort.Strings(missing)
	return missing
}
