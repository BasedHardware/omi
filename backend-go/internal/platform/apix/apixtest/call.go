// Package apixtest constructs synthetic apix calls for tests.
package apixtest

import (
	"context"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/internal/callseal"
)

// Spec describes the request to simulate.
type Spec = callseal.Spec[apix.Principal]

// NewCall creates a synthetic call with the lifetime of ctx.
func NewCall(ctx context.Context, tb testing.TB, spec Spec) apix.Call {
	tb.Helper()
	if !testing.Testing() {
		return nil
	}
	return apix.NewCallForTest(ctx, callseal.Issue(), spec)
}
