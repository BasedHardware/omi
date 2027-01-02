package apiddiff

import "slices"

// Route mirrors the apid route dump.
type Route struct {
	Unit      string `json:"unit"`
	Method    string `json:"method"`
	Path      string `json:"path"`
	Effect    string `json:"effect"`
	Mountable bool   `json:"mountable_in_mode"`
	// Stubs names the providers behind the route that do nothing. It is nil when the dump does
	// not report them.
	Stubs []string `json:"stubs,omitzero"`
}

const (
	getMethod  = "GET"
	headMethod = "HEAD"
)

// Eligible requires both manifest approval and a safe verb.
func (r Route) Eligible() bool {
	return r.initialState() == "uncovered"
}

func (r Route) initialState() string {
	if !r.Mountable || (r.Effect != "pure_read" && r.Effect != "read_with_cache") {
		return "excluded"
	}
	if r.Method != getMethod && r.Method != headMethod {
		return "unsupported_method"
	}
	return "uncovered"
}

// Result identifies a case by its one-based input position.
type Result struct {
	Case        int      `json:"case"`
	RouteIndex  int      `json:"route_index"`
	Python      Response `json:"python"`
	Go          Response `json:"go"`
	Differences []string `json:"differences,omitempty"`
}

// Summary describes coverage and nearest-rank Go minus Python latency in microseconds.
type Summary struct {
	Route
	State   string  `json:"state"`
	Cases   int     `json:"cases"`
	Failed  int     `json:"failed"`
	Samples int     `json:"samples"`
	Delta   []int64 `json:"p50_p95_p99_delta_us,omitempty"`
	// Oracle is set only by a Gate.
	Oracle *Oracle `json:"oracle,omitempty"`
}

// Report keeps manifest and input order independent of worker scheduling.
type Report struct {
	Uncovered int       `json:"uncovered"`
	Routes    []Summary `json:"routes"`
	Results   []Result  `json:"results"`
	Failed    int       `json:"failed"`
	// Refused reports that a Gate kept a route with cases from being oracle_green.
	Refused bool `json:"oracle_refused,omitempty"`
}

type samples struct{ python, goTimes []int64 }

// Summarize includes excluded and uncovered routes. Only completed pairs contribute latency.
func Summarize(routes []Route, results []Result) Report {
	r := Report{Routes: make([]Summary, len(routes)), Results: results}
	times := make([]samples, len(routes))
	for i, route := range routes {
		r.Routes[i] = Summary{Route: route, State: route.initialState()}
	}
	for _, v := range results {
		s := &r.Routes[v.RouteIndex]
		s.Cases++
		if len(v.Differences) > 0 {
			s.Failed++
			r.Failed++
		}
		if v.Python.Error == "" && v.Go.Error == "" {
			t := &times[v.RouteIndex]
			t.python = append(t.python, v.Python.Micros)
			t.goTimes = append(t.goTimes, v.Go.Micros)
		}
	}
	for i, t := range times {
		s := &r.Routes[i]
		if s.Cases == 0 {
			if s.State == "uncovered" {
				r.Uncovered++
			}
			continue
		}
		s.State = "match"
		if s.Failed > 0 {
			s.State = "mismatch"
		}
		s.Samples = len(t.python)
		if s.Samples == 0 {
			continue
		}
		slices.Sort(t.python)
		slices.Sort(t.goTimes)
		for _, p := range []int{50, 95, 99} {
			j := (s.Samples*p - 1) / 100
			s.Delta = append(s.Delta, t.goTimes[j]-t.python[j])
		}
	}
	return r
}
