package usercontent

import (
	"encoding/json"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func TestScalarQueryParity(t *testing.T) {
	t.Parallel()
	q := map[string][]string{"limit": {"bad", "1_2.00"}, "offset": {"2.0"}, "include_stats": {"Y"}}
	in := apix.Input{Query: func(k string) []string { return q[k] }}
	r, e := page(false)(in)
	if e != nil || r.Limit != 12 || r.Offset != 2 {
		t.Fatalf("page %+v, %v", r, e)
	}
	p, e := peopleOptions(true)(in)
	if e != nil || !p.options.Stats {
		t.Fatalf("people %+v, %v", p, e)
	}
}

func TestPageValidationReportsBothBoundsInOrder(t *testing.T) {
	t.Parallel()
	q := map[string][]string{"limit": {"101.0"}, "offset": {"-1"}}
	_, err := page(false)(apix.Input{Query: func(k string) []string { return q[k] }})
	if err == nil || err.Status != 422 {
		t.Fatalf("expected validation error, got %v", err)
	}
	var issues []struct {
		Type  string `json:"type"`
		Input string `json:"input"`
		Msg   string `json:"msg"`
	}
	wire, e := json.Marshal(err.Detail)
	if e != nil || json.Unmarshal(wire, &issues) != nil || len(issues) != 2 ||
		issues[0].Type != "less_than_equal" || issues[0].Input != "101.0" || issues[0].Msg != "Input should be less than or equal to 100" ||
		issues[1].Type != "greater_than_equal" || issues[1].Input != "-1" || issues[1].Msg != "Input should be greater than or equal to 0" {
		t.Fatalf("detail %s", wire)
	}
}
