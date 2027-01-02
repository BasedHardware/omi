package apidreplay

import (
	"context"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/syncstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func TestCaptureEnd(t *testing.T) {
	t.Parallel()
	replay(t, unpackCases(t, "capture-end"), func(_ *testing.T, e env) apix.Unit {
		store := synchttp.Fenced[*docstore.Tx]{Ops: syncstore.New[*docstore.Tx](docstore.Doc), LedgerClock: e.Clock,
			Write: func(ctx context.Context, c apix.Call, fn func(*docstore.Tx) error) error {
				return e.Docs.Fenced(ctx, c, c.Tenant(), fn)
			}}
		if e.Variables["PIPELINE_LEDGER"] == "off" {
			store.LedgerClock = nil
		}
		return synchttp.CaptureEndUnit(synchttp.Ports{Store: store, Clock: e.Clock, CaptureEnd: e.Variables["SYNC_UPLOAD_WATERMARK_ENABLED"] != "off"}, true)
	})
}
