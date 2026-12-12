package apixtest_test

import (
	"context"
	"errors"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
)

func TestSyntheticCallLifetime(t *testing.T) {
	t.Parallel()
	ctx, cancel := context.WithCancel(t.Context())
	defer cancel()
	call := apixtest.NewCall(ctx, t, apixtest.Spec{
		Principal: apix.Principal{Tenant: "owner"}, AudienceUID: "viewer",
	})
	if call.Err() != nil || call.Tenant() != "owner" || call.AudienceUID() != "viewer" {
		t.Fatal("lost owner or audience")
	}
	cancel()
	if !errors.Is(call.Err(), context.Canceled) || call.AudienceUID() != "" {
		t.Fatal("call outlived test context")
	}
}
