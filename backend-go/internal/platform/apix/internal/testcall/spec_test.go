package testcall_test

import (
	"context"
	"errors"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/internal/testcall"
)

func TestSyntheticCallLifetime(t *testing.T) {
	t.Parallel()
	ctx, cancel := context.WithCancel(t.Context())
	defer cancel()
	call := apix.NewCallForTest(ctx, testcall.Spec[apix.Principal]{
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
