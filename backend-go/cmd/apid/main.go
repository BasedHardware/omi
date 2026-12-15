// Command apid serves selected API units or the local Candidate control proof.
package main

import (
	"context"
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
	"regexp"
	"strings"
	"syscall"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/firebaseauth"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/githubreleases"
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

// localAuth returns the transport for Firebase key fetches and whether it serves a
// local fixture key set. The production build uses defaultAuth (auth.go); only the
// apidfixture build (fixture.go) and the package tests serve a fixture.
var localAuth = defaultAuth

var demoProject = regexp.MustCompile(`^demo-[a-z0-9][a-z0-9-]{0,23}[a-z0-9]$`)

func loopback(addr string, allowZero bool) bool {
	endpoint, err := netip.ParseAddrPort(addr)
	return err == nil && endpoint.Addr().IsLoopback() && endpoint.Addr().Zone() == "" && (allowZero || endpoint.Port() != 0)
}

type options struct {
	addr, ops string
	mode      SelectionMode
	names     []string
	dump      bool
	boost     float64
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

// podListener is the one non-loopback address: the IPv4 wildcard on a fixed port, for the
// dark apid canary's NEG (--listen) and for Managed Prometheus to scrape /metrics (--ops-listen;
// the ops mux serves only /healthz, /readyz and /metrics). Only read-only serving may bind it.
func podListener(addr string) bool {
	endpoint, err := netip.ParseAddrPort(addr)
	return err == nil && endpoint.Addr() == netip.IPv4Unspecified() && endpoint.Port() != 0
}

func listenerFlag(addr *string, allowPod bool) func(string) error {
	return func(value string) error {
		accepted := loopback(value, true) || allowPod && podListener(value)
		if *addr != "" || !accepted {
			return errors.New("invalid listener")
		}
		*addr = value
		return nil
	}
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
	flags.Func("listen", "loopback host:port, or 0.0.0.0:port in read-only mode", listenerFlag(&opt.addr, true))
	flags.Func("ops-listen", "loopback host:port for probes and metrics, or 0.0.0.0:port in read-only mode", listenerFlag(&opt.ops, true))
	// Only the boost's own refusal is reported: it names a parsed number, never argv text.
	var boostErr error
	setBoost := boostFlag(&opt.boost)
	flags.Func("rate-limit-boost", "the incumbent's RATE_LIMIT_BOOST (default 1)", func(value string) error {
		boostErr = setBoost(value)
		return boostErr
	})
	if err := flags.Parse(args); err != nil {
		if boostErr != nil {
			return options{}, fmt.Errorf("invalid apid flags: %w", boostErr)
		}
		return options{}, errors.New("invalid apid flags")
	}
	if flags.NArg() != 0 {
		return options{}, errors.New("invalid apid flags")
	}
	return validateOptions(opt)
}

func validateOptions(opt options) (options, error) {
	if opt.dump {
		if opt.addr != "" || opt.ops != "" {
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
	if (podListener(opt.addr) || podListener(opt.ops)) && opt.mode != ModeReadOnly {
		return options{}, errors.New("only read-only serving may listen beyond loopback")
	}
	if opt.mode == 0 && opt.ops != "" {
		return options{}, errors.New("candidate proof has no separate ops listener")
	}
	if opt.ops == "" {
		opt.ops = "127.0.0.1:9090"
	}
	if opt.addr == "" {
		opt.addr = "127.0.0.1:8080"
	}
	return opt, nil
}

func run(ctx context.Context, args []string, stdout io.Writer, reg registry) error {
	if len(args) > 0 && args[0] == "--probe" {
		return apix.Probe(ctx, "127.0.0.1:9090", args[1:])
	}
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
	return (&batch{}).serve(ctx, opt, reg, func(api, ops net.Addr) error {
		slog.Info("apid listening", "address", api.String(), "ops", ops.String())
		_, printErr := fmt.Fprintln(stdout, api)
		return printErr
	})
}

func runCandidate(ctx context.Context, addr string, stdout io.Writer) (err error) {
	project, emulator := os.Getenv("FIRESTORE_PROJECT"), os.Getenv("FIRESTORE_EMULATOR_HOST")
	if !demoProject.MatchString(project) || !loopback(emulator, false) {
		return errors.New("apid requires a demo FIRESTORE_PROJECT, FIRESTORE_EMULATOR_HOST and APID_FIREBASE_JWKS_FILE")
	}
	keys, fixture, err := localAuth(project, emulator, new(githubreleases.Config))
	if err != nil {
		return err
	}
	if !fixture {
		return errors.New("the candidate proof requires the apidfixture build and APID_FIREBASE_JWKS_FILE")
	}
	verifier, err := firebaseauth.New(firebaseauth.Config{
		ProjectID: project, Clock: clock.System{},
		HTTPClient: &http.Client{Timeout: 3 * time.Second, Transport: keys},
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
