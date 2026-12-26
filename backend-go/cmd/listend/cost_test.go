package main

import (
	"context"
	"sync/atomic"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/finalizationdocs"
	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

func TestColdSpeechCost(t *testing.T) {
	traces := readSessions(t, "live", 35)
	h := queuetest.Open(t, queuetest.Policy(), finalization.Declaration(finalizationdocs.Causes()...))
	f := browserRig(t, h.Store, "en")
	var reads, writes atomic.Int64
	l := f.localLive
	// Keep the explicit loopback endpoint so the SDK uses the accounting interceptors.
	t.Setenv("FIRESTORE_EMULATOR_HOST", "")
	l.accounting = []docstore.Accounting{{
		Enabled: func(context.Context) bool { return true },
		Read:    func(_, _, _ string, n int) { reads.Add(int64(n)) },
		Write:   func(_, _, _ string) { writes.Add(1) },
	}}
	docs, err := docstore.Open(t.Context(), l.store, l.accounting...)
	if err != nil {
		t.Fatal(err)
	}
	defer closeQuietly(docs)
	l.quiet.Quiet = finalizationdocs.Store{Docs: docs, Clock: f.wall}
	tc := traces.Cases[0]
	tc.Control, tc.Reason = "{}", ""
	traces.Examples[tc.Example].play(t, f, traces.Path, tc, traces.States, endID)
	if reads.Load() == 0 || writes.Load() == 0 {
		t.Fatal("missing store accounting")
	}
	t.Logf("Cold speech session reads=%d writes=%d", reads.Load(), writes.Load())
}
