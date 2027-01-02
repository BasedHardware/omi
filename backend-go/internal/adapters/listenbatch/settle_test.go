package listenbatch

import (
	"context"
	"encoding/json"
	"errors"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/pushd"
	"github.com/BasedHardware/omi/backend-go/internal/stream/listen"
)

func custodyReceipts(t *testing.T, events [][]byte) int {
	t.Helper()
	count := 0
	for _, data := range events {
		var event struct {
			Type    string  `json:"type"`
			Frames  []frame `json:"frames"`
			Receipt row     `json:"receipt"`
		}
		if json.Unmarshal(data, &event) != nil {
			t.Fatalf("bad event %s", data)
		}
		if event.Type == "audio_custody" {
			if len(event.Frames) != 1 || get[string](event.Receipt, "generation") == "" || get[string](event.Receipt, "manifest_generation") == "" {
				t.Fatalf("incomplete receipt %s", data)
			}
			count++
		}
	}
	return count
}

func (m mobile) mapped(t *testing.T) *archive {
	t.Helper()
	b := m.prepare(t)
	var session listen.Session
	if err := b.Producer.Claim(t.Context(), session); err != nil {
		t.Fatal(err)
	}
	a, ok := b.Sink.(*archive)
	if !ok {
		t.Fatal("missing archive")
	}
	start := float64(now.Unix()) - 0.25
	a.active = pack{raw: []byte{1, 0, 0, 0, 4}, pcm: []byte{0, 0}, start: start, end: start + 1.0/rate, mapped: true,
		frames: []frame{{Bytes: 5, Start: start, Samples: 1, Digest: digest([]byte{4}), Source: &coordinate{Root: sourceID}}}}
	return a
}

func TestReceiptSurvivesRelayFailureAfterCommit(t *testing.T) {
	for _, key := range []string{"connect", "forward"} {
		t.Run(key, func(t *testing.T) {
			m := newMobile(t)
			if key == "connect" {
				m.svc.Secret = "denied"
			}
			a := m.mapped(t)
			var session listen.Session
			if key == "forward" {
				ctx, cancel := context.WithTimeout(t.Context(), 4*time.Second)
				defer cancel()
				if err := a.relay.connect(ctx, a.svc, a.p.binding); err != nil {
					t.Fatal(err)
				}
				// Close the transport but hide it, so that only the write finds out.
				if err := a.relay.ws.Close(); err != nil {
					t.Fatal(err)
				}
				<-a.relay.done
				a.relay.done = make(chan struct{})
				defer close(a.relay.done)
			}
			if err := a.flush(t.Context(), session); !errors.Is(err, errCustody) {
				t.Fatalf("relay failure = %v", err)
			}
			if len(a.active.frames) != 0 || custodyReceipts(t, a.Events(session)) != 1 {
				t.Fatalf("active %d, events %q", len(a.active.frames), a.events)
			}
			m.bucket.mu.Lock()
			creates := m.bucket.creates
			m.bucket.mu.Unlock()
			if err := a.flush(t.Context(), session); err != nil {
				t.Fatal(err)
			}
			m.bucket.mu.Lock()
			defer m.bucket.mu.Unlock()
			if creates != 2 || m.bucket.creates != creates || len(a.events) != 1 {
				t.Fatal("committed pack was stored or acknowledged twice")
			}
		})
	}
}

func TestReceiptAfterCommitWithholdsOnlyForAccountDeletion(t *testing.T) {
	for _, tc := range []struct {
		name     string
		want     error
		receipts int
	}{
		{"unavailable", context.Canceled, 1},
		{"fenced", listen.ErrBatchFenced, 1},
		{"deleting", listen.ErrOwnerDeleting, 0},
	} {
		t.Run(tc.name, func(t *testing.T) {
			m := newMobile(t)
			a := m.mapped(t)
			var session listen.Session
			w := a.active
			receipt, err := a.commit(t.Context(), session, w)
			if err != nil {
				t.Fatal(err)
			}
			ctx, cancel := context.WithCancel(t.Context())
			defer cancel()
			switch tc.name {
			case "unavailable":
				cancel()
			case "fenced":
				c := m.read(t, m.conv)
				get[row](c, field)["token"] = "other"
				m.set(t, m.conv, c)
			case "deleting":
				m.set(t, docstore.MarkerCollection+"/"+m.req.UID, row{"uid": m.req.UID, "status": "pending"})
			}
			err = a.settle(ctx, session, w, receipt)
			if !errors.Is(err, tc.want) {
				t.Fatalf("settle = %v, want %v", err, tc.want)
			}
			if got := custodyReceipts(t, a.Events(session)); got != tc.receipts || len(a.active.frames) != 0 {
				t.Fatalf("receipts %d, active %d", got, len(a.active.frames))
			}
			if a.relay.ws != nil || len(m.projection) != 0 {
				t.Fatal("projected audio after a failed check")
			}
		})
	}
}

func TestBatchMobileDeliversReceiptWhenPusherFails(t *testing.T) {
	m := newMobile(t)
	m.svc.Secret = "denied"
	s := runMobile(t, m.prepare(t))
	if s.side.Code != 1013 || len(s.sent) != 4 || custodyReceipts(t, s.sent[3:]) != 1 {
		t.Fatalf("close %v, events %q", s.side, s.sent)
	}
	state := get[row](m.read(t, m.conv), field)
	if state["drained"] != false || state["phase"] != "active" || get[time.Time](state, "lease_expires_at").After(now) {
		t.Fatal("relay failure left an active lease or a false drain")
	}
	for len(m.projection) != 0 {
		if (<-m.projection).Op == pushd.OpAudio {
			t.Fatal("denied relay received audio")
		}
	}
}

// deletionSink starts account deletion once the pack is committed, checked and
// relayed, but before the session sends the queued receipt.
type deletionSink struct {
	*archive
	start  func()
	queued int
}

func (d *deletionSink) Accept(ctx context.Context, s listen.Session, in listen.BatchFrame) error {
	if err := d.archive.Accept(ctx, s, in); err != nil {
		return err
	}
	err := d.flush(ctx, s)
	d.queued = len(d.events)
	d.start()
	return err
}

func TestDeletionBeforeSendWithholdsReceipt(t *testing.T) {
	for name, secret := range map[string]string{"relayed": "test-only", "relay_failed": "denied"} {
		t.Run(name, func(t *testing.T) {
			m := newMobile(t)
			m.svc.Secret = secret
			b := m.prepare(t)
			a, ok := b.Sink.(*archive)
			if !ok {
				t.Fatal("missing archive")
			}
			d := &deletionSink{archive: a, start: func() {
				m.set(t, docstore.MarkerCollection+"/"+m.req.UID, row{"uid": m.req.UID, "status": "pending"})
			}}
			b.Sink = d
			s := runMobile(t, b)
			if d.queued != 1 || (a.relay.ws != nil) && name == "relay_failed" {
				t.Fatalf("queued %d before deletion", d.queued)
			}
			if s.side.Code != 4005 || len(s.sent) != 3 || custodyReceipts(t, s.sent[3:]) != 0 {
				t.Fatalf("close %v, events %q", s.side, s.sent)
			}
		})
	}
}

func TestEventsStayQueuedUntilDelivered(t *testing.T) {
	a := &archive{}
	var session listen.Session
	for _, id := range []string{"1", "2"} {
		if err := a.emit(row{"type": id}); err != nil {
			t.Fatal(err)
		}
	}
	for range 2 {
		if len(a.Events(session)) != 2 {
			t.Fatal("reading removed a receipt")
		}
	}
	a.Delivered(session)
	if left := a.Events(session); len(left) != 1 || string(left[0]) != `{"type":"2"}` {
		t.Fatalf("left %q", left)
	}
	a.Delivered(session)
	a.Delivered(session)
	if len(a.Events(session)) != 0 {
		t.Fatal("delivered receipt remains")
	}
}
