// Command apid serves the local Candidate control proof.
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
	"regexp"
	"syscall"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/firebaseauth"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func main() {
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	err := run(ctx, os.Args[1:])
	stop()
	if err != nil {
		slog.Error("apid stopped", "reason", err)
		os.Exit(1)
	}
}

const candidateUnit = "candidatescontrol"

var demoProject = regexp.MustCompile(`^demo-[a-z0-9][a-z0-9-]{0,23}[a-z0-9]$`)

func run(ctx context.Context, args []string) (err error) {
	flags := flag.NewFlagSet("apid", flag.ContinueOnError)
	allowlist := flags.String("allowlist", "", "unit to serve")
	addr := flags.String("listen", "127.0.0.1:8080", "loopback host:port")
	if parseErr := flags.Parse(args); parseErr != nil {
		return parseErr
	}
	if flags.NArg() != 0 || *allowlist != candidateUnit {
		return fmt.Errorf("expected --allowlist %s", candidateUnit)
	}
	host, _, err := net.SplitHostPort(*addr)
	if err != nil || !net.ParseIP(host).IsLoopback() {
		return errors.New("--listen requires a literal loopback IP and port")
	}
	project, emulator, keys := os.Getenv("FIRESTORE_PROJECT"), os.Getenv("FIRESTORE_EMULATOR_HOST"), os.Getenv("APID_FIREBASE_JWKS_FILE")
	if !demoProject.MatchString(project) || emulator == "" || keys == "" {
		return errors.New("apid requires a demo FIRESTORE_PROJECT, FIRESTORE_EMULATOR_HOST and APID_FIREBASE_JWKS_FILE")
	}
	verifier, err := firebaseauth.New(firebaseauth.Config{
		ProjectID: project, Clock: clock.System{},
		HTTPClient: &http.Client{Timeout: 3 * time.Second, Transport: fixtureKeys(keys)},
	})
	if err != nil {
		return err
	}
	docs, err := docstore.Open(ctx, docstore.Config{Project: project, Emulator: emulator})
	if err != nil {
		return err
	}
	defer func() { err = errors.Join(err, docs.Close()) }()

	mux := http.NewServeMux()
	mux.HandleFunc("GET /healthz", func(w http.ResponseWriter, _ *http.Request) {
		w.WriteHeader(http.StatusOK)
	})
	mux.HandleFunc("GET /readyz", func(w http.ResponseWriter, r *http.Request) {
		probe, cancel := context.WithTimeout(r.Context(), 2*time.Second)
		defer cancel()
		if _, probeErr := docs.ReadDeletionMarker(probe, "apid-readiness-probe"); probeErr != nil {
			w.WriteHeader(http.StatusServiceUnavailable)
			return
		}
		w.WriteHeader(http.StatusOK)
	})
	control := candidateControl(docs, verifier)
	mux.HandleFunc("/v1/candidates/control", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodGet {
			w.Header().Set("Allow", http.MethodGet)
			w.WriteHeader(http.StatusMethodNotAllowed)
			return
		}
		control(w, r)
	})

	server := &http.Server{Handler: mux, ReadHeaderTimeout: 3 * time.Second, WriteTimeout: 10 * time.Second, IdleTimeout: 30 * time.Second}
	var lc net.ListenConfig
	listener, err := lc.Listen(ctx, "tcp", *addr)
	if err != nil {
		return err
	}
	if _, printErr := fmt.Fprintln(os.Stdout, listener.Addr()); printErr != nil {
		return errors.Join(printErr, listener.Close())
	}
	shutdown, stop := context.WithCancel(ctx)
	drained := make(chan error, 1)
	go func() {
		<-shutdown.Done()
		grace, cancel := context.WithTimeout(context.WithoutCancel(ctx), 5*time.Second)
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

// fixtureKeys keeps signature verification in the existing Firebase verifier and
// serves only public fixture keys from disk. The demo binary performs no network key fetches.
type fixtureKeys string

func (f fixtureKeys) RoundTrip(_ *http.Request) (*http.Response, error) {
	keys, err := os.Open(string(f))
	if err != nil {
		return nil, err
	}
	return &http.Response{StatusCode: http.StatusOK, Header: make(http.Header), Body: keys}, nil
}
