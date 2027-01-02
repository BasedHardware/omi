package apiddiff

import (
	"errors"
	"fmt"
	"strings"
)

// MinOracleCases is the fewest cases that can make a route oracle_green without an exemption.
const MinOracleCases = 5

// Exemption relaxes the case rules for one route. Nothing exempts a route from a state
// difference or a stub.
type Exemption struct {
	Method string `json:"method"`
	Path   string `json:"path"`
	// MinCases replaces the minimum when set.
	MinCases int `json:"min_cases"`
	// NoErrorCase accepts a route that has no 4xx answer.
	NoErrorCase bool   `json:"no_error_case"`
	Reason      string `json:"reason"`
}

// Oracle is the oracle_green verdict of one route.
type Oracle struct {
	Green bool `json:"oracle_green"`
	// Refusals says why the route is not green.
	Refusals []string `json:"refusals,omitempty"`
	// Exemption is the reason of the exemption the route was judged under.
	Exemption string `json:"exemption,omitempty"`
}

// Gate holds the case rules of the oracle_green bar.
type Gate struct {
	minCases   int
	exemptions map[string]Exemption
}

// NewGate refuses a minimum below MinOracleCases, and an exemption that names no manifest
// route, gives no reason or relaxes nothing.
func NewGate(minCases int, routes []Route, exemptions []Exemption) (Gate, error) {
	if minCases < MinOracleCases {
		return Gate{}, fmt.Errorf("the minimum case count can only be raised above %d", MinOracleCases)
	}
	known := map[string]bool{}
	for _, r := range routes {
		known[r.Method+" "+r.Path] = true
	}
	g := Gate{minCases: minCases, exemptions: map[string]Exemption{}}
	for _, e := range exemptions {
		key := e.Method + " " + e.Path
		_, repeated := g.exemptions[key]
		switch {
		case !known[key]:
			return Gate{}, fmt.Errorf("exemption for %s, which the manifest does not have", key)
		case repeated:
			return Gate{}, fmt.Errorf("two exemptions for %s", key)
		case strings.TrimSpace(e.Reason) == "":
			return Gate{}, fmt.Errorf("the exemption for %s needs a reason", key)
		case e.MinCases < 0 || e.MinCases >= minCases:
			return Gate{}, fmt.Errorf("the exemption for %s must set min_cases between 1 and %d", key, minCases-1)
		case e.MinCases == 0 && !e.NoErrorCase:
			return Gate{}, errors.New("the exemption for " + key + " relaxes nothing")
		}
		g.exemptions[key] = e
	}
	return g, nil
}

// Judge fills in the verdict of every route. It reports whether every route that has cases is
// green: a route without cases is refused, and does not fail a run about other routes.
func (g Gate) Judge(report *Report) bool {
	green := true
	byRoute := make([][]Result, len(report.Routes))
	for _, result := range report.Results {
		byRoute[result.RouteIndex] = append(byRoute[result.RouteIndex], result)
	}
	for i := range report.Routes {
		route := &report.Routes[i]
		route.Oracle = g.judge(route.Route, byRoute[i])
		green = green && (route.Oracle.Green || len(byRoute[i]) == 0)
	}
	return green
}

func (g Gate) judge(route Route, results []Result) *Oracle {
	var out Oracle
	refuse := func(format string, args ...any) { out.Refusals = append(out.Refusals, fmt.Sprintf(format, args...)) }
	least, exemption := g.minCases, g.exemptions[route.Method+" "+route.Path]
	if exemption.MinCases > 0 {
		least = exemption.MinCases
	}
	out.Exemption = exemption.Reason

	successes, errorCases := 0, 0
	for _, result := range results {
		python, goSide := result.Python, result.Go
		if len(result.Differences) > 0 {
			refuse("case %d differs: %s", result.Case, summarize(result.Differences))
			continue
		}
		switch {
		case python.Status < 400 && goSide.Status < 400:
			successes++
		case clientError(python.Status) && clientError(goSide.Status):
			errorCases++
		}
	}
	if len(results) < least {
		refuse("%d of at least %d cases", len(results), least)
	}
	if successes == 0 {
		refuse("no matching success case")
	}
	if errorCases == 0 && !exemption.NoErrorCase {
		refuse("no matching 4xx case, such as 400, 403 or 404")
	}
	if route.Stubs == nil {
		refuse("the manifest does not report stubs: dump it with apid --dump-routes --stubs")
	}
	for _, stub := range route.Stubs {
		refuse("unit %s wires the stub %s behind this route", route.Unit, stub)
	}
	out.Green = len(out.Refusals) == 0
	return &out
}

func clientError(status int) bool { return status >= 400 && status < 500 }

// summarize names the first stored-state difference, or else the first of any kind: a read that
// writes differently matters more than the answer that hides it.
func summarize(diffs []string) string {
	first := diffs[0]
	for _, diff := range diffs {
		if strings.HasPrefix(diff, "state/") {
			first = diff
			break
		}
	}
	if len(diffs) > 1 {
		return fmt.Sprintf("%s (and %d more)", first, len(diffs)-1)
	}
	return first
}
