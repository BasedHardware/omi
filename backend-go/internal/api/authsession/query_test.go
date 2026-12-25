package authsession

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func TestScalarQueryParity(t *testing.T) {
	t.Parallel()
	q := map[string][]string{"select_account": {"bad", "YeS"}, "provider": {"google"}, "redirect_uri": {"omi://auth/callback"}}
	in := apix.Input{Query: func(k string) []string { return q[k] }}
	in.Header = func(string) string { return "" }
	r, e := decodeAuthorize(in)
	if e != nil || !r.selectAccount {
		t.Fatalf("authorize %+v, %v", r, e)
	}
}
