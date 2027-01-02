package reviewwire

import (
	"context"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/historygate"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestFailedDeviceReadDoesNotHideHistory(t *testing.T) {
	b := docstoretest.Open(t)
	const owner = "uid-test-devices"
	if _, err := b.Raw.Doc("users/"+owner+"/client_devices/ready").Set(t.Context(), map[string]any{
		"platform": "ios", "app_version": "2.0.0",
	}); err != nil {
		t.Fatal(err)
	}
	rule := historygate.Settings{MinVersion: map[string]historygate.Version{"ios": {1}}}
	ctx, cancel := context.WithCancel(t.Context())
	defer cancel()
	checked := false
	err := b.Store.ReadTenant(ctx, apitest.CallForTest(t, owner), func(tx docstore.TenantReadTx) error {
		if !readyDevice(tx, rule) {
			t.Error("expected a ready device before cancellation")
		}
		cancel()
		if readyDevice(tx, rule) {
			t.Error("a failed device query must leave history visible")
		}
		checked = true
		return ctx.Err()
	})
	if err == nil || !checked {
		t.Fatalf("expected cancelled read, checked=%v err=%v", checked, err)
	}
}
