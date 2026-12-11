// Package kit holds the parts of the parity kit binary (cmd/parityd) that need nothing but
// the standard library: the seeded id sequence, the fault schedule and the wait for
// background work. It sits under tools/parity so that it is a frozen harness path: a port
// lane uses these through parityd's Kit and never changes them.
package kit

import (
	"context"
	"crypto/sha256"
	"errors"
	"fmt"
	"maps"
	"net"
	"net/http"
	"strings"
	"sync"
	"sync/atomic"
	"time"
)

// IDs derives the n-th generated id of a case from its seed, the same way the Python
// recorder does (parity_id in backend/testing/port_goldens/app.py): a unit that draws ids in
// Python's order produces Python's ids.
type IDs struct {
	seed int64
	n    atomic.Int64
}

// NewIDs starts a case's id sequence at its given.id_seed.
func NewIDs(seed int64) *IDs { return &IDs{seed: seed} }

// UUID returns the next id as a version 4 UUID string.
func (s *IDs) UUID() string {
	n := s.n.Add(1)
	sum := sha256.Sum256(fmt.Appendf(nil, "parity-id:%d:%d", s.seed, n))
	b := sum[:16]
	b[6] = b[6]&0x0f | 0x40
	b[8] = b[8]&0x3f | 0x80
	return fmt.Sprintf("%x-%x-%x-%x-%x", b[0:4], b[4:6], b[6:8], b[8:10], b[10:16])
}

// Fault is one entry of a case's given.faults: fail the nth call (from 1) of a port.
type Fault struct {
	Port string `json:"port"`
	Nth  int    `json:"nth"`
	// Fault is "crash" or "transient".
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
	fired    []bool
	calls    map[string]int
}

// NewFaults returns the schedule for one case; nil schedules nothing and still counts calls.
func NewFaults(schedule []Fault) *Faults {
	return &Faults{schedule: schedule, fired: make([]bool, len(schedule)), calls: map[string]int{}}
}

// At counts one call of port and returns ErrTransient when a transient fault is scheduled
// for it. A scheduled crash does not return: it ends the request the way a dead process
// would. Each fault fires once, so the redelivered request runs clean.
func (f *Faults) At(port string) error {
	f.mu.Lock()
	f.calls[port]++
	n := f.calls[port]
	kind := ""
	for i, fault := range f.schedule {
		if fault.Port == port && fault.Nth == n && !f.fired[i] {
			f.fired[i], kind = true, fault.Fault
			break
		}
	}
	f.mu.Unlock()
	switch kind {
	case "":
		return nil
	case "crash":
		panic(errCrash)
	default:
		return ErrTransient
	}
}

// Calls reports how many times each port was called, so the runner can schedule one fault
// per call index.
func (f *Faults) Calls() map[string]int {
	f.mu.Lock()
	defer f.mu.Unlock()
	return maps.Clone(f.calls)
}

// CrashGuard turns an injected crash into an aborted response and leaves every other panic
// to net/http, which reports it.
func CrashGuard(next http.Handler) http.Handler {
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

// Quiet reports whether every tracked background task finished within the wait.
func Quiet(ctx context.Context, group *sync.WaitGroup, wait time.Duration) bool {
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

// Loopback accepts only a literal loopback IP with a port, optionally after http:// or
// https:// and optionally followed by a path. A host name is refused: it can resolve anywhere.
func Loopback(endpoint string) bool {
	endpoint = strings.TrimPrefix(strings.TrimPrefix(endpoint, "http://"), "https://")
	hostport, _, _ := strings.Cut(endpoint, "/")
	host, _, err := net.SplitHostPort(hostport)
	if err != nil {
		return false
	}
	ip := net.ParseIP(host)
	return ip != nil && ip.IsLoopback()
}

// CredentialVariables must be unset where the kit runs: a parity run has nothing to reach
// production with.
func CredentialVariables() []string {
	return []string{"GOOGLE_APPLICATION_CREDENTIALS", "SERVICE_ACCOUNT_JSON", "FIREBASE_AUTH_CREDENTIALS_PATH"}
}

// RefuseUnsafe is the kit binary's start-up gate: no credential in the environment, and
// every endpoint (named by the flag that set it) a loopback address.
func RefuseUnsafe(endpoints map[string]string, getenv func(string) string) error {
	for _, name := range CredentialVariables() {
		if getenv(name) != "" {
			return fmt.Errorf("%s is set: parityd runs with no credential", name)
		}
	}
	for name, endpoint := range endpoints {
		if !Loopback(endpoint) {
			return fmt.Errorf("%s=%q is not a loopback address", name, endpoint)
		}
	}
	return nil
}
