package main

import (
	"context"
	"os"
	"slices"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/syncstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func (b *batch) captureEnd() (apix.Unit, error) {
	enabled := func(name string) bool {
		return !slices.Contains([]string{"false", "no", "off", "0"}, strings.ToLower(strings.TrimSpace(os.Getenv(name))))
	}
	store := synchttp.Fenced[*docstore.Tx]{Ops: syncstore.New[*docstore.Tx](docstore.Doc),
		Write: func(ctx context.Context, c apix.Call, fn func(*docstore.Tx) error) error {
			return b.docs.Fenced(ctx, c, c.Tenant(), fn)
		}}
	if enabled("PIPELINE_LEDGER") {
		store.LedgerClock = clock.System{}
	}
	_, err := syncStage()
	return synchttp.CaptureEndUnit(synchttp.Ports{Store: store, Clock: clock.System{}, CaptureEnd: enabled("SYNC_UPLOAD_WATERMARK_ENABLED")}, err == nil), nil
}
