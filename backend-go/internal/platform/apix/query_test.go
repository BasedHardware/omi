package apix_test

import (
	"slices"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func scalar(values ...string) apix.Input {
	return apix.Input{Query: func(string) []string { return values }}
}

func TestQueryScalarPresenceAndIssues(t *testing.T) {
	t.Parallel()
	if got, issues := apix.QueryString(scalar("ignored", ""), "q"); got != "" || issues != nil {
		t.Fatalf("%q %+v", got, issues)
	}
	_, missing := apix.QueryInt(scalar(), "n")
	_, badInt := apix.QueryInt(scalar("1", " 1.1 "), "n")
	_, badBool := apix.QueryBool(scalar(""), "n")
	for _, tc := range []struct {
		issues []apix.Issue
		kind   string
		input  any
	}{
		{missing, "missing", nil}, {badInt, "int_parsing", " 1.1 "}, {badBool, "bool_parsing", ""},
	} {
		if len(tc.issues) != 1 || tc.issues[0].Type != tc.kind || !slices.Equal(tc.issues[0].Loc, []any{"query", "n"}) || tc.issues[0].Input != tc.input || tc.issues[0].Msg == "" {
			t.Errorf("%+v", tc)
		}
	}
}

func TestQueryScalarCoercions(t *testing.T) {
	t.Parallel()
	for i, raw := range []string{"1", "True", "t", "ON", "yes", "Y", "0", "False", "F", "off", "NO", "n"} {
		got, issues := apix.QueryBool(scalar("bad", raw), "b")
		if got != (i < 6) || issues != nil {
			t.Errorf("%q: %t %+v", raw, got, issues)
		}
	}
	for raw, want := range map[string]int{"-01.00": -1, "+2": 2, "1_000": 1000, "0": 0} {
		got, issues := apix.QueryInt(scalar("bad", " "+raw+" "), "n")
		if got != want || issues != nil {
			t.Errorf("%q: %d %+v", raw, got, issues)
		}
	}
	for _, raw := range []string{"", "1__0", "_1", "1e3", "0xff", "9999999999999999999999"} {
		if _, issues := apix.QueryInt(scalar(raw), "n"); len(issues) != 1 {
			t.Errorf("accepted %q", raw)
		}
	}
}
