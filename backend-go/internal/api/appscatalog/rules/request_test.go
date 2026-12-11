package rules_test

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog/rules"
)

func TestQueryIntParsesAndBounds(t *testing.T) {
	t.Parallel()
	none := rules.Bound{}
	cases := []struct {
		name     string
		raw      string
		low, top rules.Bound
		want     int
		issue    string
	}{
		{"digits", "20", rules.Limit(1), rules.Limit(100), 20, ""},
		{"a zero-fraction float text", "20.0", rules.Limit(1), rules.Limit(100), 20, ""},
		{"padded", " 7 ", none, none, 7, ""},
		{"exponent", "2e1", none, none, 0, "int_parsing"},
		{"fraction rounded by float64", "2.00000000000000001", none, none, 0, "int_parsing"},
		{"digit separator", "1_2.00", none, none, 12, ""},
		{"invalid separator", "1__2", none, none, 0, "int_parsing"},
		{"text", "many", none, none, 0, "int_parsing"},
		{"a fraction", "2.5", none, none, 0, "int_parsing"},
		{"empty", "", none, none, 0, "int_parsing"},
		{"below the minimum", "0", rules.Limit(1), rules.Limit(100), 0, "greater_than_equal"},
		{"above the maximum", "101", rules.Limit(1), rules.Limit(100), 0, "less_than_equal"},
		{"negative offset", "-1", rules.Limit(0), none, 0, "greater_than_equal"},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			t.Parallel()
			got, issue := rules.QueryInt("limit", c.raw, c.low, c.top)
			switch {
			case c.issue == "" && (issue != nil || got != c.want):
				t.Fatalf("QueryInt = %d, %+v; want %d", got, issue, c.want)
			case c.issue != "" && (issue == nil || issue.Type != c.issue || issue.Field != "limit" || issue.Input != c.raw):
				t.Fatalf("QueryInt issue = %+v, want %s", issue, c.issue)
			}
		})
	}
}

func TestQueryFloatParsesAndBounds(t *testing.T) {
	t.Parallel()
	if got, issue := rules.QueryFloat("rating", "4.5", rules.Limit(0), rules.Limit(5)); issue != nil || got != 4.5 {
		t.Fatalf("QueryFloat = %v, %+v", got, issue)
	}
	for raw, want := range map[string]string{"NaN": "less_than_equal", "0x1p1": "float_parsing", "high": "float_parsing", "-0.1": "greater_than_equal", "5.1": "less_than_equal"} {
		if _, issue := rules.QueryFloat("rating", raw, rules.Limit(0), rules.Limit(5)); issue == nil || issue.Type != want {
			t.Fatalf("QueryFloat(%q) issue = %+v, want %s", raw, issue, want)
		}
	}
}

func TestQueryBoolAcceptsPydanticsSpellings(t *testing.T) {
	t.Parallel()
	for _, raw := range []string{"1", "true", "True", "t", "yes", "Y", "on"} {
		if got, issue := rules.QueryBool("my_apps", raw); issue != nil || !got {
			t.Fatalf("QueryBool(%q) = %v, %+v", raw, got, issue)
		}
	}
	for _, raw := range []string{"0", "false", "F", "no", "n", "OFF"} {
		if got, issue := rules.QueryBool("my_apps", raw); issue != nil || got {
			t.Fatalf("QueryBool(%q) = %v, %+v", raw, got, issue)
		}
	}
	if _, issue := rules.QueryBool("my_apps", "maybe"); issue == nil || issue.Type != "bool_parsing" {
		t.Fatalf("QueryBool issue = %+v", issue)
	}
}
