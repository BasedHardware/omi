// pushd serves the listen→pusher WebSocket (/v1/trigger/listen) in Go. It runs in shadow mode
// by default: the full wire protocol, bounded queues and drain, with counting adapters. Live
// mode wires the real adapters and refuses to start until every port has one.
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
	os.Exit(serve())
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
	ports, release, err := buildSinks(ctx, cfg)
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		return 2
	}
	defer func() {
		if releaseErr := release(); releaseErr != nil {
			log.Error("pushd adapter release failed", "error_type", errorType(releaseErr))
		}
	}()
	if err := run(ctx, cfg, ports, newMetrics(), log); err != nil {
		log.Error("pushd exited", "error", err.Error())
		return 1
	}
	return 0
}

// run serves until ctx ends, then drains. Sockets and finalizations live under their own
// lifetime context, cancelled only after the drain, so SIGTERM never cuts work mid-call.
func run(ctx context.Context, cfg config, s sinks, m *metrics, log *slog.Logger) error {
	lifetime, cancel := context.WithCancel(context.WithoutCancel(ctx))
	defer cancel()
	srv := newServer(cfg, s, m, log)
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

func serveUntil(ctx context.Context, srv *server, httpServer *http.Server, served <-chan error, cfg config) error {
	select {
	case err := <-served:
		if errors.Is(err, http.ErrServerClosed) {
			return nil
		}
		return fmt.Errorf("pushd serve: %w", err)
	case <-ctx.Done():
	}
	deadline := cfg.shutdownGrace + cfg.drainTimeout + cfg.finalizeTimeout + 15*time.Second
	drain, cancel := context.WithTimeout(context.WithoutCancel(ctx), deadline)
	defer cancel()
	drainErr := srv.shutdown(drain)
	// Hijacked WebSockets are not tracked by http.Server; they are closed above.
	if err := httpServer.Shutdown(drain); err != nil {
		return errors.Join(drainErr, fmt.Errorf("pushd http shutdown: %w", err))
	}
	return drainErr
}
