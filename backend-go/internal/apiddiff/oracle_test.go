package apiddiff

import (
	"strings"
	"testing"
)

func TestNewGateRefusesLooseExemptions(t *testing.T) {
	routes := []Route{{Method: "GET", Path: "/a"}}
	good := Exemption{Method: "GET", Path: "/a", MinCases: 1, Reason: "r"}
	if _, err := NewGate(MinOracleCases, routes, []Exemption{good}); err != nil {
		t.Fatal(err)
	}
	change := func(f func(*Exemption)) []Exemption {
		e := good
		f(&e)
		return []Exemption{e}
	}
	for want, exemptions := range map[string][]Exemption{
		"does not have":   change(func(e *Exemption) { e.Method = "POST" }),
		"two exemptions":  {good, good},
		"needs a reason":  change(func(e *Exemption) { e.Reason = " " }),
		"between 1 and 4": change(func(e *Exemption) { e.MinCases = MinOracleCases }),
		"relaxes nothing": change(func(e *Exemption) { e.MinCases = 0 }),
	} {
		if _, err := NewGate(MinOracleCases, routes, exemptions); err == nil || !strings.Contains(err.Error(), want) {
			t.Errorf("want %q, got %v", want, err)
		}
	}
}

func TestJudgeIgnoresRoutesWithoutCasesOnlyForTheRun(t *testing.T) {
	routes := []Route{{Method: "GET", Path: "/a", Stubs: []string{}}, {Method: "GET", Path: "/b", Stubs: []string{}}}
	var results []Result
	for i, status := range []int{200, 200, 200, 404, 404} {
		results = append(results, Result{Case: i + 1, Python: Response{Status: status}, Go: Response{Status: status}})
	}
	g, err := NewGate(MinOracleCases, routes, nil)
	if err != nil {
		t.Fatal(err)
	}
	report := Summarize(routes, results)
	if !g.Judge(&report) || !report.Routes[0].Oracle.Green || report.Routes[1].Oracle.Green {
		t.Fatal(report.Routes[0].Oracle, report.Routes[1].Oracle)
	}
	// A server error is not an error case: both servers can be down.
	results[3].Python.Status, results[3].Go.Status = 503, 503
	results[4] = results[3]
	report = Summarize(routes, results)
	if g.Judge(&report) || !strings.Contains(report.Routes[0].Oracle.Refusals[0], "no matching 4xx case") {
		t.Fatal(report.Routes[0].Oracle)
	}
}
