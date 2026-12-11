package firebaseauth

import (
	"errors"
	"strings"
	"testing"

	"github.com/prometheus/client_golang/prometheus"
)

func TestShadowCompareTable(t *testing.T) {
	t.Parallel()
	cases := []struct {
		edge   EdgeOutcome
		python PythonOutcome
		want   ShadowResult
	}{
		{EdgeAllowed, PythonAccepted, AgreeAllow},
		{EdgeRejected, PythonRejected, AgreeDeny},
		{EdgeAllowed, PythonRejected, EdgeAllowPythonDeny},
		{EdgeRejected, PythonAccepted, EdgeDenyPythonAllow},
		{EdgeUnavailable, PythonAccepted, EdgeUnavailableResult},
		{EdgeUnavailable, PythonRejected, EdgeUnavailableResult},
		{0, PythonAccepted, ShadowInvalid},
		{EdgeAllowed, 0, ShadowInvalid},
		{EdgeOutcome(9), PythonRejected, ShadowInvalid},
		{EdgeAllowed, PythonOutcome(9), ShadowInvalid},
	}
	for _, tc := range cases {
		if got := Compare(tc.edge, tc.python); got != tc.want {
			t.Fatalf("Compare(%d, %d): got %s, want %s", tc.edge, tc.python, got, tc.want)
		}
	}
}

func TestEdgeOutcomeOf(t *testing.T) {
	t.Parallel()
	cases := []struct {
		err  error
		want EdgeOutcome
	}{
		{nil, EdgeAllowed},
		{reject(ReasonExpired), EdgeRejected},
		{errors.Join(errors.New("wrapped"), reject(ReasonSignature)), EdgeRejected},
		{ErrKeysUnavailable, EdgeUnavailable},
		{errors.New("anything else"), EdgeUnavailable},
	}
	for _, tc := range cases {
		if got := EdgeOutcomeOf(tc.err); got != tc.want {
			t.Fatalf("EdgeOutcomeOf(%v): got %d, want %d", tc.err, got, tc.want)
		}
	}
}

// counts reads the shadow counter from reg by label value.
func counts(t *testing.T, reg *prometheus.Registry) map[string]float64 {
	t.Helper()
	families, err := reg.Gather()
	if err != nil {
		t.Fatal(err)
	}
	out := map[string]float64{}
	for _, family := range families {
		if family.GetName() != ShadowMetric {
			continue
		}
		for _, m := range family.GetMetric() {
			labels := m.GetLabel()
			if len(labels) != 1 || labels[0].GetName() != "agree" {
				t.Fatalf("the shadow metric has exactly one label, agree; got %v", labels)
			}
			out[labels[0].GetValue()] = m.GetCounter().GetValue()
		}
	}
	return out
}

func TestShadowMetricCountsEveryOutcome(t *testing.T) {
	t.Parallel()
	reg := prometheus.NewRegistry()
	s, err := NewShadow(reg)
	if err != nil {
		t.Fatal(err)
	}
	before := counts(t, reg)
	if len(before) != 5 {
		t.Fatalf("all five results are exported at zero before any traffic; got %v", before)
	}
	for _, v := range before {
		if v != 0 {
			t.Fatalf("pre-created series must start at zero; got %v", before)
		}
	}
	record := []struct {
		edge   EdgeOutcome
		python PythonOutcome
		times  int
	}{
		{EdgeAllowed, PythonAccepted, 3},
		{EdgeRejected, PythonRejected, 2},
		{EdgeAllowed, PythonRejected, 1},
		{EdgeRejected, PythonAccepted, 4},
		{EdgeUnavailable, PythonAccepted, 1},
		{EdgeUnavailable, PythonRejected, 1},
		{EdgeAllowed, 0, 7}, // invalid: never counted
	}
	for _, r := range record {
		for range r.times {
			s.Record(r.edge, r.python)
		}
	}
	want := map[string]float64{
		"agree_allow": 3, "agree_deny": 2, "edge_allow_python_deny": 1,
		"edge_deny_python_allow": 4, "edge_unavailable": 2,
	}
	got := counts(t, reg)
	if len(got) != len(want) {
		t.Fatalf("label values: got %v, want %v", got, want)
	}
	for label, n := range want {
		if got[label] != n {
			t.Fatalf("%s: got %v, want %v", label, got[label], n)
		}
	}
	for label := range got {
		if strings.ContainsAny(label, ".:/@") {
			t.Fatalf("label value %q looks like an identifier", label)
		}
	}
}

func TestNewShadowNeedsOwnRegistry(t *testing.T) {
	t.Parallel()
	if _, err := NewShadow(nil); err == nil {
		t.Fatal("a nil registerer must be refused")
	}
	reg := prometheus.NewRegistry()
	if _, err := NewShadow(reg); err != nil {
		t.Fatal(err)
	}
	if _, err := NewShadow(reg); err == nil {
		t.Fatal("registering twice on one registry must fail, not double-count")
	}
}

func TestShadowResultNames(t *testing.T) {
	t.Parallel()
	if ShadowInvalid.String() != "invalid" || ShadowResult(99).String() != "invalid" {
		t.Fatal("an invalid result has the invalid name")
	}
	seen := map[string]bool{}
	for _, r := range countedResults() {
		if seen[r.String()] || r.String() == "invalid" {
			t.Fatalf("result %d has name %q", r, r.String())
		}
		seen[r.String()] = true
	}
}

func TestPythonOutcomeOfClose(t *testing.T) {
	t.Parallel()
	cases := []struct {
		code int
		want PythonOutcome
		ok   bool
	}{
		{1008, PythonRejected, true},
		{4001, PythonRejected, true},
		{4004, PythonRejected, true},
		{4003, PythonAccepted, true},
		{4005, PythonAccepted, true},
		{4006, PythonAccepted, true},
		{1000, 0, false},
		{1011, 0, false},
		{1012, 0, false},
		{1013, 0, false},
		{4002, 0, false},
	}
	for _, tc := range cases {
		got, ok := PythonOutcomeOfClose(tc.code)
		if got != tc.want || ok != tc.ok {
			t.Fatalf("close %d: got (%d, %v), want (%d, %v)", tc.code, got, ok, tc.want, tc.ok)
		}
	}
}
