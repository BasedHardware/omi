package apix

import (
	"context"
	"errors"
	"log/slog"
	"net"
	"net/http"
	"slices"
	"sync"
	"sync/atomic"
	"time"

	"github.com/prometheus/client_golang/prometheus"
	"github.com/prometheus/client_golang/prometheus/promhttp"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// Config is the shell's typed configuration. The binary fills it in once.
type Config struct {
	// UploadProxy keeps excluded multipart requests on their incumbent service.
	UploadProxy *UploadProxy
	// DetailFallback sends a plain detail read that only Python can answer to Python.
	DetailFallback http.Handler
	// MCPFallback selects the incumbent before native admission on the
	// mounted hosted MCP POST routes. A nil handler keeps the request local.
	MCPFallback func(body []byte) http.Handler
	// Addr is the API listener's address; OpsAddr serves /healthz, /readyz and /metrics on
	// a second listener, so metrics are never on the public one. Serve needs both; one
	// address for both fails at the second listen.
	Addr, OpsAddr string
	// Timeouts gives each deadline class its duration. A route whose class has no entry
	// does not mount. DefaultTimeouts returns Python's defaults.
	Timeouts map[TimeoutClass]time.Duration
	// StreamMax bounds how long a streamed response may run after its headers. Zero means
	// fifteen minutes.
	StreamMax time.Duration
	// MaxSeries is the budget of request-counter series over every mounted unit. Mount
	// refuses a unit that would exceed it.
	MaxSeries int
	// LogSalt keys the tenant hash in the request log line. At least 16 bytes.
	LogSalt []byte
	// QuietSuccess skips the request log line for a request that ended below 400 with no
	// panic stack, no undeclared reason and no failure after the status was sent (a body
	// write or a stream error). The metrics still observe every request.
	QuietSuccess bool
	// DrainDelay is how long the server keeps accepting after shutdown starts and /readyz
	// has turned 503, so the load balancer stops sending first.
	DrainDelay time.Duration
	// ShutdownTimeout is the shared API and ops grace after the drain delay.
	// Serve requires it.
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
	// Fences are checked in this order after authentication and the deletion gate.
	Fences []Fence
	// ActivityHook is required only by routes declaring AuthWithActivityHooks.
	ActivityHook ActivityHook
	// RecordsActivity names the AuthReadOnly routes on which Python's auth dependency
	// records user activity (get_current_user_uid). With ActivityHook set, admission runs
	// the hook on those routes for a gated Firebase or admin-UID principal, before the rate
	// limit: Python records before with_rate_limit counts, so a 429 has recorded too. Nil
	// records on no read-only route.
	RecordsActivity func(method, pattern string) bool
	// RequestScope, when set, wraps each routed request: the context it returns is the one
	// admission, the activity hook and the handler see, and done is told the status
	// written once the request ends. A binary uses it to count per-request effects.
	RequestScope func(ctx context.Context, method, pattern string) (scoped context.Context, done func(status int))
	// LimitRefused, when set, is told each request the route's own rate policy refused, with
	// 429 or 503, so a binary can write the incumbent's audit line for it.
	LimitRefused func(ctx context.Context, p Principal, a Attribution, limit RateLimit, status int)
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

const (
	defaultStreamMax      = 15 * time.Minute
	defaultMaxHeaderBytes = 64 << 10
	defaultSkewTerm       = 5 * time.Minute
	minLogSalt            = 16
	probeTimeout          = 2 * time.Second
)

// Server mounts units and owns the listeners, health, readiness, metrics and shutdown.
type Server struct {
	cfg     Config
	auth    Authenticators
	gate    Gate
	limits  Limiter
	clock   clock.Clock
	log     *slog.Logger
	metrics *metrics
	gather  prometheus.Gatherer

	mu       sync.Mutex
	mux      *http.ServeMux
	routes   map[string]*mounted
	units    map[string]bool
	policies map[string]rules.RouteFacts
	series   int
	probes   []probe
	started  bool
	apiAddr  net.Addr
	opsAddr  net.Addr

	draining atomic.Bool
	stopped  atomic.Bool
}

type probe struct {
	name string
	ask  func(context.Context) error
}

// New validates cfg and returns a server with no unit mounted. It opens no listener.
func New(cfg Config, auth Authenticators, gate Gate, limits Limiter, reg *prometheus.Registry, c clock.Clock, log *slog.Logger) (*Server, error) {
	if gate == nil || limits == nil || reg == nil || c == nil || log == nil {
		return nil, errors.New("apix: a gate, a limiter, a registry, a clock and a logger are required")
	}
	if cfg.MaxSeries <= 0 {
		return nil, errors.New("apix: Config.MaxSeries must be positive")
	}
	if len(cfg.LogSalt) < minLogSalt {
		return nil, errors.New("apix: Config.LogSalt must be at least 16 bytes")
	}
	for class, d := range cfg.Timeouts {
		if d <= 0 {
			return nil, errors.New("apix: Config.Timeouts has a non-positive duration for " + string(class))
		}
	}
	if !rules.ValidOrigins(cfg.CORSAllowedOrigins) {
		return nil, errors.New(`apix: Config.CORSAllowedOrigins must list exact origins, never "*"`)
	}
	if cfg.DrainDelay < 0 || cfg.ShutdownTimeout < 0 || cfg.TrustedProxyHops < 0 {
		return nil, errors.New("apix: Config has a negative duration or hop count")
	}
	for _, fence := range cfg.Fences {
		if fence == nil {
			return nil, errors.New("apix: Config.Fences contains a nil fence")
		}
	}
	cfg = withDefaults(cfg)
	cfg.Fences = slices.Clone(cfg.Fences)
	m, err := newMetrics(reg)
	if err != nil {
		return nil, err
	}
	s := &Server{
		cfg: cfg, auth: auth, gate: gate, limits: limits, clock: c, log: log, metrics: m, gather: reg,
		mux: http.NewServeMux(), routes: map[string]*mounted{}, units: map[string]bool{},
		policies: map[string]rules.RouteFacts{},
	}
	// Every path no route matches lands here: Starlette's 404, or its 405 when the path
	// exists under another method.
	s.mux.HandleFunc("/", s.unmatched)
	return s, nil
}

func withDefaults(cfg Config) Config {
	if cfg.StreamMax <= 0 {
		cfg.StreamMax = defaultStreamMax
	}
	if cfg.MaxHeaderBytes <= 0 {
		cfg.MaxHeaderBytes = defaultMaxHeaderBytes
	}
	if cfg.MaximumAge <= 0 {
		cfg.MaximumAge = defaultSkewTerm
	}
	if cfg.ClockSkewAllowance <= 0 {
		cfg.ClockSkewAllowance = defaultSkewTerm
	}
	return cfg
}

// AddReadiness registers a dependency probe that /readyz asks. Each probe gets two seconds.
func (s *Server) AddReadiness(name string, ask func(context.Context) error) error {
	if name == "" || ask == nil {
		return errors.New("apix: a readiness probe needs a name and a function")
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	if s.started {
		return errors.New("apix: readiness probes are registered before Serve")
	}
	s.probes = append(s.probes, probe{name: name, ask: ask})
	return nil
}

// Handler is the API handler: every mounted route. It is what Serve listens with on
// Config.Addr, exposed so tests and the parity kit can serve it themselves.
func (s *Server) Handler() http.Handler { return http.HandlerFunc(s.serveAPI) }

// OpsHandler serves GET /healthz (the process is up), GET /readyz (not draining and every
// probe answered) and GET /metrics.
func (s *Server) OpsHandler() http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc("GET /healthz", func(w http.ResponseWriter, _ *http.Request) {
		w.WriteHeader(http.StatusOK)
	})
	mux.HandleFunc("GET /readyz", s.ready)
	mux.Handle("GET /metrics", promhttp.HandlerFor(s.gather, promhttp.HandlerOpts{MaxRequestsInFlight: 2}))
	return mux
}

func (s *Server) ready(w http.ResponseWriter, r *http.Request) {
	if s.draining.Load() {
		http.Error(w, "draining", http.StatusServiceUnavailable)
		return
	}
	s.mu.Lock()
	probes := append([]probe(nil), s.probes...)
	s.mu.Unlock()
	for _, p := range probes {
		ctx, cancel := context.WithTimeout(r.Context(), probeTimeout)
		err := p.ask(ctx)
		cancel()
		if err != nil {
			// The probe's name is code-owned; its error text is not, and is not sent.
			http.Error(w, p.name+" unavailable", http.StatusServiceUnavailable)
			return
		}
	}
	// A dependency check may have outlasted the start of shutdown.
	if s.draining.Load() {
		http.Error(w, "draining", http.StatusServiceUnavailable)
		return
	}
	w.WriteHeader(http.StatusOK)
}

// stoppedErr is non-nil once the shutdown grace has ended: a handler still running then
// must commit nothing more.
func (s *Server) stoppedErr() error {
	if s.stopped.Load() {
		return errShutdown
	}
	return nil
}

var errShutdown = errors.New("apix: the server's shutdown grace has ended")
