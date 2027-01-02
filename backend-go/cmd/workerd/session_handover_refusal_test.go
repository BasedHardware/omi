package main

import (
	"context"
	"errors"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/speech"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// A failed Modulate send goes on to Soniox once. The owner is metered once, for the completed chunk.
func TestHandoverModulateRefusal(t *testing.T) {
	t.Parallel()
	for name, paid := range map[string]bool{"unbilled": false, "maybe billed": true} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			f := newHandoverFixture(t)
			f.admit()
			f.failGPU(new(6.0))
			leases, err := f.gpu.claimVendor(t.Context(), session.Modulate)
			if err != nil || len(leases) != 1 {
				t.Fatalf("claim: %v %v", leases, err)
			}
			var refusal sessionVendor = refusingVendor{}
			if !paid {
				// A real client with an unusable input refuses before any send.
				refusal = &speech.Modulate{}
			}
			if err := f.gpu.executeVendor(t.Context(), t.Context(), t.Context(), leases[0], refusal); err == nil {
				t.Fatal("refusal hidden")
			}
			f.want(session.Pending, session.Soniox)
			f.vendor(session.Soniox, &countingVendor{words: heardWords()})
			f.want(session.Complete, session.Soniox)
			calls, want := 0, 1
			if err := f.pool.QueryRow(t.Context(), "SELECT paid_calls FROM owner_usage").Scan(&calls); err != nil || calls != want {
				t.Fatalf("paid calls = %d, want %d: %v", calls, want, err)
			}
		})
	}
}

type refusingVendor struct{}

func (refusingVendor) SendReserved(context.Context, queue.Admitting, speech.Request) (speech.Transcript, error) {
	return speech.Transcript{}, errors.New("lost reply")
}

func TestHandoverSendsOncePerVendorAcrossRestartsAndExpiry(t *testing.T) {
	t.Parallel()
	f := newHandoverFixture(t)
	f.admit()
	f.failGPU(new(6.0))
	vendor := &countingVendor{}
	// A worker that dies before its grant costs an attempt, never a send.
	if leases, err := f.gpu.claimVendor(t.Context(), session.Modulate); err != nil || len(leases) != 1 {
		t.Fatalf("claim: %v %v", leases, err)
	}
	f.exec("UPDATE session_chunks SET lease_until=now()")
	f.vendor(session.Modulate, vendor)
	f.want(session.Pending, session.Soniox)
	// Soniox is the second send. A worker lost after its grant may have sent: never send again.
	leases, err := f.gpu.claimVendor(t.Context(), session.Soniox)
	if err != nil || len(leases) != 1 {
		t.Fatalf("claim: %v %v", leases, err)
	}
	f.tenant(func(a queue.Admitting) error {
		granted, err := f.gpu.store.Authorize(t.Context(), a, handoverKey(), leases[0].Reservation())
		if !granted {
			t.Fatal("vendor grant refused")
		}
		return err
	})
	f.exec("UPDATE session_chunks SET lease_until=now()")
	if err := f.gpu.store.ExpireAuthorized(t.Context(), sessionstore.DefaultMaxAttempts); err != nil {
		t.Fatal(err)
	}
	for _, route := range []session.Route{session.GPU, session.Modulate, session.Soniox} {
		if f.vendor(route, vendor) {
			t.Fatalf("claimed again on %s", route)
		}
	}
	f.want(session.Failed, session.Soniox)
	if vendor.sends != 1 {
		t.Fatalf("sends = %d", vendor.sends)
	}
}

func TestHandoverHeldOwnerWaitsUnlessBYOK(t *testing.T) {
	t.Parallel()
	f := newHandoverFixture(t)
	f.admit()
	f.failGPU(new(6.0))
	f.exec("UPDATE queue_tenants SET entitlement_check_at=now()+interval '1 hour'")
	if f.vendor(session.Modulate, &countingVendor{words: heardWords()}) {
		t.Fatal("held owner reached a vendor")
	}
	f.exec(`UPDATE session_chunks SET metadata=metadata||'{"funding":"byok"}'`)
	if !f.vendor(session.Modulate, &countingVendor{words: heardWords()}) {
		t.Fatal("BYOK owner held")
	}
}

func TestHandoverKillSwitchRestoresFailure(t *testing.T) {
	t.Parallel()
	f := newHandoverFixture(t)
	f.gpu.store.SecondTranscriber = false
	f.admit()
	f.failGPU(new(6.0))
	f.want(session.Failed, session.GPU)
	if f.deletes.Load() != 1 || f.vendor(session.Modulate, &countingVendor{}) || f.reupload(&restagedObjects{}).Inserted {
		t.Fatalf("kill switch: %d deletes", f.deletes.Load())
	}
	f.want(session.Failed, session.GPU)
}

// Turning the switch off stops new handovers; one already made still gets both vendors.
func TestHandoverKillSwitchFinishesMovedChunks(t *testing.T) {
	t.Parallel()
	f := newHandoverFixture(t)
	f.admit()
	f.failGPU(new(6.0))
	f.gpu.store.SecondTranscriber = false
	f.vendor(session.Modulate, &countingVendor{})
	f.want(session.Pending, session.Soniox)
	f.vendor(session.Soniox, &countingVendor{words: heardWords()})
	f.want(session.Complete, session.Soniox)
}

func TestHandoverSwitchParsesClosedValues(t *testing.T) {
	t.Parallel()
	env := preflightFullEnv()
	for raw, want := range map[string]bool{"on": true, "off": false} {
		env["GO_BATCH_GPU_SECOND_TRANSCRIBER"] = raw
		var cfg sessionConfig
		if err := cfg.read(envLookup(env)); err != nil || cfg.secondTranscriber != want {
			t.Fatalf("%q: %t %v", raw, cfg.secondTranscriber, err)
		}
	}
	delete(env, "GO_BATCH_GPU_SECOND_TRANSCRIBER")
	var cfg sessionConfig
	if err := cfg.read(envLookup(env)); err != nil || !cfg.secondTranscriber {
		t.Fatalf("unset must be on: %t %v", cfg.secondTranscriber, err)
	}
	env["GO_BATCH_GPU_SECOND_TRANSCRIBER"] = "false"
	if err := cfg.read(envLookup(env)); err == nil {
		t.Fatal("accepted false")
	}
}

func TestUnrecordedRefusalKeepsTheRemoteJob(t *testing.T) {
	t.Parallel()
	f := newHandoverFixture(t)
	f.admitVendor(session.Soniox)
	held, err := f.gpu.claimVendor(t.Context(), session.Soniox)
	if err != nil || len(held) != 1 {
		t.Fatal("claim", err)
	}
	// Another pass took the lease while the reply was on its way.
	v := &deletingVendor{send: func() {
		f.exec("UPDATE session_chunks SET reservation='999'")
		if _, err := f.db.Raw.Doc("users/owner/deleted_conversations/"+held[0].Chunk.SessionID).Set(t.Context(), map[string]any{"deleted": true}); err != nil {
			t.Error(err)
		}
	}}
	if err := f.gpu.executeVendor(t.Context(), t.Context(), t.Context(), held[0], v); !errors.Is(err, session.ErrLease) || v.released {
		t.Fatalf("released = %t, err = %v", v.released, err)
	}
}
