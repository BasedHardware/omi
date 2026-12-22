package mcpoauth

import (
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func TestMCPWaitArgs(t *testing.T) {
	for _, tc := range []struct {
		values  map[string][]string
		cursor  string
		seconds int
	}{
		{nil, "0-1", 20},
		{map[string][]string{"after": {"bad", "00001-9"}, "wait_seconds": {"0", "1"}}, "00001-9", 1},
		{map[string][]string{"after": {"9999999999999999999-9999999999999999999"}, "wait_seconds": {"50"}}, "9999999999999999999-9999999999999999999", 50},
	} {
		after, d, err := waitArgs(apix.Input{Query: func(k string) []string { return tc.values[k] }})
		if err != nil || after != tc.cursor || d != time.Duration(tc.seconds)*time.Second {
			t.Fatalf("got %q %v %v", after, d, err)
		}
	}
}
