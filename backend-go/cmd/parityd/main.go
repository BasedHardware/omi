// Command parityd is a KIT BINARY and must never become a production server.
//
// It exists so the parity runner (tools/parity) can drive the Go draft of a port unit from
// outside: it mounts each registered unit's real routes over stub wiring, on loopback only,
// next to unscoped test routes that reset the clock, the id seed and the store, read the
// Firestore operation meter, and wait for background work. It accepts a synthetic bearer
// instead of verifying a token. Nothing here is safe to expose: production gets its own
// cmd/<binary> (cmd/apid). cmd/jobd is the precedent for a binary of this kind.
//
// A unit registers itself from its own file, cmd/parityd/unit_<id>.go, and that file is the
// only one its lane owns here. This file and kit_*.go are frozen harness paths.
package main

import (
	"context"
	"errors"
	"flag"
	"fmt"
	"log/slog"
	"net"
	"net/http"
	"os"
	"os/signal"
	"sort"
	"strings"
	"syscall"
	"time"
)

// credentialVariables must be unset: a parity run has nothing to reach production with.
var credentialVariables = []string{"GOOGLE_APPLICATION_CREDENTIALS", "SERVICE_ACCOUNT_JSON", "FIREBASE_AUTH_CREDENTIALS_PATH"}

// unitFactory builds one unit for one case from the kit. It runs again on every reset, so a
// unit holds no state across cases.
type unitFactory func(k *Kit) (Mount, error)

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

// registered is filled by the package-level `var _ = register(...)` line of each unit file.
var registered = map[string]unitFactory{}

// register adds a unit. It returns a value so a unit file can call it from a package-level
// variable: one new file per unit, and no list that two lanes edit.
func register(id string, factory unitFactory) struct{} {
	if _, dup := registered[id]; dup {
		panic("parityd: unit " + id + " registered twice")
	}
	registered[id] = factory
	return struct{}{}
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
	if err := refuseUnsafe(cfg, os.Getenv); err != nil {
		return err
	}
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()
	listener, err := (&net.ListenConfig{}).Listen(ctx, "tcp", cfg.listen)
	if err != nil {
		return err
	}
	log := slog.New(slog.NewTextHandler(os.Stderr, &slog.HandlerOptions{Level: slog.LevelWarn}))
	srv := newServer(cfg, log)
	defer srv.close()
	server := &http.Server{Handler: srv, ReadHeaderTimeout: 10 * time.Second}
	// The runner reads this line to learn the port.
	fmt.Printf("PARITYD LISTEN http://%s units=%s\n", listener.Addr(), strings.Join(unitIDs(), ","))
	done := make(chan error, 1)
	go func() { done <- server.Serve(listener) }()
	select {
	case err := <-done:
		return err
	case <-ctx.Done():
		shutdown, cancel := context.WithTimeout(context.Background(), 5*time.Second)
		defer cancel()
		return server.Shutdown(shutdown)
	}
}

func unitIDs() []string {
	ids := make([]string, 0, len(registered))
	for id := range registered {
		ids = append(ids, id)
	}
	sort.Strings(ids)
	return ids
}

// refuseUnsafe is the start-up gate: no credential in the environment and every endpoint a
// loopback address.
func refuseUnsafe(cfg config, getenv func(string) string) error {
	for _, name := range credentialVariables {
		if getenv(name) != "" {
			return fmt.Errorf("%s is set: parityd runs with no credential", name)
		}
	}
	endpoints := map[string]string{"-listen": cfg.listen, "-firestore-emulator": cfg.emulator}
	if cfg.redisAddr != "" {
		endpoints["-redis"] = cfg.redisAddr
	}
	for lane, base := range cfg.providers {
		endpoints["-provider "+lane] = strings.TrimPrefix(strings.TrimPrefix(base, "http://"), "https://")
	}
	if cfg.emulator == "" {
		return errors.New("-firestore-emulator (or FIRESTORE_EMULATOR_HOST) is required: units run on the emulator only")
	}
	for name, endpoint := range endpoints {
		if !loopback(endpoint) {
			return fmt.Errorf("%s=%q is not a loopback address", name, endpoint)
		}
	}
	return nil
}

// loopback accepts only a literal loopback IP with a port, optionally followed by a path.
func loopback(endpoint string) bool {
	hostport, _, _ := strings.Cut(endpoint, "/")
	host, _, err := net.SplitHostPort(hostport)
	if err != nil {
		return false
	}
	ip := net.ParseIP(host)
	return ip != nil && ip.IsLoopback()
}
