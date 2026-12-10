package apix

import (
	"context"
	"errors"
	"log/slog"
	"net/http"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// Config is the shell's typed configuration. The binary fills it in once.
type Config struct {
	// Addr is the API listener's address; OpsAddr serves /healthz, /readyz and /metrics.
	// They must differ, so metrics are never on the public listener.
	Addr, OpsAddr string
	// Timeouts gives each deadline class its duration. A route whose class has no entry
	// does not mount. DefaultTimeouts returns Python's defaults.
	Timeouts map[TimeoutClass]time.Duration
	// StreamMax bounds how long a streamed response may run after its first byte.
	StreamMax time.Duration
	// MaxSeries is the budget of request-metric series over every mounted unit. Mount
	// refuses a unit that would exceed it.
	MaxSeries int
	// LogSalt keys the tenant hash in the request log line. At least 16 bytes.
	LogSalt []byte
	// DrainDelay is how long the server keeps accepting after shutdown starts and /readyz
	// has turned 503, so the load balancer stops sending first.
	DrainDelay time.Duration
	// ShutdownTimeout is how long in-flight requests may finish after the drain delay.
	ShutdownTimeout time.Duration
	// MaxHeaderBytes bounds the request header. Zero means 64 KiB.
	MaxHeaderBytes int
	// MaximumAge and ClockSkewAllowance are the clock-skew refusal's two terms: a request
	// whose x-request-start-time is older than their sum is refused with 408. Zero means
	// five minutes each, Python's defaults.
	MaximumAge, ClockSkewAllowance time.Duration
	// CORSAllowedOrigins are the exact origins a browser may call from. Empty allows none.
	// "*" is refused.
	CORSAllowedOrigins []string
	// TrustedProxyHops is how many proxies in front of the server append to
	// X-Forwarded-For. Zero uses the connection's remote address as the client address.
	TrustedProxyHops int
}

// DefaultTimeouts returns the duration Python gives each class when no environment
// variable overrides it (backend/main.py:169-199, backend/utils/other/timeout.py:64).
func DefaultTimeouts() map[TimeoutClass]time.Duration {
	return map[TimeoutClass]time.Duration{
		TimeoutDefault:             2 * time.Minute,
		TimeoutSyncJob:             25 * time.Minute,
		TimeoutAudioMerge:          10 * time.Minute,
		TimeoutAccountDeletionWipe: 25 * time.Minute,
		TimeoutListenFinalization:  25 * time.Minute,
		TimeoutStream:              2 * time.Minute,
	}
}

// Server mounts units and owns the listeners, health, readiness, metrics and shutdown.
type Server struct {
	cfg    Config
	auth   Authenticators
	gate   Gate
	limits Limiter
	clock  clock.Clock
	log    *slog.Logger
}

// New validates cfg and returns a server with no unit mounted. It opens no listener.
func New(cfg Config, auth Authenticators, gate Gate, limits Limiter, reg *prometheus.Registry, c clock.Clock, log *slog.Logger) (*Server, error) {
	if gate == nil || limits == nil || reg == nil || c == nil || log == nil {
		return nil, errors.New("apix: a gate, a limiter, a registry, a clock and a logger are required")
	}
	return &Server{cfg: cfg, auth: auth, gate: gate, limits: limits, clock: c, log: log}, nil
}

// Mount adds a unit's routes. It refuses, and mounts nothing of the unit, on: a duplicate
// method and pattern, a zero or partial Policy, a body bound of zero, an auth class with no
// authenticator, a malformed reason set, a deadline class with no duration, and a unit
// that would exceed the series budget.
func (s *Server) Mount(u Unit) error {
	return errors.New("apix: Mount is not built yet (unit " + u.Name + ")")
}

// AddReadiness registers a dependency probe that /readyz asks.
func (s *Server) AddReadiness(name string, probe func(context.Context) error) error {
	if name == "" || probe == nil {
		return errors.New("apix: a readiness probe needs a name and a function")
	}
	return errors.New("apix: AddReadiness is not built yet")
}

// Handler is the API handler: every mounted route. It is what Serve listens with on
// Config.Addr, exposed so tests and the parity kit can serve it themselves.
func (s *Server) Handler() http.Handler { return http.NotFoundHandler() }

// OpsHandler serves GET /healthz, GET /readyz and GET /metrics.
func (s *Server) OpsHandler() http.Handler { return http.NotFoundHandler() }

// Serve listens until ctx ends, then drains: /readyz turns 503, the listener keeps
// accepting for Config.DrainDelay, in-flight requests get Config.ShutdownTimeout to finish,
// and after that every Call reports an error so nothing more is committed.
func (s *Server) Serve(ctx context.Context) error {
	<-ctx.Done()
	return errors.New("apix: Serve is not built yet")
}
