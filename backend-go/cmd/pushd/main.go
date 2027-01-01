// pushd serves the listen→pusher WebSocket (/v1/trigger/listen) in Go. It runs in shadow
// mode by default: the full wire protocol, bounded queues and drain, with counting adapters
// for every port whose production adapter is not selected.
package main

import (
	"context"
	"errors"
	"fmt"
	"log/slog"
	"net"
	"net/http"
	"os"
	"os/signal"
	"syscall"
	"time"
)

func main() {
	if len(os.Args) > 1 && os.Args[1] == "mirror-probe" {
		os.Exit(mirrorProbe(os.Args[2:], os.LookupEnv, os.Stdout))
	}
	if len(os.Args) == 2 && os.Args[1] == "drain" {
		os.Exit(drain())
	}
	os.Exit(serve())
}

// drain runs the preStop hook against this pod's own server.
func drain() int {
	addr := ":8080"
	if v, ok := os.LookupEnv("PUSHD_ADDR"); ok && v != "" {
		addr = v
	}
	if err := requestDrain(context.Background(), addr); err != nil {
		fmt.Fprintln(os.Stderr, err)
		return 1
	}
	return 0
}

// serve returns the process exit code, so every deferred cleanup runs before os.Exit.
func serve() int {
	cfg, err := readConfig(os.LookupEnv)
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		return 2
	}
	log := slog.New(slog.NewJSONHandler(os.Stdout, nil))
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()
	m := newMetrics()
	s, closeSinks, err := openSinks(ctx, cfg, m)
	if err != nil {
		log.Error("pushd adapters failed to open", "error_type", errorType(err))
		return 1
	}
	defer func() {
		if err := closeSinks(); err != nil {
			log.Error("pushd adapters failed to close", "error_type", errorType(err))
		}
	}()
	if err := run(ctx, cfg, s, m, log); err != nil {
		log.Error("pushd exited", "error", err.Error())
		return 1
	}
	return 0
}

// run serves until ctx ends, then drains. Sockets live under their own
// lifetime context, cancelled only after the drain, so SIGTERM never cuts work mid-call.
func run(ctx context.Context, cfg config, s sinks, m *metrics, log *slog.Logger) error {
	lifetime, cancel := context.WithCancel(context.WithoutCancel(ctx))
	defer cancel()
	srv := newServer(cfg, s, m, log)
	if len(cfg.sharedSecret) == 0 {
		if cfg.sharedSecretRequired {
			log.Error("PUSHER_SHARED_SECRET is required but unset or empty. All trigger streams will be refused")
		} else {
			log.Warn("PUSHER_SHARED_SECRET is unset or empty; trigger stream verification is disabled")
		}
	}
	httpServer := &http.Server{
		Handler:           srv.routes(lifetime),
		ReadHeaderTimeout: 5 * time.Second,
		MaxHeaderBytes:    16 << 10,
	}
	var listener net.ListenConfig
	ln, err := listener.Listen(ctx, "tcp", cfg.addr)
	if err != nil {
		return fmt.Errorf("pushd listen: %w", err)
	}
	served := make(chan error, 1)
	go func() { served <- httpServer.Serve(ln) }()
	log.Info("pushd serving", "mode", cfg.mode, "addr", ln.Addr().String())
	return serveUntil(ctx, srv, httpServer, served, cfg)
}

// serveUntil drains on a signal and on a listener failure alike: hijacked sockets outlive
// Serve, so a failed listener still closes them 1012 and lets their queues flush before the
// adapters close. The listener error is returned with any drain error.
func serveUntil(ctx context.Context, srv *server, httpServer *http.Server, served <-chan error, cfg config) error {
	var serveErr error
	select {
	case err := <-served:
		if errors.Is(err, http.ErrServerClosed) {
			return nil
		}
		serveErr = fmt.Errorf("pushd serve: %w", err)
	case <-ctx.Done():
	}
	deadline := cfg.shutdownGrace + cfg.drainTimeout + cfg.custodyDrainGrace + 15*time.Second
	drain, cancel := context.WithTimeout(context.WithoutCancel(ctx), deadline)
	defer cancel()
	drainErr := srv.shutdown(drain)
	// Hijacked WebSockets are not tracked by http.Server; they are closed above.
	if err := httpServer.Shutdown(drain); err != nil {
		return errors.Join(serveErr, drainErr, fmt.Errorf("pushd http shutdown: %w", err))
	}
	return errors.Join(serveErr, drainErr)
}
