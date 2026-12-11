// Command parityd is a KIT BINARY and must never become a production server.
//
// It exists so the parity runner (tools/parity) can drive the Go draft of a port unit from
// outside: it mounts the case unit's real routes over stub wiring, on loopback only,
// next to unscoped test routes that reset the clock, the id seed and the store, read the
// Firestore operation meter, and wait for background work. It accepts a synthetic bearer
// instead of verifying a token. Nothing here is safe to expose: production gets its own
// binary (cmd/apid). cmd/jobd is the precedent for a binary of this kind.
//
// Unit factories live in cmd/parityd/unit_<id>.go. The integration lane owns the
// registry here. The standard-library-only helpers live in tools/parity/kit.
package main

import (
	"context"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"log/slog"
	"net"
	"net/http"
	"os"
	"os/signal"
	"runtime"
	"sort"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"syscall"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/tools/parity/kit"
)

// TestAdminKey is the synthetic principal's prefix: `Authorization: Bearer <TestAdminKey><uid>`.
// It is the shell's test key, and the Python recorder sets ADMIN_KEY to the same value
// (backend/testing/port_goldens/app.py), so one `when.headers` works on both runtimes.
const TestAdminKey = apitest.TestAdminKey

// Kit is everything a unit is wired with for one case. A new Kit is built on every reset.
type Kit struct {
	// Docs is the case's private project on the Firestore emulator, with the meter attached.
	Docs *docstore.Store
	// Redis is nil when the runner supplied none.
	Redis *redisx.Client
	// Clock is fixed at the case's given.clock.
	Clock clock.Clock
	// IDs is the case's seeded id sequence.
	IDs *kit.IDs
	// Providers maps a lane to the base URL of the runner's provider stub.
	Providers map[string]string
	// Faults is the case's fault schedule; a stub adapter calls Faults.At before each port call.
	Faults *kit.Faults
	// Background tracks work a unit starts that outlives the response; quiesce waits for it.
	Background *sync.WaitGroup
	Log        *slog.Logger
}

// Mount is what one unit contributes: its routes, as the Python app spells them, and the
// handler that serves them.
type Mount struct {
	Routes  []Route
	Handler http.Handler
}

// Route is one method and path pattern in net/http's ServeMux form.
type Route struct {
	Method  string `json:"method"`
	Pattern string `json:"path"`
}

// Serve mounts a unit built on the shared HTTP shell: its routes, served by the shell's own
// test handler with the kit's fixed clock. deps carries the unit's gate and limiter.
func (k *Kit) Serve(unit apix.Unit, deps apitest.Deps) Mount {
	if deps.Clock == nil {
		deps.Clock = k.Clock
	}
	routes := make([]Route, 0, len(unit.Routes))
	for _, route := range unit.Routes {
		routes = append(routes, Route{Method: route.Method, Pattern: route.Pattern})
	}
	return Mount{Routes: routes, Handler: apitest.Handler(unit, deps)}
}

// unitFactory builds one unit for one case from the kit. It runs again on every reset, so a
// unit holds no state across cases.
type unitFactory func(k *Kit) (Mount, error)

var registered = map[string]unitFactory{
	"action-items":        mountActionItems,
	"apps-catalog":        mountAppsCatalog,
	"conversations-read":  mountConversationsRead,
	"conversations-write": mountConversationsWrite,
	"edge":                mountEdge,
	"entitlements":        mountEntitlements,
	"folders":             mountFolders,
	"goals":               mountGoals,
	"memories":            mountMemories,
	"phone-calls":         mountPhoneCalls,
	"pilot":               mountPilot,
	"review":              mountReview,
	"staged-tasks":        mountStagedTasks,
	"telemetry":           mountTelemetry,
	"updates":             mountUpdates,
	"user-content":        mountUserContent,
	"user-notifications":  mountUserNotifications,
	"users":               mountUsers,
	"workstreams":         mountWorkstreams,
}

func unitIDs() []string {
	ids := make([]string, 0, len(registered))
	for id := range registered {
		ids = append(ids, id)
	}
	sort.Strings(ids)
	return ids
}

type providerFlags map[string]string

func (p providerFlags) String() string { return fmt.Sprint(map[string]string(p)) }

func (p providerFlags) Set(value string) error {
	lane, base, ok := strings.Cut(value, "=")
	if !ok || lane == "" || base == "" {
		return errors.New("want lane=http://127.0.0.1:port")
	}
	p[lane] = base
	return nil
}

type config struct {
	listen    string
	emulator  string
	redisAddr string
	redisPass string
	providers providerFlags
}

func main() {
	if err := run(os.Args[1:]); err != nil {
		fmt.Fprintln(os.Stderr, "parityd:", err)
		os.Exit(2)
	}
}

func run(args []string) error {
	cfg := config{providers: providerFlags{}}
	flags := flag.NewFlagSet("parityd", flag.ContinueOnError)
	flags.StringVar(&cfg.listen, "listen", "127.0.0.1:0", "loopback address to serve on; port 0 lets the kernel choose")
	flags.StringVar(&cfg.emulator, "firestore-emulator", os.Getenv("FIRESTORE_EMULATOR_HOST"), "Firestore emulator host:port (loopback IP)")
	flags.StringVar(&cfg.redisAddr, "redis", os.Getenv("REDIS_TEST_ADDR"), "Redis host:port (loopback); empty runs units without Redis")
	flags.Var(cfg.providers, "provider", "lane=base URL of the runner's provider stub; repeatable")
	if err := flags.Parse(args); err != nil {
		return err
	}
	cfg.redisPass = os.Getenv("REDIS_TEST_PASSWORD")
	if cfg.emulator == "" {
		return errors.New("-firestore-emulator (or FIRESTORE_EMULATOR_HOST) is required: units run on the emulator only")
	}
	// The start-up gate: no credential in the environment, every endpoint a loopback address.
	if err := kit.RefuseUnsafe(cfg.endpoints(), os.Getenv); err != nil {
		return err
	}
	// The SDK's environment shortcut dials without docstore's accounting interceptors.
	if err := os.Unsetenv("FIRESTORE_EMULATOR_HOST"); err != nil {
		return err
	}
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()
	listener, err := (&net.ListenConfig{}).Listen(ctx, "tcp", cfg.listen)
	if err != nil {
		return err
	}
	srv := &server{cfg: cfg, log: slog.New(slog.NewTextHandler(os.Stderr, &slog.HandlerOptions{Level: slog.LevelWarn}))}
	defer srv.close()
	httpServer := &http.Server{Handler: srv, ReadHeaderTimeout: 10 * time.Second}
	// The runner reads this line to learn the port.
	fmt.Printf("PARITYD LISTEN http://%s units=%s\n", listener.Addr(), strings.Join(unitIDs(), ","))
	done := make(chan error, 1)
	go func() { done <- httpServer.Serve(listener) }()
	select {
	case err := <-done:
		return err
	case <-ctx.Done():
		shutdown, cancel := context.WithTimeout(context.Background(), 5*time.Second)
		defer cancel()
		return httpServer.Shutdown(shutdown)
	}
}

// endpoints lists every address this process listens on or dials, by the flag that set it.
func (cfg config) endpoints() map[string]string {
	endpoints := map[string]string{"-listen": cfg.listen, "-firestore-emulator": cfg.emulator}
	if cfg.redisAddr != "" {
		endpoints["-redis"] = cfg.redisAddr
	}
	for lane, base := range cfg.providers {
		endpoints["-provider "+lane] = base
	}
	return endpoints
}

// meter counts billed-equivalent Firestore operations from docstore's accounting hooks: one
// read per looked-up document (found or missing) and per query result, one for a query that
// returns nothing, plus skipped offset rows; one write or delete per committed write. The
// Python recorder counts the same way (_Cost in backend/testing/port_goldens/app.py).
type meter struct {
	reads, gateReads, fenceReads, writes, deletes atomic.Int64
}

func (m *meter) accounting() docstore.Accounting {
	return docstore.Accounting{
		Enabled: func(context.Context) bool { return true },
		Read:    m.read,
		Write: func(_, operation, _ string) {
			if operation == "delete" {
				m.deletes.Add(1)
				return
			}
			m.writes.Add(1)
		},
	}
}

func (m *meter) read(collection, kind, _ string, count int) {
	m.reads.Add(int64(count))
	if collection != docstore.MarkerCollection || (kind != "lookup" && kind != "not_found") {
		return
	}
	// The accounting callback runs inline in the SDK's receive path. Only a Get
	// directly from the fence callback qualifies, including on transaction retries.
	const store = "github.com/BasedHardware/omi/backend-go/internal/platform/docstore."
	var pcs [64]uintptr
	frames := runtime.CallersFrames(pcs[:runtime.Callers(2, pcs[:])])
	for {
		frame, more := frames.Next()
		switch frame.Function {
		case store + "(*Store).ReadDeletionMarker", store + "(*Reader).ReadDeletionMarker":
			m.gateReads.Add(int64(count))
			return
		case store + "(*Tx).Get":
			caller, _ := frames.Next()
			if caller.Function == store+"(*Store).fenced.func1" {
				m.fenceReads.Add(int64(count))
			}
			return
		}
		if !more {
			return
		}
	}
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
	redis  *redisx.Client
	mux    *http.ServeMux
	routes []routeInfo
}

type routeInfo struct {
	Unit string `json:"unit"`
	Route
}

type resetRequest struct {
	Unit      string              `json:"unit"`
	Clock     string              `json:"clock"`
	IDSeed    int64               `json:"id_seed"`
	Project   string              `json:"project"`
	Redis     map[string]string   `json:"redis"`
	RedisSets map[string][]string `json:"redis_sets"`
	RedisDown bool                `json:"redis_down"`
	Faults    []kit.Fault         `json:"faults"`
}

func (s *server) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	if r.URL.Path == "/parity/v1/reset" {
		s.reset(w, r)
		return
	}
	s.mu.RLock()
	current := s.current
	s.mu.RUnlock()
	if current == nil {
		writeJSON(w, http.StatusServiceUnavailable, map[string]string{"error": "parityd: no case is set; POST /parity/v1/reset first"})
		return
	}
	switch r.URL.Path {
	case "/parity/v1/meter":
		redisAfter, err := current.observeRedis(r.Context(), r.URL.Query()["redis_key"])
		if err != nil {
			writeJSON(w, http.StatusInternalServerError, map[string]string{"error": err.Error()})
			return
		}
		writeJSON(w, http.StatusOK, map[string]any{
			"firestore_reads": current.meter.reads.Load(), "firestore_writes": current.meter.writes.Load(),
			"firestore_deletes": current.meter.deletes.Load(), "port_calls": current.kit.Faults.Calls(),
			"redis_after":          redisAfter,
			"firestore_gate_reads": current.meter.gateReads.Load(), "firestore_fence_reads": current.meter.fenceReads.Load(),
		})
	case "/parity/v1/routes":
		writeJSON(w, http.StatusOK, current.routes)
	case "/parity/v1/quiesce":
		wait := 20 * time.Second
		if ms, err := strconv.Atoi(r.URL.Query().Get("timeout_ms")); err == nil && ms > 0 {
			wait = time.Duration(ms) * time.Millisecond
		}
		writeJSON(w, http.StatusOK, map[string]bool{"quiet": kit.Quiet(r.Context(), current.kit.Background, wait)})
	default:
		current.mux.ServeHTTP(w, r)
	}
}

func (w *wiring) observeRedis(ctx context.Context, keys []string) (map[string]any, error) {
	values := make(map[string]any, len(keys))
	if len(keys) > 0 && w.redis == nil {
		return nil, errors.New("redis observation requires Redis")
	}
	for _, key := range keys {
		value, found, err := w.redis.Get(ctx, key)
		if err != nil {
			return nil, fmt.Errorf("observe Redis: %w", err)
		}
		values[key] = nil
		if found {
			values[key] = value
		}
	}
	return values, nil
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
	ids := unitIDs()
	if req.Unit != "" {
		if _, ok := registered[req.Unit]; !ok {
			writeJSON(w, http.StatusBadRequest, map[string]string{"error": "unknown unit: " + req.Unit})
			return
		}
		ids = []string{req.Unit}
	}
	next, err := s.wire(r.Context(), req, ids)
	if err != nil {
		writeJSON(w, http.StatusInternalServerError, map[string]string{"error": err.Error()})
		return
	}
	s.mu.Lock()
	previous := s.current
	s.current = next
	s.mu.Unlock()
	previous.close(s.log)
	writeJSON(w, http.StatusOK, map[string]any{"units": len(ids), "routes": next.routes})
}

// wire builds the kit and mounts the selected units for one case.
func (s *server) wire(ctx context.Context, req resetRequest, ids []string) (*wiring, error) {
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
		Docs: docs, Clock: clock.Fixed{T: at.UTC()}, IDs: kit.NewIDs(req.IDSeed), Providers: s.cfg.providers,
		Faults: kit.NewFaults(req.Faults), Background: &sync.WaitGroup{}, Log: s.log,
	}
	if s.cfg.redisAddr != "" {
		if err := next.seedRedis(ctx, s.cfg, req); err != nil {
			next.close(s.log)
			return nil, err
		}
	}
	for _, id := range ids {
		mount, err := registered[id](next.kit)
		if err != nil {
			next.close(s.log)
			return nil, fmt.Errorf("unit %s: %w", id, err)
		}
		for _, route := range mount.Routes {
			next.mux.Handle(route.Method+" "+route.Pattern, kit.CrashGuard(mount.Handler))
			next.routes = append(next.routes, routeInfo{Unit: id, Route: route})
		}
	}
	return next, nil
}

// seedRedis empties the Redis database the runner handed over and writes given.redis.
func (w *wiring) seedRedis(ctx context.Context, cfg config, req resetRequest) error {
	client, err := redisx.New(redisx.Config{Addr: cfg.redisAddr, Password: cfg.redisPass})
	if err != nil {
		return fmt.Errorf("redis: %w", err)
	}
	w.redis, w.kit.Redis = client, client
	if _, err := client.Do(ctx, "FLUSHDB"); err != nil {
		return fmt.Errorf("redis flush: %w", err)
	}
	for key, value := range req.Redis {
		if _, err := client.Do(ctx, "SET", key, value); err != nil {
			return fmt.Errorf("redis seed: %w", err)
		}
	}
	for key, members := range req.RedisSets {
		if len(members) == 0 {
			continue
		}
		if _, err := client.Do(ctx, append([]string{"SADD", key}, members...)...); err != nil {
			return fmt.Errorf("redis set seed: %w", err)
		}
	}
	if req.RedisDown {
		// Port zero cannot have a listening Redis server. Keep the healthy client
		// for fixture observation while handlers see a connection refusal.
		unavailable, err := redisx.New(redisx.Config{Addr: "127.0.0.1:0"})
		if err != nil {
			return err
		}
		w.kit.Redis = unavailable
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
	if w.redis != nil && w.redis != w.kit.Redis {
		if err := w.redis.Close(); err != nil {
			log.Warn("close fixture redis", "error", err.Error())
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
