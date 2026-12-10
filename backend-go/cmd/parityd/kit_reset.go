package main

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"log/slog"
	"net/http"
	"strings"
	"sync"
	"sync/atomic"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// TestAdminKey is the synthetic principal's prefix: `Authorization: Bearer <TestAdminKey><uid>`.
// It is the admin-key impersonation form the Python test configuration accepts
// (backend/testing/port_goldens/app.py sets ADMIN_KEY to the same value), so one
// `when.headers` works on both runtimes.
const TestAdminKey = "parity-test-admin-key:"

// Kit is everything a unit is wired with for one case. A new Kit is built on every reset.
type Kit struct {
	// Docs is the case's private project on the Firestore emulator, with the meter attached.
	Docs *docstore.Store
	// Redis is nil when the runner supplied none.
	Redis *redisx.Client
	// Clock is fixed at the case's given.clock.
	Clock clock.Clock
	// IDs is the case's seeded id sequence.
	IDs *IDs
	// Providers maps a lane to the base URL of the runner's provider stub.
	Providers map[string]string
	// Faults is the case's fault schedule; a stub adapter calls Faults.At before each port call.
	Faults *Faults
	// Background tracks work a unit starts that outlives the response; quiesce waits for it.
	Background *sync.WaitGroup
	Log        *slog.Logger
}

// Live is the kit's stand-in for the request capability until the shared HTTP shell provides
// one: it lets a unit's adapter pass docstore.Fenced an owner and the request's cancellation.
func (k *Kit) Live(ctx context.Context, tenant string) docstore.Live {
	return live{tenant: tenant, err: ctx.Err}
}

type live struct {
	tenant string
	err    func() error
}

func (l live) Err() error     { return l.err() }
func (l live) Tenant() string { return l.tenant }

// IDs derives the n-th generated id of a case from its seed, the same way the Python
// recorder does (parity_id in backend/testing/port_goldens/app.py): a unit that draws ids in
// Python's order produces Python's ids.
type IDs struct {
	seed int64
	n    atomic.Int64
}

// UUID returns the next id as a version 4 UUID string.
func (s *IDs) UUID() string {
	n := s.n.Add(1)
	sum := sha256.Sum256(fmt.Appendf(nil, "parity-id:%d:%d", s.seed, n))
	b := sum[:16]
	b[6] = b[6]&0x0f | 0x40
	b[8] = b[8]&0x3f | 0x80
	return fmt.Sprintf("%x-%x-%x-%x-%x", b[0:4], b[4:6], b[6:8], b[8:10], b[10:16])
}

type resetRequest struct {
	Clock   string            `json:"clock"`
	IDSeed  int64             `json:"id_seed"`
	Project string            `json:"project"`
	Redis   map[string]string `json:"redis"`
	Faults  []Fault           `json:"faults"`
}

// server owns the current case's wiring and swaps it whole on reset.
type server struct {
	cfg config
	log *slog.Logger

	mu      sync.RWMutex
	current *wiring
}

type wiring struct {
	kit    *Kit
	meter  *meter
	mux    *http.ServeMux
	routes []routeInfo
}

type routeInfo struct {
	Unit string `json:"unit"`
	Route
}

func newServer(cfg config, log *slog.Logger) *server { return &server{cfg: cfg, log: log} }

func (s *server) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	switch r.URL.Path {
	case "/parity/v1/reset":
		s.reset(w, r)
		return
	case "/parity/v1/meter", "/parity/v1/quiesce", "/parity/v1/routes":
		s.inspect(w, r)
		return
	}
	s.mu.RLock()
	current := s.current
	s.mu.RUnlock()
	if current == nil {
		writeJSON(w, http.StatusServiceUnavailable, map[string]string{"error": "parityd: no case is set; POST /parity/v1/reset first"})
		return
	}
	current.mux.ServeHTTP(w, r)
}

func (s *server) reset(w http.ResponseWriter, r *http.Request) {
	var req resetRequest
	if r.Method != http.MethodPost {
		writeJSON(w, http.StatusMethodNotAllowed, map[string]string{"error": "POST only"})
		return
	}
	if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
		writeJSON(w, http.StatusBadRequest, map[string]string{"error": "reset body: " + err.Error()})
		return
	}
	next, err := s.wire(r.Context(), req)
	if err != nil {
		writeJSON(w, http.StatusInternalServerError, map[string]string{"error": err.Error()})
		return
	}
	s.mu.Lock()
	previous := s.current
	s.current = next
	s.mu.Unlock()
	previous.close(s.log)
	writeJSON(w, http.StatusOK, map[string]any{"units": len(registered), "routes": next.routes})
}

// wire builds the kit and every registered unit for one case.
func (s *server) wire(ctx context.Context, req resetRequest) (*wiring, error) {
	at, err := time.Parse(time.RFC3339, req.Clock)
	if err != nil {
		return nil, fmt.Errorf("reset clock: %w", err)
	}
	if req.Project == "" {
		return nil, errors.New("reset project is required")
	}
	m := &meter{}
	docs, err := docstore.Open(ctx, docstore.Config{Project: req.Project, Emulator: s.cfg.emulator}, m.accounting())
	if err != nil {
		return nil, fmt.Errorf("open emulator project: %w", err)
	}
	next := &wiring{meter: m, mux: http.NewServeMux()}
	next.kit = &Kit{
		Docs: docs, Clock: clock.Fixed{T: at.UTC()}, IDs: &IDs{seed: req.IDSeed}, Providers: s.cfg.providers,
		Faults: newFaults(req.Faults), Background: &sync.WaitGroup{}, Log: s.log,
	}
	if s.cfg.redisAddr != "" {
		if err := next.seedRedis(ctx, s.cfg, req.Redis); err != nil {
			next.close(s.log)
			return nil, err
		}
	}
	for _, id := range unitIDs() {
		mount, err := registered[id](next.kit)
		if err != nil {
			next.close(s.log)
			return nil, fmt.Errorf("unit %s: %w", id, err)
		}
		for _, route := range mount.Routes {
			next.mux.Handle(route.Method+" "+route.Pattern, crashGuard(mount.Handler))
			next.routes = append(next.routes, routeInfo{Unit: id, Route: route})
		}
	}
	return next, nil
}

// seedRedis empties the Redis database the runner handed over and writes given.redis.
func (w *wiring) seedRedis(ctx context.Context, cfg config, seed map[string]string) error {
	client, err := redisx.New(redisx.Config{Addr: cfg.redisAddr, Password: cfg.redisPass})
	if err != nil {
		return fmt.Errorf("redis: %w", err)
	}
	w.kit.Redis = client
	if _, err := client.Do(ctx, "FLUSHDB"); err != nil {
		return fmt.Errorf("redis flush: %w", err)
	}
	for key, value := range seed {
		if _, err := client.Do(ctx, "SET", key, value); err != nil {
			return fmt.Errorf("redis seed: %w", err)
		}
	}
	return nil
}

func (w *wiring) close(log *slog.Logger) {
	if w == nil || w.kit == nil {
		return
	}
	if w.kit.Docs != nil {
		if err := w.kit.Docs.Close(); err != nil {
			log.Warn("close docstore", "error", err.Error())
		}
	}
	if w.kit.Redis != nil {
		if err := w.kit.Redis.Close(); err != nil {
			log.Warn("close redis", "error", err.Error())
		}
	}
}

func (s *server) close() {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.current.close(s.log)
	s.current = nil
}

func writeJSON(w http.ResponseWriter, status int, value any) {
	body, err := json.Marshal(value)
	if err != nil {
		http.Error(w, err.Error(), http.StatusInternalServerError)
		return
	}
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	if _, err := w.Write(body); err != nil {
		return
	}
}

// Principal reads the synthetic bearer and returns the owner uid, or the detail of the 401
// the Python auth chain answers with (backend/utils/other/endpoints.py). It verifies
// nothing: it is the kit's stand-in until the shared HTTP shell authenticates requests.
func (k *Kit) Principal(r *http.Request) (uid, refusal string) {
	authorization := r.Header.Get("Authorization")
	if authorization == "" {
		return "", "Authorization header not found"
	}
	parts := strings.Split(authorization, " ")
	if len(parts) != 2 || !strings.HasPrefix(parts[1], TestAdminKey) || len(parts[1]) == len(TestAdminKey) {
		return "", "Invalid authorization token"
	}
	return strings.TrimPrefix(parts[1], TestAdminKey), ""
}
