package main

import (
	"context"
	"errors"
	"sync/atomic"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdowner"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdprojection"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdrecord"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

func TestRetentionDuringLease(t *testing.T) {
	for _, mode := range []string{"cached", "tail", "live", "finish", "ack", "sibling"} {
		t.Run(mode, func(t *testing.T) { replayLease(t, mode) })
	}
}

func replayLease(t *testing.T, mode string) {
	t.Helper()
	ctx := t.Context()
	var reads, writes atomic.Int64
	b := docstoretest.OpenAccounted(t, docstore.Accounting{
		Enabled: func(context.Context) bool { return true },
		Read:    func(_, _, _ string, n int) { reads.Add(int64(n)) },
		Write:   func(_, _, _ string) { writes.Add(1) },
	})
	now := clock.Fixed{T: time.Unix(10000, 0)}
	c := newCustodyFixture().session(newMetrics())
	c.now = now.Now
	c.conversation = "a"
	c.tokens = recordStore{pushdrecord.Store{Docs: b.Store, Clock: now,
		Producer: pushdrecord.Producer{Pod: "pushd-test", StartedAt: 9900},
		Config:   pushdrecord.Config{Stage: "dev"}, Leases: pushdrecord.LeaseSettings{Mode: "serve", ServePercent: "100"}}}
	objects, inserts := acceptingStorage(t)
	c.buffer = newC1Windows(16000, newCustodyRoot(), false)
	c.writer = newCustodian(objects, adapterConfig{privateBucket: "private", encryptionSecret: "0123456789abcdef0123456789abcdef"}, pushdowner.Store{Docs: b.Store, Clock: now})
	c.debt = pushdprojection.Debt{Docs: b.Store, Clock: now}
	acks := 0
	c.ack = func(context.Context, pushd.Receipt) error { acks++; return nil }
	for _, id := range []string{"a", "b"} {
		if _, err := b.Raw.Doc("users/u/conversations/"+id).Set(ctx, map[string]any{"record_lane_owner": "batch_live_v1"}); err != nil {
			t.Fatal(err)
		}
	}
	mixed := mode == "finish" || mode == "ack" || mode == "sibling"
	if mixed {
		c.begin(ctx, "a")
		c.owed["a"], c.owed["b"] = true, true
	} else if err := c.audio(ctx, pushd.CustodyRun{ConversationID: "a", PCM: seconds(1)}); err != nil {
		t.Fatal(err)
	}
	if !c.checked["a"] || c.minted["a"] == "" || c.renewedAt["a"].IsZero() {
		t.Fatal("expected active Begin")
	}
	doc := b.Raw.Doc("users/u/conversations/a")
	before, getErr := doc.Get(ctx)
	if getErr != nil {
		t.Fatal(getErr)
	}
	version := before.UpdateTime
	if mode != "live" {
		fields := before.Data()
		fields["retained_without_transcription_at"] = nil
		result, err := doc.Set(ctx, fields)
		if err != nil {
			t.Fatal(err)
		}
		version = result.UpdateTime
	}
	reads.Store(0)
	writes.Store(0)
	switch mode {
	case "finish":
		if !c.finish(ctx, "a") {
			t.Fatal("unsettled finish")
		}
	case "ack", "sibling":
		cid := "a"
		if mode == "sibling" {
			cid = "b"
		}
		if err := c.ackCommitted(ctx, cid, pushd.Receipt{}); err != nil {
			t.Fatal(err)
		}
	default:
		if mode != "tail" {
			size := c.buffer.Bytes()
			if err := c.audio(ctx, pushd.CustodyRun{ConversationID: "a", Start: 1, PCM: seconds(1)}); err != nil {
				t.Fatal(err)
			}
			if mode == "cached" && c.buffer.Bytes() > size {
				t.Error("marked audio appended")
			}
		}
		if err := c.cut(ctx); err != nil {
			t.Fatal(err)
		}
	}
	jobs, err := b.Raw.Collection("record_projection_rebuild_jobs").Documents(ctx).GetAll()
	if err != nil {
		t.Fatal(err)
	}
	debt := map[any]bool{}
	for _, job := range jobs {
		debt[job.Data()["conversation_id"]] = true
	}
	after, err := doc.Get(ctx)
	if err != nil {
		t.Fatal(err)
	}
	unchanged := after.UpdateTime.Equal(version)
	t.Logf("lease=%s reads=%d writes=%d creates=%d ACK=%d debtA=%t debtB=%t unchanged=%t", mode, reads.Load(), writes.Load(), inserts.Load(), acks, debt["a"], debt["b"], unchanged)
	live := mode == "live"
	if !unchanged || c.blocked["a"] == live || debt["a"] != live || debt["b"] != mixed || len(c.owed) > 0 {
		t.Error("unexpected lease or debt")
	}
	wantACK := 0
	if live || mode == "sibling" {
		wantACK = 1
	}
	if (inserts.Load() > 0) != live || acks != wantACK {
		t.Error("unexpected commit or ACK")
	}
}

func TestRetentionReadFailureHoldsAudio(t *testing.T) {
	f := newCustodyFixture()
	c := f.session(newMetrics())
	ctx := t.Context()
	c.begin(ctx, "a")
	f.tokens.setFail("retention", 1)
	err := c.audio(ctx, pushd.CustodyRun{ConversationID: "a", PCM: seconds(1)})
	if !errors.Is(err, errCustodyUnresolved) || !c.failed["a"] || c.minted["a"] == "" || f.j.count("append:") != 0 {
		t.Fatalf("expected held token without append, got %v %q", err, f.j.all())
	}
}
