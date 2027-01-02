package deletionmarkercache

import (
	"errors"
	"os"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

// One request's checks bill one read, whether the marker is absent or permits access.
func TestRequestConfirmsItsFirstAnswer(t *testing.T) {
	for name, fields := range map[string]map[string]any{"absent": nil, "restored": {"wipe_status": "cancelled"}} {
		reused := "hit"
		if fields != nil {
			reused = "confirmed"
		}
		t.Run(name, func(t *testing.T) {
			r := &marker{}
			r.set(fields)
			c := newCache(t, r, redistest.Open(t, os.Getenv), time.Millisecond)
			request, u := c.Request(), uid(t)
			for range 3 {
				got, err := request.ReadDeletionMarker(t.Context(), u)
				if err != nil || (got == nil) != (fields == nil) || got["wipe_status"] != fields["wipe_status"] {
					t.Fatalf("got %v, %v", got, err)
				}
			}
			if r.reads.Load() != 1 || count(c, reused) != 2 {
				t.Fatalf("%d reads, %v reused", r.reads.Load(), count(c, reused))
			}
			// The answer is this owner's alone.
			if _, err := request.ReadDeletionMarker(t.Context(), uid(t)); err != nil || r.reads.Load() != 2 {
				t.Fatalf("another owner: %d reads, %v", r.reads.Load(), err)
			}
		})
	}
}

// A marker written outside the writer fence is unseen only for Python's TTL: a live generation
// (twice the TTL) does not extend either answer.
func TestRequestReuseEndsWithTheTTL(t *testing.T) {
	client := redistest.Open(t, os.Getenv)
	for name, tc := range map[string]struct {
		first map[string]any
		step  time.Duration
	}{
		"absent":   {nil, time.Millisecond},
		"restored": {map[string]any{"wipe_status": "cancelled"}, MaxTTL},
	} {
		t.Run(name, func(t *testing.T) {
			r := &marker{}
			r.set(tc.first)
			c := newCache(t, r, client, tc.step)
			request, u := c.Request(), uid(t)
			if _, err := request.ReadDeletionMarker(t.Context(), u); err != nil {
				t.Fatal(err)
			}
			r.set(map[string]any{"wipe_status": "pending"})
			_, _, data := keysFor(u)
			if _, err := client.Do(t.Context(), "DEL", data); err != nil { // the shared entry expires
				t.Fatal(err)
			}
			if fields, err := request.ReadDeletionMarker(t.Context(), u); err != nil || fields["wipe_status"] != "pending" {
				t.Fatalf("got %v, %v", fields, err)
			}
		})
	}
}

// A marker written after the first answer is seen by the next check: during the write, after
// it, and when it started while the first Firestore read was in flight.
func TestRequestSeesAWriterSinceItsFirstAnswer(t *testing.T) {
	client := redistest.Open(t, os.Getenv)
	for _, during := range []bool{false, true} {
		r := &marker{}
		c := newCache(t, r, client, time.Millisecond)
		request, u, token := c.Request(), uid(t), newGeneration()
		begin := func() {
			pythonWriter(t, client, "_BEGIN", u, token)
			r.set(map[string]any{"wipe_status": "pending"})
		}
		if during {
			r.during = func() { r.during = nil; begin() }
		}
		if fields, err := request.ReadDeletionMarker(t.Context(), u); err != nil || fields != nil {
			t.Fatal(fields, err)
		}
		if !during {
			begin()
		}
		for range 2 {
			if fields, err := request.ReadDeletionMarker(t.Context(), u); err != nil || fields["wipe_status"] != "pending" {
				t.Fatalf("during=%v: got %v, %v", during, fields, err)
			}
			pythonWriter(t, client, "_END", u, token)
		}
	}
}

// What Redis cannot confirm is read from Firestore: an expired generation, a dead Redis, the
// cache off. A failed read holds nothing.
func TestRequestReadsFirestoreWhenItCannotConfirm(t *testing.T) {
	client := redistest.Open(t, os.Getenv)
	r := &marker{}
	c := newCache(t, r, client, time.Millisecond)
	request, u := c.Request(), uid(t)
	generation, _, data := keysFor(u)
	for range 2 {
		if _, err := request.ReadDeletionMarker(t.Context(), u); err != nil {
			t.Fatal(err)
		}
		if _, err := client.Do(t.Context(), "DEL", generation, data); err != nil {
			t.Fatal(err)
		}
	}
	if r.reads.Load() != 2 {
		t.Fatalf("expired generation: %d reads", r.reads.Load())
	}
	down, err := redisx.New(redisx.Config{Addr: "127.0.0.1:1", DialTimeout: 50 * time.Millisecond})
	if err != nil {
		t.Fatal(err)
	}
	for name, redis := range map[string]*redisx.Client{"down": down, "off": nil} {
		r := &marker{}
		request := newCache(t, r, redis, time.Millisecond).Request()
		if _, err := request.ReadDeletionMarker(t.Context(), u); err != nil {
			t.Fatal(err)
		}
		r.set(map[string]any{"wipe_status": "running"})
		if fields, err := request.ReadDeletionMarker(t.Context(), u); err != nil || fields["wipe_status"] != "running" || r.reads.Load() != 2 {
			t.Fatalf("%s: %v, %v after %d reads", name, fields, err, r.reads.Load())
		}
		r.err = errors.New("firestore unavailable")
		if _, err := request.ReadDeletionMarker(t.Context(), u); err == nil {
			t.Fatalf("%s: an unreadable marker must stay an error", name)
		}
	}
}
