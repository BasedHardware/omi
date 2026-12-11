// Command apid serves the local Candidate control proof.
package main

import (
	"bytes"
	"context"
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
	"syscall"
	"time"

	jose "github.com/go-jose/go-jose/v4"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/firebaseauth"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func main() {
	slog.SetDefault(slog.New(slog.NewJSONHandler(os.Stderr, nil)))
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

func loopback(addr string, allowZero bool) bool {
	endpoint, err := netip.ParseAddrPort(addr)
	return err == nil && endpoint.Addr().IsLoopback() && endpoint.Addr().Zone() == "" && (allowZero || endpoint.Port() != 0)
}

func listenAddress(args []string) (string, error) {
	flags := flag.NewFlagSet("apid", flag.ContinueOnError)
	flags.SetOutput(io.Discard)
	allowed := false
	flags.Func("allowlist", "unit to serve", func(value string) error {
		if allowed || value != candidateUnit {
			return errors.New("invalid allowlist")
		}
		allowed = true
		return nil
	})
	addr := ""
	flags.Func("listen", "loopback host:port", func(value string) error {
		if addr != "" || !loopback(value, true) {
			return errors.New("invalid listener")
		}
		addr = value
		return nil
	})
	if err := flags.Parse(args); err != nil || flags.NArg() != 0 || !allowed {
		return "", errors.New("expected --allowlist candidatescontrol [--listen loopback-IP:port]")
	}
	if addr == "" {
		addr = "127.0.0.1:8080"
	}
	return addr, nil
}

func run(ctx context.Context, args []string) (err error) {
	addr, err := listenAddress(args)
	if err != nil {
		return err
	}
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

	server := newServer(docs, verifier)
	var lc net.ListenConfig
	listener, err := lc.Listen(ctx, "tcp", addr)
	if err != nil {
		return err
	}
	if _, printErr := fmt.Fprintln(os.Stdout, listener.Addr()); printErr != nil {
		return errors.Join(printErr, listener.Close())
	}
	slog.Info("apid listening", "address", listener.Addr().String(), "unit", candidateUnit)
	return serve(ctx, server, listener)
}

func newServer(docs *docstore.Store, verifier *firebaseauth.Verifier) *http.Server {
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
