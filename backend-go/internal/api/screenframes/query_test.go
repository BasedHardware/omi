package screenframes

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func TestScalarQueryParity(t *testing.T) {
	t.Parallel()
	q := map[string][]string{"limit": {"bad", "1_2.00"}}
	in := apix.Input{Query: func(k string) []string { return q[k] }}
	r, e := decodeActivity(in)
	if e != nil || r.Limit != 12 {
		t.Fatalf("activity %+v, %v", r, e)
	}
	q["date"] = []string{"2025-02-29"}
	if _, e = queryDay(in); e == nil || e.Detail != "Invalid date: expected a real YYYY-MM-DD date" {
		t.Fatalf("calendar: %v", e)
	}
}
