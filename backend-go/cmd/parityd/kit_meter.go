package main

import (
	"context"
	"errors"
	"net/http"
	"strconv"
	"sync"
	"sync/atomic"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// meter counts billed-equivalent Firestore operations from docstore's accounting hooks: one
// read per looked-up document (found or missing) and per query result, one for a query that
// returns nothing, plus skipped offset rows; one write or delete per committed write. The
// Python recorder counts the same way (_Cost in backend/testing/port_goldens/app.py).
type meter struct {
	reads, writes, deletes atomic.Int64
}

func (m *meter) accounting() docstore.Accounting {
	return docstore.Accounting{
		Enabled: func(context.Context) bool { return true },
		Read:    func(_, _, _ string, count int) { m.reads.Add(int64(count)) },
		Write: func(_, operation, _ string) {
			if operation == "delete" {
				m.deletes.Add(1)
				return
			}
			m.writes.Add(1)
		},
	}
}

type meterReply struct {
	Reads   int64 `json:"firestore_reads"`
	Writes  int64 `json:"firestore_writes"`
	Deletes int64 `json:"firestore_deletes"`
}

// inspect serves the read-only test routes for the current case.
func (s *server) inspect(w http.ResponseWriter, r *http.Request) {
	s.mu.RLock()
	current := s.current
	s.mu.RUnlock()
	if current == nil {
		writeJSON(w, http.StatusServiceUnavailable, map[string]string{"error": "parityd: no case is set"})
		return
	}
	switch r.URL.Path {
	case "/parity/v1/meter":
		writeJSON(w, http.StatusOK, meterReply{
			Reads: current.meter.reads.Load(), Writes: current.meter.writes.Load(), Deletes: current.meter.deletes.Load(),
		})
	case "/parity/v1/routes":
		writeJSON(w, http.StatusOK, current.routes)
	case "/parity/v1/quiesce":
		wait := 20 * time.Second
		if ms, err := strconv.Atoi(r.URL.Query().Get("timeout_ms")); err == nil && ms > 0 {
			wait = time.Duration(ms) * time.Millisecond
		}
		quiet := waitGroup(r.Context(), current.kit.Background, wait)
		writeJSON(w, http.StatusOK, map[string]bool{"quiet": quiet})
	}
}

// waitGroup reports whether every tracked background task finished within the wait.
func waitGroup(ctx context.Context, group *sync.WaitGroup, wait time.Duration) bool {
	done := make(chan struct{})
	go func() {
		group.Wait()
		close(done)
	}()
	timer := time.NewTimer(wait)
	defer timer.Stop()
	select {
	case <-done:
		return true
	case <-timer.C:
		return false
	case <-ctx.Done():
		return false
	}
}

// Fault is one entry of a case's given.faults: fail the nth call (from 1) of a port.
type Fault struct {
	Port  string `json:"port"`
	Nth   int    `json:"nth"`
	Fault string `json:"fault"`
}

// ErrTransient is what a stub adapter returns for an injected transient fault.
var ErrTransient = errors.New("parityd: injected transient fault")

// errCrash unwinds the handler at an injected crash point: nothing after the port call runs
// and the client sees a dropped connection, as it would if the process had died there.
var errCrash = errors.New("parityd: injected crash")

// Faults applies a case's fault schedule. A unit's stub adapter calls At with the port's
// name before each call it makes; the hook exists only in parityd's stub wiring.
type Faults struct {
	mu       sync.Mutex
	schedule []Fault
	calls    map[string]int
}

func newFaults(schedule []Fault) *Faults {
	return &Faults{schedule: schedule, calls: map[string]int{}}
}

// At counts one call of port and returns ErrTransient when a transient fault is scheduled
// for it. A scheduled crash does not return: it ends the request the way a dead process
// would. Each fault fires once, so the redelivered request runs clean.
func (f *Faults) At(port string) error {
	f.mu.Lock()
	f.calls[port]++
	n := f.calls[port]
	var hit *Fault
	for i := range f.schedule {
		if f.schedule[i].Port == port && f.schedule[i].Nth == n {
			hit = &f.schedule[i]
			break
		}
	}
	f.mu.Unlock()
	if hit == nil {
		return nil
	}
	if hit.Fault == "crash" {
		panic(errCrash)
	}
	return ErrTransient
}

// Calls reports how many times each port was called, so the runner can enumerate one fault
// per call index.
func (f *Faults) Calls() map[string]int {
	f.mu.Lock()
	defer f.mu.Unlock()
	out := make(map[string]int, len(f.calls))
	for port, n := range f.calls {
		out[port] = n
	}
	return out
}

// crashGuard turns an injected crash into an aborted response and leaves every other panic
// to net/http, which reports it.
func crashGuard(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		defer func() {
			if recovered := recover(); recovered != nil {
				if err, ok := recovered.(error); ok && errors.Is(err, errCrash) {
					panic(http.ErrAbortHandler)
				}
				panic(recovered)
			}
		}()
		next.ServeHTTP(w, r)
	})
}
