package session

import (
	"slices"
	"testing"
)

func TestASessionIsLockedBeforeTheOneThatFollowsIt(t *testing.T) {
	first := "bss_ffff"
	for SuccessorID(first) > first || SuccessorID(SuccessorID(first)) > first {
		first += "f"
	}
	second := SuccessorID(first)
	third := SuccessorID(second)
	for name, tc := range map[string]struct{ ids, want []string }{
		"none":                     {nil, nil},
		"one":                      {[]string{"b"}, []string{"b"}},
		"by ID":                    {[]string{"c", "a", "b", "a"}, []string{"a", "b", "c"}},
		"a successor":              {[]string{second, "z", first, "a"}, []string{"a", first, second, "z"}},
		"three in a row":           {[]string{third, second, first}, []string{first, second, third}},
		"one closed in the middle": {[]string{third, first}, []string{first, third}},
	} {
		t.Run(name, func(t *testing.T) {
			if got := LockOrder(slices.Clone(tc.ids)); !slices.Equal(got, tc.want) {
				t.Fatalf("order %q, want %q", got, tc.want)
			}
		})
	}
}
