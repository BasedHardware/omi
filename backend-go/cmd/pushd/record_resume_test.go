package main

import (
	"context"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdrecord"
	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

// Run dispatch synchronously inside the unlocked store call, before it returns.
type resumeTokens struct {
	recordTokens
	during string
	resume func()
}

func (r *resumeTokens) Clear(ctx context.Context, uid, cid, token string) error {
	if cid == "a" && r.during == "clear" {
		r.during = ""
		r.resume()
	}
	return r.recordTokens.Clear(ctx, uid, cid, token)
}

func (r *resumeTokens) Seal(ctx context.Context, uid, cid string) (sealOutcome, pushdrecord.Projection, error) {
	if cid == "a" && r.during == "seal" {
		r.during = ""
		r.resume()
		// A registered producer makes the seal transaction refuse.
		return sealProducerPending, pushdrecord.Projection{}, nil
	}
	return r.recordTokens.Seal(ctx, uid, cid)
}

func TestResumeSupersedesRollover(t *testing.T) {
	for _, during := range []string{"empty", "clear", "seal", "cut"} {
		t.Run(during, func(t *testing.T) {
			ctx := t.Context()
			f := newCustodyFixture()
			d := f.session(newMetrics())
			c := &connection{custody: d}
			bind := func(to string) {
				c.act(ctx, pushd.Action{Kind: pushd.ActConversation, Switch: pushd.ConversationSwitch{From: d.conversation, To: to}})
			}
			audio := func(n float64) {
				if err := d.audio(ctx, pushd.CustodyRun{ConversationID: "a", PCM: seconds(n)}); err != nil {
					t.Fatal(err)
				}
			}
			scan := func() {
				c.scanCloses(ctx)
				if c.closeScan != nil {
					c.closeScan.Stop()
					c.closeScan = nil
				}
			}
			bind("a")
			audio(1)
			first := d.minted["a"]
			bind("b")
			var active string
			resume := func() {
				c.custodyMu.Lock()
				defer c.custodyMu.Unlock()
				bind("a")
				if during != "empty" {
					audio(60)
				}
				active = d.minted["a"]
				if active == "" || d.buffer.Bytes() != 0 {
					t.Fatalf("expected active producer at empty boundary: %q", f.j.all())
				}
			}
			d.tokens = &resumeTokens{recordTokens: d.tokens, during: during, resume: resume}
			if during == "empty" || during == "cut" {
				resume()
			}
			scan()
			if active == "" || ((during == "clear" || during == "seal") && active == first) {
				t.Fatalf("missing replacement: %q", f.j.all())
			}
			scan()
			if !d.checked["a"] || !d.registered["a"] || d.minted["a"] != active || f.tokens.token("a") != active || f.j.count("clear:a:"+active) != 0 || f.j.count("seal:a") != 0 {
				t.Fatalf("resumed producer released: %q", f.j.all())
			}
			audio(1)
			d.tail(ctx)
			d.drain(ctx)
			want := 3
			if during == "empty" {
				want = 2
			}
			if f.j.count("commit:a") != want || f.j.count("clear:a:"+active) != 1 || f.j.count("seal:a") != 1 || f.tokens.token("a") != "" {
				t.Fatalf("final drain: %q", f.j.all())
			}
		})
	}
}
