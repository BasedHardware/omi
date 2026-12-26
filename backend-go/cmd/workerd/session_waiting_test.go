package main

import (
	"context"
	"slices"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

type openAudio struct{ blocked bool }

func (p openAudio) Processable(_ context.Context, _ queue.Admitting, cs []session.Chunk) ([]bool, error) {
	return slices.Repeat([]bool{!p.blocked}, len(cs)), nil
}

func TestWaitingVendorSeesHoldAfterRelease(t *testing.T) {
	for _, route := range []session.Route{session.Modulate, session.Soniox} {
		t.Run(string(route), func(t *testing.T) {
			f := newHandoverFixture(t)
			f.admitVendor(route)
			f.exec("UPDATE session_chunks SET ready_at='infinity',allowance_deadline=now()+interval '1 day'")
			now := time.Now()
			f.tenant(func(a queue.Admitting) error {
				out, err := f.gpu.store.ProcessHeld(t.Context(), a, "choice", sessionstore.AudioPlan{Now: now, PaidUntil: now.Add(time.Hour).Unix()})
				if out.State != "processing" {
					t.Fatal(out)
				}
				return err
			})
			f.gpu.store.Policy = openAudio{blocked: true}
			vendor := &countingVendor{words: heardWords()}
			if !f.vendor(route, vendor) || vendor.sends != 0 || f.deletes.Load() != 0 {
				t.Fatalf("sent %d, deleted %d", vendor.sends, f.deletes.Load())
			}
			f.want(session.Pending, route)
		})
	}
}
