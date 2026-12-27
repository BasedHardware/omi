package gpuipc

import (
	"bytes"
	"context"
	"encoding/binary"
	"errors"
	"io"
	"net"
	"sync"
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
		limits := gpufeed.DefaultLimits()
		limits.BatchSize = 1
		stats, err := Run(ctx, s, units, clients, limits, clock.System{})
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
		req := newRequest(t.Context(), 1, []byte{1, 2}, nil)
		if err := readFlight(bytes.NewReader(data), []*request{req}, nil); err == nil {
			t.Fatal("unsafe reuse")
		}
	}
}

func TestFlightCancellationFailureAndOrdering(t *testing.T) {
	c, remote := pipe(t)
	ctx, lose := context.WithCancel(t.Context())
	defer lose()
	var requests []*request
	for id := uint64(1); id <= 8; id++ {
		parent := t.Context()
		if id == 5 {
			parent = ctx
		}
		requests = append(requests, newRequest(parent, id, []byte{1, 2}, nil))
	}
	done := make(chan bool, 1)
	go func() { done <- c.exchange(requests) }()
	if frame(t, remote, flightStart) != 8 {
		t.Fatal("wrong count")
	}
	for id := uint64(1); id <= 8; id++ {
		if frame(t, remote, work) != id {
			t.Fatal("incorrect order")
		}
	}
	lose()
	if frame(t, remote, cancel) != 5 {
		t.Fatal("wrong cancellation")
	}
	for id := uint64(1); id <= 8; id++ {
		kind := result
		if id == 3 {
			kind = failed
		}
		// The cancelled unit deliberately races a success.
		if _, err := remote.Write(response(id, kind)); err != nil {
			t.Fatal(err)
		}
	}
	if <-done {
		t.Fatal("partial failure poisoned the connection")
	}
	for _, r := range requests {
		want := map[uint64]error{3: ErrInference, 5: context.Canceled}[r.id]
		if !errors.Is(r.err, want) {
			t.Fatalf("unit %d: %v", r.id, r.err)
		}
	}
}

func TestFlightFatalPreservesFinishedSibling(t *testing.T) {
	c, remote := pipe(t)
	first := newRequest(t.Context(), 1, []byte{1, 2}, nil)
	second := newRequest(t.Context(), 2, []byte{1, 2}, nil)
	done := make(chan bool, 1)
	go func() { done <- c.exchange([]*request{first, second}) }()
	if frame(t, remote, flightStart) != 2 || frame(t, remote, work) != 1 || frame(t, remote, work) != 2 {
		t.Fatal("expected a flight of units 1 and 2")
	}
	if _, err := remote.Write(append(response(1, result), response(2, fatal)...)); err != nil {
		t.Fatal(err)
	}
	if !<-done {
		t.Fatal("fatal reply did not retire the socket")
	}
	if first.err != nil || string(first.reply.Result) != "{}" {
		t.Fatalf("unit 1: result=%s err=%v", first.reply.Result, first.err)
	}
	if !errors.Is(second.err, ErrInference) || second.reply.Result != nil {
		t.Fatalf("unit 2: result=%s err=%v", second.reply.Result, second.err)
	}
}

func TestFlightRechecksAreBoundToMember(t *testing.T) {
	c, remote := pipe(t)
	a := newRequest(t.Context(), 11, []byte{1, 2}, nil)
	b := newRequest(t.Context(), 22, []byte{1, 2}, nil)
	a.check = func() error { return nil }
	b.check = func() error { return errors.New("held") }
	a.hints, b.hints = &gpufeed.Dispatch{Language: "de"}, &gpufeed.Dispatch{Language: "en"}
	done := make(chan bool, 1)
	go func() { done <- c.exchange([]*request{a, b}) }()
	if frame(t, remote, flightStart) != 2 {
		t.Fatal("wrong count")
	}
	for _, r := range []*request{a, b} {
		kind, id, n, err := readHeader(remote)
		if err != nil || kind != checkedWork || id != r.id {
			t.Fatal(kind, id, n, err)
		}
		body := make([]byte, n)
		if _, err = io.ReadFull(remote, body); err != nil || !bytes.Contains(body, []byte(r.hints.Language)) {
			t.Fatal("bad hints")
		}
	}
	for _, r := range []*request{b, a, a} {
		if _, err := remote.Write(response(r.id, recheck)); err != nil {
			t.Fatal(err)
		}
		kind := granted
		if r == b {
			kind = cancel
		}
		if frame(t, remote, kind) != r.id {
			t.Fatal("misdirected grant")
		}
	}
	if _, err := remote.Write(append(response(a.id, result), response(b.id, cancelled)...)); err != nil {
		t.Fatal(err)
	}
	if <-done || a.err != nil || !errors.Is(b.err, context.Canceled) {
		t.Fatal(a.err, b.err)
	}
}

func TestFlightRejectsOutOfOrderTerminals(t *testing.T) {
	batch := []*request{{id: 1}, {id: 2}}
	if readFlight(bytes.NewReader(response(2, result)), batch, nil) == nil {
		t.Fatal("out-of-order terminal accepted")
	}
}

func TestPoolDrainsOneSlotForMixedFlight(t *testing.T) {
	c, remote := pipe(t)
	limits := gpufeed.DefaultLimits()
	units := []gpufeed.Unit{{ID: 1, Owner: 1, Samples: 1}, {ID: 2, Owner: 2, Samples: 1}, {ID: 3, Owner: 3, Samples: 1}}
	feed, err := gpufeed.New(units, 1, limits)
	if err != nil {
		t.Fatal(err)
	}
	p := pool{feed: feed, waiting: make(map[uint64]event), idle: []Client{c}}
	events := make(chan event, 6)
	var wg sync.WaitGroup
	ctx, cancelFlight := context.WithTimeout(t.Context(), 5*time.Second)
	defer cancelFlight()
	second, lose := context.WithCancel(ctx)
	defer lose()
	leases := source{1: {}, 2: {ctx: second}, 3: {}}
	for range units {
		u, ok := feed.Claim()
		if !ok {
			t.Fatal("claim failed")
		}
		wg.Go(func() { attempt(ctx, leases, u, clock.System{}, events) })
	}
	// Deliver all readiness before dispatch, independent of goroutine timing.
	for range units {
		p.receive(<-events)
	}
	p.dispatch(time.Now(), clock.System{}, &wg)
	if frame(t, remote, flightStart) != 3 {
		t.Fatal("expected one flight")
	}
	for _, u := range units {
		if frame(t, remote, work) != u.ID {
			t.Fatal("wrong request order")
		}
	}
	lose()
	if frame(t, remote, cancel) != 2 {
		t.Fatal("wrong cancellation")
	}
	for i, kind := range []byte{result, result, failed} {
		if _, err = remote.Write(response(units[i].ID, kind)); err != nil {
			t.Fatal(err)
		}
	}
	wg.Wait()
	for i := range units {
		p.receive(<-events)
		if len(p.idle) != 0 && i != 2 {
			t.Fatal("slot returned before settlement")
		}
	}
	if len(p.idle) != 1 || !feed.Done() || p.stats.Dropped != 2 || p.stats.Published != 1 || !leases[1].published || leases[2].published || leases[3].published {
		t.Fatal(p.stats)
	}
}
