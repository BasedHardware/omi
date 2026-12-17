package rules_test

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog/rules"
)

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
