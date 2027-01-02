package main

import (
	"context"
	"crypto/rand"
	"crypto/subtle"
	"errors"
	"log/slog"
	"math/big"
	"net"
	"net/http"
	"sync"
	"sync/atomic"
	"time"

	"github.com/coder/websocket"

	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

// server owns every socket and process-scoped task of one pod.
type server struct {
	pcm   pcmBudget
	cfg   config
	sinks sinks
	m     *metrics
	log   *slog.Logger

	draining  atomic.Bool
	preStop   sync.Once
	restarted chan struct{}

	mu    sync.Mutex
	conns map[*connection]struct{}

	// drains owns closed private-cloud sockets' producer release at process scope.
	drains *drainRegistry
}

func (s *server) consumerInterval() time.Duration {
	if s != nil && s.cfg.consumerInterval > 0 {
		return s.cfg.consumerInterval
	}
	return time.Second
}

func newServer(cfg config, s sinks, m *metrics, log *slog.Logger) *server {
	m.pcmLimit.Set(float64(cfg.adapters.pcmLimit))
	return &server{pcm: pcmBudget{limit: cfg.adapters.pcmLimit}, restarted: make(chan struct{}), cfg: cfg, sinks: s, m: m, log: log, conns: map[*connection]struct{}{}, drains: newDrainRegistry(m, log)}
}

// routes serves the pod. lifetime outlives every socket: consumers run
// under it, not under the HTTP request, and it ends only after the drain.
func (s *server) routes(lifetime context.Context) http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc("GET /health", func(w http.ResponseWriter, _ *http.Request) {
		s.writeStatus(w, http.StatusOK, "healthy")
	})
	// Readiness for the load balancer: 503 once drain begins. /health stays 200.
	mux.HandleFunc("GET /ready", func(w http.ResponseWriter, _ *http.Request) {
		if s.draining.Load() {
			s.writeStatus(w, http.StatusServiceUnavailable, "draining")
			return
		}
		s.writeStatus(w, http.StatusOK, "ready")
	})
	// The preStop hook curls this from inside the pod. Only a loopback peer may drain:
	// the ingress routes the path, so an off-pod caller presents a non-loopback address.
	mux.HandleFunc("POST /__internal/drain", func(w http.ResponseWriter, r *http.Request) {
		if !loopback(r.RemoteAddr) {
			w.WriteHeader(http.StatusForbidden)
			return
		}
		s.handleDrain(lifetime, w, r)
	})
	mux.Handle("GET /metrics", s.m.handler(s.cfg))
	// Required-but-missing credentials still go through the pre-upgrade 403 gate.
	if s.cfg.mode == modeShadow && (len(s.cfg.sharedSecret) > 0 || s.cfg.sharedSecretRequired) {
		mux.HandleFunc(mirrorPath, func(w http.ResponseWriter, r *http.Request) {
			s.listen(lifetime, w, r)
		})
	}
	if s.cfg.mirrorOnly {
		return mux
	}
	mux.HandleFunc("/v1/trigger/listen", func(w http.ResponseWriter, r *http.Request) {
		s.listen(lifetime, w, r)
	})
	return mux
}

func (s *server) writeStatus(w http.ResponseWriter, code int, status string) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(code)
	if _, err := w.Write([]byte(`{"status":"` + status + `"}`)); err != nil {
		s.log.Debug("pushd status write failed", "error_type", errorType(err))
	}
}

func loopback(remote string) bool {
	host, _, err := net.SplitHostPort(remote)
	if err != nil {
		return false
	}
	ip := net.ParseIP(host)
	return ip != nil && (ip.Equal(net.IPv4(127, 0, 0, 1)) || ip.Equal(net.IPv6loopback))
}

func (s *server) beginDrain() {
	s.mu.Lock()
	already := s.draining.Swap(true)
	s.mu.Unlock()
	if !already {
		s.m.ready.Set(0)
		s.m.draining.Set(1)
		s.log.Info("pushd drain started")
	}
}

// sharedSecretHeader carries PUSHER_SHARED_SECRET from the listen connector.
const sharedSecretHeader = "X-Pusher-Secret"

// authorized reports whether r may open a trigger stream.
func (s *server) authorized(r *http.Request) bool {
	outcome := "verified"
	allowed := false
	switch {
	case len(s.cfg.sharedSecret) == 0 && s.cfg.sharedSecretRequired:
		outcome = "rejected_no_secret"
	case len(s.cfg.sharedSecret) == 0:
		outcome = "unverified_no_secret"
		allowed = true
	case len(r.Header.Values(sharedSecretHeader)) == 0:
		outcome = "rejected_no_header"
	case subtle.ConstantTimeCompare([]byte(r.Header.Get(sharedSecretHeader)), s.cfg.sharedSecret) != 1:
		outcome = "rejected_mismatch"
	default:
		allowed = true
	}
	s.m.auth.WithLabelValues(outcome).Inc()
	return allowed
}

// listen is /v1/trigger/listen. A missing or wrong shared secret and a bad query are refused
// 403 before the upgrade, as Python Pusher's pre-accept close and FastAPI's validation do;
// every other refusal accepts first so listen sees a clean close frame.
func (s *server) listen(ctx context.Context, w http.ResponseWriter, r *http.Request) {
	started := time.Now()
	query := r.URL.Query()
	if r.URL.Path == mirrorPath {
		// Keep owner identity out of access-log URLs.
		query.Set("uid", r.Header.Get("X-Mirror-Owner"))
	}
	params, err := pushd.ParseParams(query)
	if err != nil || !s.authorized(r) {
		s.m.httpRequests.WithLabelValues("4xx").Inc()
		w.WriteHeader(http.StatusForbidden)
		return
	}
	var mirror *custodyMirror
	if r.URL.Path == mirrorPath {
		mirror = newMirror(r, params.SampleRate)
		if mirror == nil || params.UID == "" || s.cfg.mode != modeShadow {
			w.WriteHeader(http.StatusForbidden)
			return
		}
	} else if r.URL.Query().Has("mirror_id") {
		w.WriteHeader(http.StatusForbidden)
		return
	}
	ws, err := websocket.Accept(w, r, &websocket.AcceptOptions{CompressionMode: websocket.CompressionDisabled})
	if err != nil {
		return
	}
	s.m.httpRequests.WithLabelValues("1xx").Inc()
	s.m.httpResponse.Observe(time.Since(started).Seconds())
	ws.SetReadLimit(s.cfg.maxFrameBytes)
	admission := pushd.Admit(params, s.draining.Load())
	c := &connection{srv: s, ws: ws, mirror: mirror, params: params, timelineV2: admission.TimelineV2, started: time.Now(), seen: "none"}
	defer c.observeClose()
	if admission.TimelineV2 && !s.send(ctx, ws, pushd.AudioTimelineAckFrame()) {
		s.closeNow(ws)
		return
	}
	if enabled := s.cfg.adapters.closeNotify; enabled != nil && mirror == nil && admission.Close != pushd.ClosePolicy && params.RecordCloseProtocol != nil && *params.RecordCloseProtocol == pushd.RecordCloseVersion && enabled(params.UID) {
		if !s.send(ctx, ws, pushd.RecordCloseAckFrame()) {
			s.closeNow(ws)
			return
		}
		c.protocol = pushd.NewCloseState()
	}
	if admission.Close != 0 {
		reason := reasonAdmission
		if admission.Close == pushd.CloseGoingAway {
			reason = reasonDraining
		}
		s.m.sessions.WithLabelValues("refused", reason).Inc()
		s.closeSocket(ws, admission.Close, admission.Reason)
		return
	}
	if code, reason, metricReason := s.register(c); code != 0 {
		s.m.sessions.WithLabelValues("refused", metricReason).Inc()
		s.closeSocket(ws, code, reason)
		return
	}
	defer s.unregister(c)
	// Every exit releases the transport, including one whose close handshake never ends.
	defer s.closeNow(ws)
	if mirror == nil {
		s.m.journeyAccepted.Inc()
	}
	c.run(ctx)
}

func (s *server) send(ctx context.Context, ws *websocket.Conn, frame []byte) bool {
	ctx, cancel := context.WithTimeout(ctx, 5*time.Second)
	defer cancel()
	return ws.Write(ctx, websocket.MessageBinary, frame) == nil
}

// closeSocket sends a close frame and waits up to five seconds for the peer's answer.
func (s *server) closeSocket(ws *websocket.Conn, code int, reason string) {
	if err := ws.Close(websocket.StatusCode(code), reason); err != nil {
		s.log.Debug("pushd close handshake incomplete", "error_type", errorType(err))
	}
}

func (s *server) closeNow(ws *websocket.Conn) {
	if err := ws.CloseNow(); err != nil {
		s.log.Debug("pushd close failed", "error_type", errorType(err))
	}
}

func (s *server) register(c *connection) (int, string, string) {
	s.mu.Lock()
	defer s.mu.Unlock()
	if s.draining.Load() {
		return pushd.CloseGoingAway, "Server draining", reasonDraining
	}
	if len(s.conns) >= s.cfg.maxSessions {
		return pushd.CloseTryAgainLater, "", reasonCapacity
	}
	s.conns[c] = struct{}{}
	s.m.active.Inc()
	return 0, "", ""
}

func (s *server) unregister(c *connection) {
	s.mu.Lock()
	defer s.mu.Unlock()
	delete(s.conns, c)
	s.m.active.Dec()
}

func (s *server) sessions() int {
	s.mu.Lock()
	defer s.mu.Unlock()
	return len(s.conns)
}

// shutdown refuses new sockets before staggering restart frames. Queue and custody
// drains keep their separate budgets after the last restart (drain_registry.go).
func (s *server) shutdown(ctx context.Context) error {
	s.beginDrain()
	s.restartSockets(ctx, func(c *connection) {
		c.closeFor(pushd.CloseServiceRestart, reasonShutdown)
	})
	waitUntil(ctx, func() bool { return s.sessions() == 0 })
	var errs []error
	if s.sessions() != 0 {
		// A socket still inside a custody call keeps its token held: it is never abandoned.
		errs = append(errs, errors.New("pushd sockets still open at the shutdown deadline"))
	}
	errs = append(errs, s.drains.shutdown(ctx, s.cfg.custodyDrainGrace))
	return errors.Join(errs...)
}

// restartSockets gives peers at least half the grace to leave on their own. Put
// one restart in each slot of the final five seconds (or less) so even a full pod
// cannot randomly bunch all its reconnects together. Absolute times keep a slow
// scheduler from adding one delay per socket. Cancellation flushes all slots.
func (s *server) restartSockets(ctx context.Context, restart func(*connection)) {
	grace := s.cfg.shutdownGrace
	if deadline, ok := ctx.Deadline(); ok {
		// Even a shortened shutdown must leave time for the close handshakes.
		grace = min(grace, max(0, time.Until(deadline)/2))
	}
	window := min(grace/2, 5*time.Second)
	start := time.Now().Add(grace - window)
	if grace > 0 {
		quiet, cancel := context.WithDeadline(ctx, start)
		waitUntil(quiet, func() bool { return s.sessions() == 0 })
		cancel()
	}
	s.mu.Lock()
	open := make([]*connection, 0, len(s.conns))
	for c := range s.conns {
		open = append(open, c)
	}
	s.mu.Unlock()
	if len(open) == 0 {
		return
	}
	slot := window / time.Duration(len(open))
	// Randomize the phase across pods, then pace each pod evenly.
	if slot > 0 {
		if offset, err := rand.Int(rand.Reader, big.NewInt(int64(slot))); err == nil {
			start = start.Add(time.Duration(offset.Int64()))
		}
	}
	for _, c := range open {
		if s.sessions() == 0 {
			return
		}
		if delay := time.Until(start); delay > 0 && ctx.Err() == nil {
			select {
			case <-time.After(delay):
			case <-ctx.Done():
			}
		}
		restart(c)
		start = start.Add(slot)
	}
}

func waitUntil(ctx context.Context, done func() bool) {
	tick := time.NewTicker(20 * time.Millisecond)
	defer tick.Stop()
	for !done() {
		select {
		case <-ctx.Done():
			return
		case <-tick.C:
		}
	}
}
