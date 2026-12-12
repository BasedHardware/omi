package apix

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/internal/testcall"
)

// TestCall describes the request used in shell tests.
type TestCall = testcall.Spec[Principal]

// CallForTest returns a call whose lifetime ends with the test.
func CallForTest(tb testing.TB, spec TestCall) Call {
	tb.Helper()
	return NewCallForTest(tb.Context(), spec)
}
