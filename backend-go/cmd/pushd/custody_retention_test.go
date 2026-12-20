package main

import (
	"context"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

func TestRetainedRefusalStopsOnlyMarkedAudio(t *testing.T) {
	for _, op := range []string{"begin", "renew", "mark_failed"} {
		t.Run(op, func(t *testing.T) {
			f := newCustodyFixture()
			f.tokens.retainOp = op
			c := f.session(newMetrics())
			ctx := t.Context()
			c.ack = func(context.Context, pushd.Receipt) error { f.j.add("ack"); return nil }
			c.conversation = "a"
			if op == "mark_failed" {
				f.tokens.setFail("begin", 1)
			}
			if op == "renew" {
				f.tokens.lease = tokenLease{Active: true, Serving: true, Duration: time.Minute}
				if err := c.audio(ctx, pushd.CustodyRun{ConversationID: "a", PCM: seconds(1)}); err != nil {
					t.Fatal(err)
				}
				delete(c.renewedAt, "a")
			}
			for range 2 {
				if err := c.audio(ctx, pushd.CustodyRun{ConversationID: "a", PCM: seconds(60)}); err != nil {
					t.Fatal(err)
				}
			}
			if err := c.switchConversation(ctx, pushd.ConversationSwitch{From: "a", To: "b"}); err != nil {
				t.Fatal(err)
			}
			if !c.blocked["a"] || f.j.count(op+":a") != 1 || f.j.count("commit:")+f.j.count("mark:")+f.j.count("ack") != 0 {
				t.Fatalf("retained audio reached custody: %q", f.j.all())
			}
			if op == "begin" && f.j.count("append:")+f.j.count("mark_failed:") != 0 {
				t.Fatalf("retained begin continued: %q", f.j.all())
			}
			if err := c.audio(ctx, pushd.CustodyRun{ConversationID: "b", PCM: seconds(60)}); err != nil {
				t.Fatal(err)
			}
			c.tail(ctx)
			c.drain(ctx)
			requireOrder(t, f.j, "commit:b", "mark:b", "ack", "clear:b", "seal:b")
			if f.j.count("clear:a")+f.j.count("seal:a") != 0 || len(c.outstanding()) != 0 {
				t.Fatalf("retained release: %q", f.j.all())
			}
		})
	}
}

func TestRetainedReleaseDoesNotRetry(t *testing.T) {
	for _, op := range []string{"clear", "seal", "abandon"} {
		t.Run(op, func(t *testing.T) {
			f := newCustodyFixture()
			f.tokens.retainOp = op
			c := f.session(newMetrics())
			ctx, cancel := context.WithTimeout(t.Context(), time.Second)
			defer cancel()
			c.begin(ctx, "a")
			if op != "abandon" && !c.finish(ctx, "a") {
				t.Fatal("scheduled retry")
			}
			if !c.abandon(ctx) || !c.blocked["a"] || len(c.outstanding()) != 0 || f.j.count(op+":a") != 1 {
				t.Fatalf("retained release not settled: %q", f.j.all())
			}
		})
	}
}

func TestRenewSuppliesOnlyCurrentAppendCheck(t *testing.T) {
	f := newCustodyFixture()
	f.tokens.lease = tokenLease{Active: true, Serving: true, Duration: time.Minute}
	c := f.session(newMetrics())
	c.begin(t.Context(), "a")
	delete(c.renewedAt, "a")
	run := pushd.CustodyRun{ConversationID: "a", PCM: seconds(1)}
	if err := c.audio(t.Context(), run); err != nil {
		t.Fatal(err)
	}
	if f.j.count("renew:a") != 1 || f.j.count("retention:a") != 0 {
		t.Fatal(f.j.all())
	}
	f.tokens.retainOp = "retention"
	if err := c.audio(t.Context(), run); err != nil {
		t.Fatal(err)
	}
	if !c.blocked["a"] || f.j.count("append:a") != 1 {
		t.Fatal(f.j.all())
	}
}
