package workstreams

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func TestScalarQueryParity(t *testing.T) {
	t.Parallel()
	q := map[string][]string{"limit": {"bad", "1_2.00"}, "offset": {"2.0"}}
	in := apix.Input{Query: func(k string) []string { return q[k] }}
	r, e := decodeFocusPage(in)
	if e != nil || r.Limit != 12 || r.Offset != 2 {
		t.Fatalf("page %+v, %v", r, e)
	}
}
