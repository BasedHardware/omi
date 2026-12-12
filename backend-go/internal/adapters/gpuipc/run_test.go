package gpuipc

import (
	"bytes"
	"context"
	"encoding/binary"
	"errors"
	"io"
	"net"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/gpufeed"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

type source map[uint64]*lease

type lease struct {
	ctx       context.Context
	allow     chan struct{}
	prepared  chan struct{}
	released  chan struct{}
	published bool
	deny      bool
}

func (s source) Claim(ctx context.Context, u gpufeed.Unit) (context.Context, Lease, error) {
	l := s[u.ID]
	if l.ctx != nil {
		ctx = l.ctx
	}
	return ctx, l, nil
}

func (l *lease) FetchDecrypt(ctx context.Context) ([]byte, bool, error) {
	if l.allow != nil {
		select {
		case <-l.allow:
		case <-ctx.Done():
			return nil, false, ctx.Err()
		}
	}
	return []byte{1, 2}, false, nil
}
func (l *lease) Authorize(context.Context) error {
	if l.prepared != nil {
		close(l.prepared)
	}
	if l.deny {
		return errors.New("held")
	}
	return nil
}
func (l *lease) Publish(ctx context.Context, _ Reply) error {
	l.published = true
	return ctx.Err()
}
func (l *lease) Release() {
	if l.released != nil {
		close(l.released)
	}
}

func pipe(t *testing.T) (Client, net.Conn) {
	t.Helper()
	client, server := net.Pipe()
	t.Cleanup(func() {
		if err := errors.Join(client.Close(), server.Close()); err != nil {
			t.Error(err)
		}
	})
	if err := server.SetDeadline(time.Now().Add(5 * time.Second)); err != nil {
		t.Fatal(err)
	}
	return Client{client, clock.System{}}, server
}

func frame(t *testing.T, r io.Reader, kind byte) uint64 {
	t.Helper()
	var h [13]byte
	if _, err := io.ReadFull(r, h[:]); err != nil {
		t.Fatal(err)
	}
	if h[4] != kind {
		t.Fatalf("kind=%d want %d", h[4], kind)
	}
	n := int(binary.BigEndian.Uint32(h[:])) - 9
	if kind == work {
		body := make([]byte, n)
		if _, err := io.ReadFull(r, body); err != nil || !bytes.Equal(body, []byte{0, 0, 0, 0, 1, 2}) {
			t.Fatal("invalid body")
		}
	} else if n != 0 {
		t.Fatal("unexpected payload")
	}
	return binary.BigEndian.Uint64(h[5:])
}

func response(id uint64, kind byte) []byte {
	data := make([]byte, 13)
	if kind == result {
		data = append(data, []byte(`{"busy_ns":1,"wait_ns":0,"result":{}}`)...)
	}
	binary.BigEndian.PutUint32(data, uint32(len(data)-4))
	data[4] = kind
	binary.BigEndian.PutUint64(data[5:], id)
	return data
}

func start(t *testing.T, s source, clients ...Client) <-chan Stats {
	t.Helper()
	var units []gpufeed.Unit
	for i := 1; i <= len(s); i++ {
		units = append(units, gpufeed.Unit{ID: uint64(i), Owner: uint64(i), Samples: 1})
	}
	done := make(chan Stats, 1)
	ctx, stop := context.WithTimeout(t.Context(), 5*time.Second)
	t.Cleanup(stop)
	go func() {
		stats, err := Run(ctx, s, units, clients, gpufeed.DefaultLimits(), clock.System{})
		if err != nil {
			t.Error(err)
		}
		done <- stats
	}()
	return done
}

func TestLeaseLossDrainsBeforeReuse(t *testing.T) {
	c, r := pipe(t)
	ctx1, lose1 := context.WithCancel(t.Context())
	defer lose1()
	ctx2, lose2 := context.WithCancel(t.Context())
	defer lose2()
	gate := make(chan struct{})
	s := source{1: {ctx: ctx1}, 2: {ctx: ctx2, allow: gate, prepared: make(chan struct{}), released: make(chan struct{})}, 3: {allow: gate}, 4: {deny: true}}
	done := start(t, s, c)
	if frame(t, r, work) != 1 {
		t.Fatal("unexpected first unit")
	}
	close(gate)
	<-s[2].prepared
	lose2()
	select {
	case <-s[2].released:
	case <-time.After(time.Second):
		t.Fatal("queued lease retained")
	}
	lose1()
	if frame(t, r, cancel) != 1 {
		t.Fatal("cancel mismatch")
	}
	// A success racing a cancel is stale. Sending another work frame before
	// reading this reply deadlocks net.Pipe and trips the test deadline.
	if _, err := r.Write(response(1, result)); err != nil {
		t.Fatal(err)
	}
	if frame(t, r, work) != 3 {
		t.Fatal("queued cancellation or denial dispatched")
	}
	if _, err := r.Write(response(3, result)); err != nil {
		t.Fatal(err)
	}
	stats := <-done
	if stats.Published != 1 || stats.Dropped != 3 || stats.Retired != 0 || !s[3].published || s[1].published || s[2].published || s[4].published {
		t.Fatal(stats)
	}
}

func TestFatalRetiresOnlyOneConsumer(t *testing.T) {
	c1, r1 := pipe(t)
	c2, r2 := pipe(t)
	done := start(t, source{1: {}, 2: {}, 3: {}}, c1, c2)
	a, b := frame(t, r1, work), frame(t, r2, work)
	if _, err := r1.Write(response(a, fatal)); err != nil {
		t.Fatal(err)
	}
	if _, err := r2.Write(response(b, result)); err != nil {
		t.Fatal(err)
	}
	id := frame(t, r2, work)
	if id == a || id == b {
		t.Fatal("duplicate dispatch")
	}
	if _, err := r2.Write(response(id, result)); err != nil {
		t.Fatal(err)
	}
	if stats := <-done; stats.Published != 2 || stats.Retired != 1 || stats.Dropped != 1 {
		t.Fatal(stats)
	}
}

func TestInvalidReplyRetiresSlot(t *testing.T) {
	for _, data := range [][]byte{response(2, result), response(1, 99), response(1, result)[:15], bytes.Repeat([]byte{255}, 13)} {
		if _, retire, err := readReply(bytes.NewReader(data), 1); !retire || err == nil {
			t.Fatal("unsafe reuse")
		}
	}
}
