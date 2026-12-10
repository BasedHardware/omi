package apitest

import (
	"encoding/json"
	"go/ast"
	"go/parser"
	"go/token"
	"os"
	"path/filepath"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/rules"
)

// ScanLogs fails the test when the captured log output contains any forbidden string: a
// fixture uid, a seeded body, a key. An empty forbidden string is a mistake in the test and
// fails it too.
func ScanLogs(tb testing.TB, logs []byte, forbidden ...string) {
	tb.Helper()
	for _, problem := range logLeaks(logs, forbidden) {
		tb.Error(problem)
	}
}

func logLeaks(logs []byte, forbidden []string) []string {
	var problems []string
	lines := strings.Split(string(logs), "\n")
	for _, needle := range forbidden {
		if needle == "" {
			problems = append(problems, "ScanLogs was given an empty string: it would match every line")
			continue
		}
		for i, line := range lines {
			if strings.Contains(line, needle) {
				// The needle is not repeated: the failure message is itself a log.
				problems = append(problems, "log line "+strconv.Itoa(i+1)+" contains a forbidden string (argument "+
					strconv.Itoa(slices.Index(forbidden, needle)+1)+")")
				break
			}
		}
	}
	return problems
}

// CheckSeries fails the test when the unit's request-counter series exceed budget. It is
// the arithmetic Server.Mount applies to Config.MaxSeries, for one unit.
func CheckSeries(tb testing.TB, unit apix.Unit, budget int) {
	tb.Helper()
	series := rules.Series(len(unit.Routes), len(unit.Reasons), len(apix.ShellReasons()))
	if series > budget {
		tb.Errorf("unit %s can produce %d request-counter series (%d routes x (%d unit reasons + %d shell reasons)), over its budget of %d",
			unit.Name, series, len(unit.Routes), len(unit.Reasons), len(apix.ShellReasons()), budget)
	}
}

// Departures names where a unit's departures are declared and where they are asserted.
type Departures struct {
	// Design is the path of the unit's DESIGN.md.
	Design string
	// Corpus is the directory of the unit's parity cases; empty when the unit has none.
	Corpus string
	// Tests is a directory of Go tests. A departure whose DESIGN row names, in backticks, a
	// test that exists there is asserted by it. Empty means only parity cases count.
	Tests string
}

// CheckDepartures fails the test when a departure id in the DESIGN note's "Departures"
// section is asserted by nothing: no parity case names it in "rules", and its row names no
// Go test that exists.
func CheckDepartures(tb testing.TB, where Departures) {
	tb.Helper()
	problems, err := departureProblems(where)
	if err != nil {
		tb.Fatal(err)
	}
	for _, problem := range problems {
		tb.Error(problem)
	}
}

func departureProblems(where Departures) ([]string, error) {
	design, err := os.ReadFile(where.Design)
	if err != nil {
		return nil, err
	}
	covered := map[string]bool{}
	if where.Corpus != "" {
		if covered, err = corpusRules(where.Corpus); err != nil {
			return nil, err
		}
	}
	tests := map[string]bool{}
	if where.Tests != "" {
		if tests, err = goTests(where.Tests); err != nil {
			return nil, err
		}
	}
	rows := departureRows(string(design))
	if len(rows) == 0 {
		return []string{where.Design + ": no departure rows under a \"Departures\" heading (a table whose first column is an id such as D3 or A1)"}, nil
	}
	named := regexp.MustCompile("`(Test[A-Z][A-Za-z0-9_]*)`")
	var problems []string
	for _, row := range rows {
		if covered[row.id] {
			continue
		}
		asserted := false
		for _, match := range named.FindAllStringSubmatch(row.text, -1) {
			asserted = asserted || tests[match[1]]
		}
		if !asserted {
			problems = append(problems, "departure "+row.id+" is asserted by no parity case and no existing Go test named in its row")
		}
	}
	return problems, nil
}

type departureRow struct{ id, text string }

// departureRows returns the table rows under a heading that contains "Departures" whose
// first cell starts with an id: a capital letter and digits.
func departureRows(design string) []departureRow {
	id := regexp.MustCompile(`^\|\s*([A-Z][0-9]+)\b`)
	var rows []departureRow
	inSection := false
	for line := range strings.SplitSeq(design, "\n") {
		if strings.HasPrefix(line, "#") {
			inSection = strings.Contains(line, "Departures")
			continue
		}
		if match := id.FindStringSubmatch(line); inSection && match != nil {
			rows = append(rows, departureRow{id: match[1], text: line})
		}
	}
	return rows
}

// corpusRules collects the rule ids named by the parity cases in dir.
func corpusRules(dir string) (map[string]bool, error) {
	covered := map[string]bool{}
	paths, err := filepath.Glob(filepath.Join(dir, "*.json"))
	if err != nil {
		return nil, err
	}
	for _, path := range paths {
		data, err := os.ReadFile(path)
		if err != nil {
			return nil, err
		}
		var parityCase struct {
			Rules []string `json:"rules"`
		}
		if err := json.Unmarshal(data, &parityCase); err != nil {
			return nil, err
		}
		for _, rule := range parityCase.Rules {
			covered[rule] = true
		}
	}
	return covered, nil
}

// goTests collects the names of the Test functions declared in dir.
func goTests(dir string) (map[string]bool, error) {
	paths, err := filepath.Glob(filepath.Join(dir, "*_test.go"))
	if err != nil {
		return nil, err
	}
	tests := map[string]bool{}
	fset := token.NewFileSet()
	for _, path := range paths {
		file, err := parser.ParseFile(fset, path, nil, parser.SkipObjectResolution)
		if err != nil {
			return nil, err
		}
		for _, decl := range file.Decls {
			if fn, ok := decl.(*ast.FuncDecl); ok && fn.Recv == nil && strings.HasPrefix(fn.Name.Name, "Test") {
				tests[fn.Name.Name] = true
			}
		}
	}
	return tests, nil
}
