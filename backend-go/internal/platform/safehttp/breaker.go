package safehttp

import (
	"strings"
	"sync"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// Python's webhook circuit breaker (backend/utils/http_client.py): five consecutive
// failures open a target for 30 s, then one probe is let through.
const (
	breakerThreshold  = 5
	breakerRecovery   = 30 * time.Second
	breakerHalfOpen   = 1
	breakerMaxEntries = 500
	breakerIdleTTL    = time.Hour
)

type breakerState uint8

const (
	breakerClosed breakerState = iota
	breakerOpen
	breakerProbing
)

type breaker struct {
	failures    int
	lastFailure time.Time
	lastAccess  time.Time
	state       breakerState
	probes      int
}

// Breakers is a process-wide registry of per-target circuit breakers, keyed like Python's
// get_webhook_circuit_breaker: the URL up to its first '?' and then its first '#'. It is
// safe for concurrent use.
type Breakers struct {
	clock clock.Clock
	mu    sync.Mutex
	byKey map[string]*breaker
}

// NewBreakers returns an empty registry.
func NewBreakers(c clock.Clock) *Breakers {
	return &Breakers{clock: c, byKey: map[string]*breaker{}}
}

// BreakerKey is the registry key for a target URL.
func BreakerKey(target string) string {
	key, _, _ := strings.Cut(target, "?")
	key, _, _ = strings.Cut(key, "#")
	return key
}

func (r *Breakers) get(key string) *breaker {
	b, ok := r.byKey[key]
	if ok {
		return b
	}
	if len(r.byKey) > breakerMaxEntries {
		now := r.clock.Now()
		for k, entry := range r.byKey {
			if now.Sub(entry.lastAccess) > breakerIdleTTL {
				delete(r.byKey, k)
			}
		}
	}
	b = &breaker{lastAccess: r.clock.Now()}
	r.byKey[key] = b
	return b
}

// Allow reports whether a request to target may be sent: always while closed, once per
// recovery window while half open, never while open.
func (r *Breakers) Allow(target string) bool {
	r.mu.Lock()
	defer r.mu.Unlock()
	b := r.get(BreakerKey(target))
	now := r.clock.Now()
	b.lastAccess = now
	if b.state == breakerOpen && now.Sub(b.lastFailure) >= breakerRecovery {
		b.state, b.probes = breakerProbing, 0
	}
	switch b.state {
	case breakerClosed:
		return true
	case breakerProbing:
		if b.probes < breakerHalfOpen {
			b.probes++
			return true
		}
	case breakerOpen:
	}
	return false
}

// Release returns an admitted half-open probe that ended without an outcome (its caller was
// cancelled), so the next delivery after it may probe. Without it the breaker would stay half
// open with its one probe spent and refuse the target for the life of the process. It does
// nothing while the breaker is closed or open.
func (r *Breakers) Release(target string) {
	r.mu.Lock()
	defer r.mu.Unlock()
	b := r.get(BreakerKey(target))
	if b.state == breakerProbing && b.probes > 0 {
		b.probes--
	}
}

// Success closes the target's breaker.
func (r *Breakers) Success(target string) {
	r.mu.Lock()
	defer r.mu.Unlock()
	b := r.get(BreakerKey(target))
	b.failures, b.state, b.probes = 0, breakerClosed, 0
}

// Failure counts a failure; the fifth consecutive one opens the breaker.
func (r *Breakers) Failure(target string) {
	r.mu.Lock()
	defer r.mu.Unlock()
	b := r.get(BreakerKey(target))
	b.failures++
	b.lastFailure = r.clock.Now()
	if b.failures >= breakerThreshold {
		b.state = breakerOpen
	}
}
