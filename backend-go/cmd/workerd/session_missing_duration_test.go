package main

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// Even two clean empty replies are inconclusive without evidence of decoding.
func TestQuietVendorMissingDurations(t *testing.T) {
	t.Parallel()
	f := newHandoverFixture(t)
	f.admitVendor(session.Modulate)
	f.exec(`UPDATE session_chunks SET metadata='{"engine_epoch":1,"vendor_spans":[{"start":0,"end":1.9}]}'`)
	f.fail(session.Modulate, &countingVendor{})
	f.want(session.Pending, session.Soniox)
	f.fail(session.Soniox, &countingVendor{})
	f.want(session.Failed, session.Soniox)
}
