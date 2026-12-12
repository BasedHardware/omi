// Command apid serves selected API units or the local Candidate control proof.
package main

import (
	"bytes"
	"context"
	"crypto/rand"
	"crypto/rsa"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"log/slog"
	"net"
	"net/http"
	"net/netip"
	"os"
	"os/signal"
	"path/filepath"
	"regexp"
	"strings"
	"syscall"
	"time"

	jose "github.com/go-jose/go-jose/v4"
	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/firebaseauth"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func main() {
	slog.SetDefault(slog.New(slog.NewJSONHandler(os.Stderr, nil)))
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	err := run(ctx, os.Args[1:], os.Stdout, registeredUnits())
	stop()
	if err != nil {
		slog.Error("apid stopped", "reason", err)
		os.Exit(1)
	}
}

const candidateUnit = "candidatescontrol"

var demoProject = regexp.MustCompile(`^demo-[a-z0-9][a-z0-9-]{0,23}[a-z0-9]$`)

func loopback(addr string, allowZero bool) bool {
	endpoint, err := netip.ParseAddrPort(addr)
	return err == nil && endpoint.Addr().IsLoopback() && endpoint.Addr().Zone() == "" && (allowZero || endpoint.Port() != 0)
}

type options struct {
	addr  string
	mode  SelectionMode
	names []string
	dump  bool
}

func (opt *options) setMode(value string) error {
	if opt.mode != 0 {
		return errors.New("duplicate mode")
	}
	switch value {
	case "read-only":
		opt.mode = ModeReadOnly
	case "all":
		opt.mode = ModeFull
	default:
		return errors.New("invalid mode")
	}
	return nil
}

func parseArgs(args []string) (options, error) {
	flags := flag.NewFlagSet("apid", flag.ContinueOnError)
	flags.SetOutput(io.Discard)
	var opt options
	flags.BoolFunc("dump-routes", "print the route inventory", func(value string) error {
		if opt.dump || value != "true" {
			return errors.New("invalid dump flag")
		}
		opt.dump = true
		return nil
	})
	flags.Func("mode", "read-only or all", opt.setMode)
	flags.Func("allowlist", "comma-separated unit names", func(value string) error {
		if opt.names != nil || value == "" {
			return errors.New("invalid allowlist")
		}
		opt.names = strings.Split(value, ",")
		return nil
	})
	flags.Func("listen", "loopback host:port", func(value string) error {
		if opt.addr != "" || !loopback(value, true) {
			return errors.New("invalid listener")
		}
		opt.addr = value
		return nil
	})
	if err := flags.Parse(args); err != nil || flags.NArg() != 0 {
		return options{}, errors.New("invalid apid flags")
	}
	if opt.dump {
		if opt.addr != "" {
			return options{}, errors.New("dump cannot listen")
		}
		if opt.mode == 0 {
			opt.mode = ModeReadOnly
		}
		return opt, nil
	}
	if opt.mode == 0 && (len(opt.names) != 1 || opt.names[0] != candidateUnit) {
		return options{}, errors.New("specify --mode and --allowlist, or --allowlist candidatescontrol")
	}
	if opt.addr == "" {
		opt.addr = "127.0.0.1:8080"
	}
	return opt, nil
}

func run(ctx context.Context, args []string, stdout io.Writer, reg registry) error {
	opt, err := parseArgs(args)
	if err != nil {
		return err
	}
	if opt.dump {
		return reg.dumpRoutes(stdout, opt.mode, opt.names)
	}
	if opt.mode == 0 {
		return runCandidate(ctx, opt.addr, stdout)
	}
	server, err := newServer(ctx, reg, opt.mode, opt.names)
	if err != nil {
		return err
	}
	return listen(ctx, opt.addr, stdout, server, slog.With("units", opt.names))
}

// Registry units currently have no shared admission adapters. Never grant
// access by treating an unavailable authority as an open gate or unlimited quota.
type unavailableAdmission struct{}

func (unavailableAdmission) Status(context.Context, string) (apix.Marker, error) {
	return apix.Marker{}, errors.New("deletion gate unavailable")
}

func (unavailableAdmission) Take(context.Context, apix.RateLimit, string) (apix.Count, error) {
	return apix.Count{}, errors.New("rate limiter unavailable")
}

func newServer(ctx context.Context, reg registry, mode SelectionMode, names []string) (*http.Server, error) {
	salt := make([]byte, 32)
	rand.Read(salt)
	cfg := apix.Config{MaxSeries: registrySeriesBudget, LogSalt: salt, Timeouts: apix.DefaultTimeouts()}
	api, err := apix.New(cfg, nil, unavailableAdmission{}, unavailableAdmission{}, prometheus.NewRegistry(), clock.System{}, slog.Default())
	if err != nil {
		return nil, err
	}
	if err := reg.mount(ctx, api, mode, names); err != nil {
		return nil, err
	}
	return &http.Server{Handler: api.Handler(), DisableGeneralOptionsHandler: true, ReadHeaderTimeout: 3 * time.Second, IdleTimeout: 30 * time.Second}, nil
}

func runCandidate(ctx context.Context, addr string, stdout io.Writer) (err error) {
	project, emulator, keys := os.Getenv("FIRESTORE_PROJECT"), os.Getenv("FIRESTORE_EMULATOR_HOST"), os.Getenv("APID_FIREBASE_JWKS_FILE")
	if !demoProject.MatchString(project) || !loopback(emulator, false) || keys == "" {
		return errors.New("apid requires a demo FIRESTORE_PROJECT, FIRESTORE_EMULATOR_HOST and APID_FIREBASE_JWKS_FILE")
	}
	fixture, err := loadFixture(keys)
	if err != nil {
		return err
	}
	verifier, err := firebaseauth.New(firebaseauth.Config{
		ProjectID: project, Clock: clock.System{},
		HTTPClient: &http.Client{Timeout: 3 * time.Second, Transport: fixture},
	})
	if err != nil {
		return err
	}
	startup, cancel := context.WithTimeout(ctx, 30*time.Second)
	docs, err := docstore.Open(startup, docstore.Config{Project: project, Emulator: emulator})
	cancel()
	if err != nil {
		return err
	}
	defer func() { err = errors.Join(err, docs.Close()) }()

	return listen(ctx, addr, stdout, candidateServer(docs, verifier), slog.With("unit", candidateUnit))
}

func listen(ctx context.Context, addr string, stdout io.Writer, server *http.Server, log *slog.Logger) error {
	var lc net.ListenConfig
	listener, err := lc.Listen(ctx, "tcp", addr)
	if err != nil {
		return err
	}
	if _, printErr := fmt.Fprintln(stdout, listener.Addr()); printErr != nil {
		return errors.Join(printErr, listener.Close())
	}
	log.Info("apid listening", "address", listener.Addr().String())
	return serve(ctx, server, listener)
}

func candidateServer(docs *docstore.Store, verifier *firebaseauth.Verifier) *http.Server {
	control := candidateControl(docs, verifier)
	handler := http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		path := r.URL.EscapedPath()
		if path != "/healthz" && path != "/readyz" && path != "/v1/candidates/control" {
			http.NotFound(w, r)
			return
		}
		if r.Method != http.MethodGet {
			w.Header().Set("Allow", http.MethodGet)
			w.WriteHeader(http.StatusMethodNotAllowed)
			return
		}
		switch path {
		case "/healthz":
			w.WriteHeader(http.StatusOK)
		case "/readyz":
			probe, cancel := context.WithTimeout(r.Context(), 2*time.Second)
			defer cancel()
			if _, err := docs.ReadDeletionMarker(probe, "apid-readiness-probe"); err != nil {
				w.WriteHeader(http.StatusServiceUnavailable)
				return
			}
			w.WriteHeader(http.StatusOK)
		case "/v1/candidates/control":
			control(w, r)
		}
	})
	return &http.Server{Handler: handler, DisableGeneralOptionsHandler: true,
		ReadHeaderTimeout: 3 * time.Second, ReadTimeout: 5 * time.Second, WriteTimeout: 10 * time.Second, IdleTimeout: 30 * time.Second}
}

func serve(ctx context.Context, server *http.Server, listener net.Listener) error {
	shutdown, stop := context.WithCancel(ctx)
	drained := make(chan error, 1)
	go func() {
		<-shutdown.Done()
		grace, cancel := context.WithTimeout(context.WithoutCancel(ctx), 10*time.Second)
		defer cancel()
		if err := server.Shutdown(grace); err != nil {
			drained <- errors.Join(err, server.Close())
			return
		}
		drained <- nil
	}()
	serveErr := server.Serve(listener)
	stop()
	if errors.Is(serveErr, http.ErrServerClosed) {
		serveErr = nil
	}
	return errors.Join(serveErr, <-drained)
}

// Snapshot the public fixture at boot so readiness never relies on a lazy file
// open and key refreshes cannot switch to an unvalidated file.
type fixtureKeys []byte

func loadFixture(path string) (fixtureKeys, error) {
	const limit = 64 << 10 // firebaseauth's default MaxKeysBytes
	invalid := errors.New("APID_FIREBASE_JWKS_FILE requires a local public RS256 key set")
	root, err := os.OpenRoot(filepath.Dir(path))
	if err != nil {
		return nil, invalid
	}
	defer func() {
		if closeErr := root.Close(); closeErr != nil {
			slog.Warn("apid fixture directory close failed")
		}
	}()
	name := filepath.Base(path)
	info, err := root.Stat(name)
	if err != nil || !info.Mode().IsRegular() || info.Size() > limit {
		return nil, invalid
	}
	file, err := root.Open(name)
	if err != nil {
		return nil, invalid
	}
	data, readErr := io.ReadAll(io.LimitReader(file, limit+1))
	closeErr := file.Close()
	var set jose.JSONWebKeySet
	if readErr != nil || closeErr != nil || len(data) > limit || json.Unmarshal(data, &set) != nil || len(set.Keys) == 0 {
		return nil, invalid
	}
	seen := make(map[string]bool)
	for _, key := range set.Keys {
		pub, ok := key.Key.(*rsa.PublicKey)
		if !ok || !key.Valid() || pub.N.BitLen() < 2048 || key.KeyID == "" || seen[key.KeyID] ||
			(key.Use != "" && key.Use != "sig") || (key.Algorithm != "" && key.Algorithm != "RS256") {
			return nil, invalid
		}
		seen[key.KeyID] = true
	}
	return data, nil
}

func (f fixtureKeys) RoundTrip(_ *http.Request) (*http.Response, error) {
	return &http.Response{StatusCode: http.StatusOK, Header: make(http.Header), Body: io.NopCloser(bytes.NewReader(f))}, nil
}
