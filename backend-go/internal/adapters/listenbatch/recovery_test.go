package listenbatch

import (
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/pushd"
	"github.com/BasedHardware/omi/backend-go/internal/stream/listen"
)

func TestBatchMobileDeletionGateHistory(t *testing.T) {
	m := newMobile(t)
	for _, tc := range []struct {
		name, state   string
		age           time.Duration
		remote, allow bool
	}{
		{"complete", "completed", time.Minute, false, true},
		{"failed", "failed", time.Minute, false, true},
		{"running", "running", time.Minute, false, false},
		{"stale", "running", 7 * time.Hour, false, true},
		{"unresolved_remote", "running", 7 * time.Hour, true, false},
		{"bad_state", "unexpected", time.Minute, false, false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			m.set(t, "legal_hold_deletion_gates/"+m.req.UID, row{"uid": m.req.UID, "schema_version": "legal_hold_deletion_gate.v1", "token": "other", "kind": "audio_conversation_deletion", "state": tc.state, "started_at": now.Add(-tc.age), "remote_inflight": tc.remote})
			if _, ok := m.svc.Prepare(t.Context(), m.req); ok != tc.allow {
				t.Fatalf("allowed = %v", ok)
			}
		})
	}
}

func TestBatchMobileRebindsAfterPusherRestart(t *testing.T) {
	m := mobileFixture(t, true)
	b := m.prepare(t)
	var session listen.Session
	if err := b.Producer.Claim(t.Context(), session); err != nil {
		t.Fatal(err)
	}
	a, ok := b.Sink.(*archive)
	if !ok {
		t.Fatal("missing archive")
	}
	defer a.Abort(session)
	for i := range 2 {
		start := float64(now.Unix()) - 0.5 + float64(i)/rate
		a.active = pack{frames: []frame{{Sequence: uint64(i), Bytes: 5, Start: start, Samples: 1, Digest: digest([]byte{4})}}, raw: []byte{1, 0, 0, 0, 4}, pcm: []byte{0, 0}, start: start, end: start + 1.0/rate}
		if err := a.flush(t.Context(), session); err != nil {
			t.Fatal(err)
		}
		select {
		case <-a.relay.done:
		case <-time.After(time.Second):
			t.Fatal("missing 1012")
		}
		if len(m.projection) != 2 || (<-m.projection).Op != pushd.OpConversationID || (<-m.projection).Op != pushd.OpAudio {
			t.Fatal("missing rebind or duplicate PCM")
		}
	}
}

func TestBatchMobileStorageHasIndependentBudget(t *testing.T) {
	m := newMobile(t)
	m.bucket.afterMedia = func() { time.Sleep(4250 * time.Millisecond) }
	s := runMobile(t, m.prepare(t))
	if s.side.Code != 1000 || len(s.sent) != 4 {
		t.Fatalf("slow storage lost the tail: %v", s.side)
	}
}
