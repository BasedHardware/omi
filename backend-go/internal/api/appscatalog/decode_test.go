package appscatalog

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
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
			q := query{in: apix.Input{Query: func(string) []string { return []string{"9", c.raw} }}}
			got := q.whole("limit", 20, c.low, c.top)
			if got != c.want || (c.issue == "" && len(q.issues) != 0) || (c.issue != "" && (len(q.issues) != 1 || q.issues[0].Type != c.issue || q.issues[0].Input != c.raw)) {
				t.Fatalf("limit = %d, issues = %+v; want %d, %s", got, q.issues, c.want, c.issue)
			}
		})
	}
}
