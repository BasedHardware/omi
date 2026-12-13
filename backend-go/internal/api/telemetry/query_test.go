package telemetry

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func TestScalarQueryParity(t *testing.T) {
	t.Parallel()
	q := map[string][]string{"days": {"bad", "1_2.00"}, "channel": {"all"}}
	in := apix.Input{Query: func(k string) []string { return q[k] }}
	r, e := new(unit).decodeAggregates(in)
	if e != nil || r.days != 12 {
		t.Fatalf("aggregate %+v, %v", r, e)
	}
}
