package actionitems

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func TestScalarQueryParity(t *testing.T) {
	t.Parallel()
	q := map[string][]string{"limit": {"bad", "1_2.00"}, "offset": {"2147483648"}, "completed": {"YeS"}}
	in := apix.Input{Header: func(string) string { return "" }, Query: func(k string) []string { return q[k] }}
	r, e := decodeList(in)
	if e != nil || r.limit != 12 || r.offset != 2147483648 || r.completed == nil || !*r.completed {
		t.Fatalf("list %+v, %v", r, e)
	}
}
